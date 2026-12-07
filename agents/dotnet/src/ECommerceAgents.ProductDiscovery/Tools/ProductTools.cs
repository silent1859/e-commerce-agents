using ECommerceAgents.Shared.Configuration;
using System.Text.RegularExpressions;
using ECommerceAgents.Shared.Tools;
using Dapper;
using ECommerceAgents.Shared.Agents;
using ECommerceAgents.Shared.Data;
using Microsoft.Extensions.AI;
using OpenAI.Embeddings;
using System.ComponentModel;
using System.Globalization;
using System.Text.Json;

namespace ECommerceAgents.ProductDiscovery.Tools;

/// <summary>
/// MAF tools for product search, details and comparison. Mirrors
/// Python's <c>agents/product_discovery/tools.py</c>; the SQL is the
/// same so both stacks answer equivalent queries against the same
/// schema.
/// </summary>
public sealed class ProductTools(DatabasePool pool, IEmbeddingProvider embeddingProvider, AgentSettings? settings = null)
{
    private readonly DatabasePool _pool = pool;
    private readonly IEmbeddingProvider _embeddingProvider = embeddingProvider;
    private readonly string _embeddingProfile = embeddingProvider is ReplayEmbeddingProvider
        ? "replay"
        : EmbeddingClientFactory.EmbeddingModelName(settings ?? new AgentSettings());

    /// <summary>
    /// Whitelist of allowed <c>ORDER BY</c> clauses. Keys come from the
    /// LLM-facing <c>sortBy</c> parameter; values are SQL-safe strings
    /// the tool guarantees it will emit. Any value outside this map
    /// falls through to the default — no user input ever reaches the
    /// SQL string directly.
    /// </summary>
    private static readonly IReadOnlyDictionary<string, string> SortClauses =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["price_asc"] = "p.price ASC",
            ["price_desc"] = "p.price DESC",
            ["rating"] = "p.rating DESC",
            ["newest"] = "p.created_at DESC",
        };

    private const string DefaultSortClause = "p.rating DESC, p.review_count DESC";

    private const string CurrentEmbedding =
        "(pe.source_hash IS NULL OR pe.source_hash = " +
        "SHA2(JSON_ARRAY(p.name, p.description, p.category, p.brand, p.price, p.specs), 256))";

    // LIMIT keeps the query JSON materialized once, as in the Python query.
    private static readonly string VectorScoresCte = $"""
        query_embedding AS (SELECT CAST(@vector AS JSON) AS embedding LIMIT 1),
        vector_components AS (
            SELECT pe.id AS embedding_id, pe.product_id, d.component AS x,
                   CAST(NULLIF(
                       JSON_UNQUOTE(JSON_EXTRACT(q.embedding, CONCAT('$[', d.n - 1, ']'))), 'null'
                   ) AS DOUBLE) AS y
            FROM product_embeddings pe
            JOIN products p ON p.id = pe.product_id AND p.is_active = TRUE
            CROSS JOIN query_embedding q
            JOIN JSON_TABLE(pe.embedding, '$[*]' COLUMNS (n FOR ORDINALITY, component DOUBLE PATH '$')) AS d
            WHERE pe.embedding_model = @profile AND JSON_LENGTH(pe.embedding) = JSON_LENGTH(q.embedding)
              AND {CurrentEmbedding}
        ),
        embedding_scores AS (
            SELECT product_id, SUM(x * y) / NULLIF(SQRT(SUM(x * x) * SUM(y * y)), 0) AS similarity
            FROM vector_components
            GROUP BY embedding_id, product_id
        ),
        vector_scores AS (
            SELECT product_id, MAX(similarity) AS similarity
            FROM embedding_scores
            GROUP BY product_id
        )
        """;

    private static readonly HashSet<string> Stopwords =
        ["a", "an", "and", "for", "in", "is", "of", "on", "or", "the", "to", "with"];

    private static string SearchTerms(string? text) => string.Join(" ",
        Regex.Matches((text ?? "").ToLowerInvariant(), @"[\p{L}\p{N}]+")
            .Select(match => match.Value)
            .Where(word => word.Length >= 2 && !Stopwords.Contains(word)));

    private static string TextScore(string parameter) =>
        $"(MATCH(p.name, p.brand, p.description) AGAINST ({parameter} IN BOOLEAN MODE)"
        + $" + 4 * MATCH(p.name) AGAINST ({parameter} IN BOOLEAN MODE)"
        + $" + 2 * MATCH(p.brand) AGAINST ({parameter} IN BOOLEAN MODE))";

    /// <summary>
    /// Reciprocal Rank Fusion constant (Cormack et al. 2009). Large enough that
    /// the top few ranks score close together, so a product both arms surface
    /// beats one that merely ranks first in a single arm.
    /// </summary>
    private const int RrfK = 60;

    /// <summary>Hard ceiling so an LLM-supplied LIMIT can't scan the whole table.</summary>
    private const int MaxLimit = 100;

    private static int ClampLimit(int requested) => Math.Clamp(requested, 1, MaxLimit);

    public IEnumerable<AITool> All() => new AITool[]
    {
        AgentTool.Create(SearchProducts, nameof(SearchProducts)),
        AgentTool.Create(GetProductDetails, nameof(GetProductDetails)),
        AgentTool.Create(CompareProducts, nameof(CompareProducts)),
        AgentTool.Create(GetTrendingProducts, nameof(GetTrendingProducts)),
        AgentTool.Create(SemanticSearch, nameof(SemanticSearch)),
        AgentTool.Create(FindSimilarProducts, nameof(FindSimilarProducts)),
    };

    [Description("Search the product catalog using natural language. Supports filtering by category, price range and rating.")]
    public async Task<List<ProductSummary>> SearchProducts(
        [Description("Natural language search query (optional if using category filter)")] string? query = null,
        [Description("Filter by category: Electronics, Clothing, Home, Sports, Books")] string? category = null,
        [Description("Minimum price filter")] decimal? minPrice = null,
        [Description("Maximum price filter")] decimal? maxPrice = null,
        [Description("Minimum rating (1-5)")] decimal? minRating = null,
        [Description("Sort by: price_asc, price_desc, rating, newest")] string? sortBy = null,
        [Description("Max results to return")] int limit = 10
    )
    {
        var conditions = new List<string> { "p.is_active = TRUE" };
        var parameters = new DynamicParameters();
        var idx = 1;

        string? relevance = null;
        var terms = SearchTerms(query);
        if (terms.Length > 0)
        {
            relevance = TextScore($"@p{idx}");
            conditions.Add($"{relevance} > 0");
            parameters.Add($"p{idx}", terms);
            idx++;
        }

        void Add<T>(string column, T? value, string op = "=")
            where T : struct
        {
            if (value.HasValue)
            {
                conditions.Add($"{column} {op} @p{idx}");
                parameters.Add($"p{idx}", value.Value);
                idx++;
            }
        }

        if (!string.IsNullOrWhiteSpace(category))
        {
            conditions.Add($"p.category = @p{idx}");
            parameters.Add($"p{idx}", category);
            idx++;
        }

        Add("p.price", minPrice, ">=");
        Add("p.price", maxPrice, "<=");
        Add("p.rating", minRating, ">=");

        // An explicit sortBy always wins. Otherwise rank by text relevance when
        // there is a query (the old code ordered by rating regardless, so a weak
        // match with good reviews outranked an exact one), else by rating.
        string order;
        if (sortBy is not null && SortClauses.TryGetValue(sortBy, out var clause))
        {
            order = clause;
        }
        else if (relevance is not null)
        {
            order = $"{relevance} DESC, {DefaultSortClause}";
        }
        else
        {
            order = DefaultSortClause;
        }

        var clampedLimit = ClampLimit(limit);
        parameters.Add("limit", clampedLimit);

        var sql = $@"
            SELECT p.id, p.name, p.description, p.category, p.brand, p.price,
                   p.original_price, p.rating, p.review_count, p.image_url
            FROM products p
            WHERE {string.Join(" AND ", conditions)}
            ORDER BY {order}
            LIMIT @limit";

        await using var conn = await _pool.OpenAsync();
        var rows = await conn.QueryAsync(sql, parameters);
        return rows.Select(r => new ProductSummary(
            Id: ((Guid)r.id).ToString(),
            Name: (string)r.name,
            Description: Truncate((string?)r.description ?? "", 150),
            Category: (string)r.category,
            Brand: (string?)r.brand ?? "",
            Price: (decimal)r.price,
            OriginalPrice: r.original_price is null ? null : (decimal)r.original_price,
            OnSale: r.original_price is not null && (decimal)r.price < (decimal)r.original_price,
            Rating: (decimal)r.rating,
            ReviewCount: (int)r.review_count,
            ImageUrl: (string?)r.image_url
        )).ToList();
    }

    [Description("Get complete details for a specific product including full specs.")]
    public async Task<object> GetProductDetails(
        [Description("UUID of the product")] string productId
    )
    {
        if (!Guid.TryParse(productId, out var id))
        {
            return ToolError.NotAnId("get_product_details", "product id", productId, "search_products");
        }

        await using var conn = await _pool.OpenAsync();
        var row = await conn.QueryFirstOrDefaultAsync(
            @"SELECT id, name, description, category, brand, price, original_price,
                     image_url, rating, review_count, specs
              FROM products WHERE id = @id",
            new { id }
        );
        if (row is null)
        {
            return ToolError.NotFound("get_product_details", "product", productId);
        }

        Dictionary<string, JsonElement>? specs = null;
        if (row.specs is not null)
        {
            var raw = row.specs is string s ? s : row.specs.ToString();
            if (!string.IsNullOrWhiteSpace(raw))
            {
                specs = JsonSerializer.Deserialize<Dictionary<string, JsonElement>>(raw);
            }
        }

        return new ProductDetails(
            Id: ((Guid)row.id).ToString(),
            Name: (string)row.name,
            Description: (string?)row.description ?? "",
            Category: (string)row.category,
            Brand: (string?)row.brand ?? "",
            Price: (decimal)row.price,
            OriginalPrice: row.original_price is null ? null : (decimal)row.original_price,
            OnSale: row.original_price is not null && (decimal)row.price < (decimal)row.original_price,
            Rating: (decimal)row.rating,
            ReviewCount: (int)row.review_count,
            ImageUrl: (string?)row.image_url,
            Specs: specs
        );
    }

    [Description("Compare 2-3 products side by side on key attributes.")]
    public async Task<List<ProductDetails>> CompareProducts(
        [Description("List of 2-3 product UUIDs")] List<string> productIds
    )
    {
        if (productIds.Count < 2 || productIds.Count > 3)
        {
            return [];
        }

        var results = new List<ProductDetails>(productIds.Count);
        foreach (var pid in productIds)
        {
            // A ToolError here means that one id was bad or inaccessible. Skip it
            // rather than failing the whole comparison — the caller asked about
            // several products and the others are still answerable.
            if (await GetProductDetails(pid) is ProductDetails details)
            {
                results.Add(details);
            }
        }
        return results;
    }

    [Description("Get trending products based on recent order volume.")]
    public async Task<List<TrendingProduct>> GetTrendingProducts(
        [Description("Optional category filter")] string? category = null,
        [Description("Trending period in days")] int days = 30,
        [Description("Max results")] int limit = 10
    )
    {
        var sql = @"
            SELECT p.id, p.name, p.category, p.brand, p.price, p.rating,
                   COUNT(oi.id) AS order_count,
                   COALESCE(SUM(oi.quantity), 0) AS units_sold
            FROM products p
            JOIN order_items oi ON oi.product_id = p.id
            JOIN orders o ON oi.order_id = o.id
            WHERE o.created_at >= NOW() - INTERVAL @days DAY
              AND (@category IS NULL OR p.category = @category)
            GROUP BY p.id, p.name, p.category, p.brand, p.price, p.rating
            ORDER BY units_sold DESC
            LIMIT @limit";

        await using var conn = await _pool.OpenAsync();
        var rows = await conn.QueryAsync(
            sql,
            new { days = days.ToString(), category, limit = ClampLimit(limit) }
        );
        return rows.Select(r => new TrendingProduct(
            Id: ((Guid)r.id).ToString(),
            Name: (string)r.name,
            Category: (string)r.category,
            Brand: (string?)r.brand ?? "",
            Price: (decimal)r.price,
            Rating: (decimal)r.rating,
            OrderCount: Convert.ToInt32(r.order_count),
            UnitsSold: Convert.ToInt32(r.units_sold)
        )).ToList();
    }

    [Description("Search products using semantic similarity via dense embeddings. Best for vague or descriptive queries like 'something cozy for winter' or 'gift for a tech enthusiast'.")]
    public async Task<List<SemanticSearchResult>> SemanticSearch(
        [Description("Descriptive search query in natural language")] string query,
        [Description("Max results")] int limit = 5
    )
    {
        await using var conn = await _pool.OpenAsync();
        limit = Math.Clamp(limit, 1, 50);
        var candidates = Math.Max(limit * 4, 20);
        var profile = _embeddingProfile;
        var hasEmbeddings = await conn.ExecuteScalarAsync<int?>(
            "SELECT 1 FROM product_embeddings WHERE embedding_model = @profile LIMIT 1", new { profile });
        var vector = hasEmbeddings.HasValue ? await EmbedAsync(query) : "[]";
        var relevance = TextScore("@query");
        var sql = $@"
        WITH {VectorScoresCte},
        vec AS (
            SELECT product_id, similarity,
                   ROW_NUMBER() OVER (ORDER BY similarity DESC, product_id) AS position
            FROM vector_scores WHERE similarity IS NOT NULL
            ORDER BY similarity DESC, product_id LIMIT @candidates
        ),
        fts AS (
            SELECT p.id AS product_id,
                   ROW_NUMBER() OVER (ORDER BY {relevance} DESC, p.id) AS position
            FROM products p
            WHERE p.is_active = TRUE AND {relevance} > 0
            ORDER BY {relevance} DESC, p.id LIMIT @candidates
        ),
        scores AS (
            SELECT product_id, similarity, 1.0 / ({RrfK} + position) AS score FROM vec
            UNION ALL
            SELECT product_id, NULL, 1.0 / ({RrfK} + position) AS score FROM fts
        ),
        fused AS (
            SELECT product_id, MAX(similarity) AS similarity, SUM(score) AS score
            FROM scores GROUP BY product_id
        )
        SELECT p.id, p.name, p.description, p.category, p.brand, p.price, p.rating, p.image_url,
               fu.similarity, fu.score
        FROM fused fu
        JOIN products p ON p.id = fu.product_id
        ORDER BY fu.score DESC, p.rating DESC, p.id
        LIMIT @limit";
        var rows = await conn.QueryAsync(sql, new { vector, profile, query = SearchTerms(query), candidates, limit });
        return rows.Select(r => new SemanticSearchResult(
            Id: ((Guid)r.id).ToString(),
            Name: (string)r.name,
            Description: Truncate((string?)r.description ?? "", 150),
            Category: (string)r.category,
            Brand: (string?)r.brand ?? "",
            Price: (decimal)r.price,
            Rating: (decimal)r.rating,
            // Null when only the text arm matched — the product has no embedding
            // row, or ranked outside the vector candidate window.
            Similarity: r.similarity is null ? (double?)null : Math.Round((double)r.similarity, 3),
            Score: Math.Round(Convert.ToDouble(r.score), 5),
            ImageUrl: (string?)r.image_url
        )).ToList();
    }

    [Description("Find products similar to a given product based on embedding similarity.")]
    public async Task<List<SimilarProductResult>> FindSimilarProducts(
        [Description("UUID of the reference product")] string productId,
        [Description("Max results")] int limit = 5
    )
    {
        if (!Guid.TryParse(productId, out var pid))
        {
            return new List<SimilarProductResult> { new(Error: $"No embedding found for product {productId}") };
        }

        await using var conn = await _pool.OpenAsync();

        var refVectorText = await conn.QuerySingleOrDefaultAsync<string?>(
            $@"SELECT pe.embedding FROM product_embeddings pe JOIN products p ON p.id = pe.product_id
               WHERE pe.product_id = @pid AND pe.embedding_model = @profile AND {CurrentEmbedding}
               ORDER BY pe.created_at DESC LIMIT 1",
            new { pid, profile = _embeddingProfile }
        );
        if (refVectorText is null)
        {
            return new List<SimilarProductResult> { new(Error: $"No embedding found for product {productId}") };
        }

        var rows = await conn.QueryAsync(
            $@"WITH {VectorScoresCte}
              SELECT p.id, p.name, p.category, p.brand, p.price, p.rating, s.similarity
              FROM vector_scores s JOIN products p ON p.id = s.product_id
              WHERE p.id <> @pid AND s.similarity IS NOT NULL
              ORDER BY s.similarity DESC, p.id LIMIT @limit",
            new { vector = refVectorText, pid, profile = _embeddingProfile, limit = Math.Clamp(limit, 1, 50) }
        );
        return rows.Select(r => new SimilarProductResult(
            Id: ((Guid)r.id).ToString(),
            Name: (string)r.name,
            Category: (string)r.category,
            Brand: (string?)r.brand ?? "",
            Price: (decimal)r.price,
            Rating: (decimal)r.rating,
            Similarity: Math.Round((double)r.similarity, 3)
        )).ToList();
    }

    private async Task<string> EmbedAsync(string text)
    {
        return await _embeddingProvider.EmbedAsVectorLiteralAsync(text);
    }

    private static string Truncate(string value, int max) =>
        value.Length <= max ? value : value[..max];
}

public sealed record ProductSummary(
    string Id,
    string Name,
    string Description,
    string Category,
    string Brand,
    decimal Price,
    decimal? OriginalPrice,
    bool OnSale,
    decimal Rating,
    int ReviewCount,
    string? ImageUrl
);

public sealed record ProductDetails(
    string Id,
    string Name,
    string Description,
    string Category,
    string Brand,
    decimal Price,
    decimal? OriginalPrice,
    bool OnSale,
    decimal Rating,
    int ReviewCount,
    string? ImageUrl,
    Dictionary<string, JsonElement>? Specs
);

public sealed record TrendingProduct(
    string Id,
    string Name,
    string Category,
    string Brand,
    decimal Price,
    decimal Rating,
    int OrderCount,
    int UnitsSold
);

public sealed record SemanticSearchResult(
    string Id,
    string Name,
    string Description,
    string Category,
    string Brand,
    decimal Price,
    decimal Rating,
    // Null when only the full-text arm surfaced this product, so it carries no
    // cosine similarity. Mirrors Python's `"similarity": None`.
    double? Similarity,
    // Fused Reciprocal Rank Fusion score across the vector and text arms.
    double Score,
    string? ImageUrl
);

/// <summary>
/// Mirrors Python's <c>find_similar_products</c>, which returns
/// <c>[{"error": "..."}]</c> (a one-element list, not an exception) when the
/// reference product has no stored embedding — every field but
/// <see cref="Error"/> is optional so both shapes serialize cleanly.
/// </summary>
public sealed record SimilarProductResult(
    string? Id = null,
    string? Name = null,
    string? Category = null,
    string? Brand = null,
    decimal? Price = null,
    decimal? Rating = null,
    double? Similarity = null,
    string? Error = null
);
