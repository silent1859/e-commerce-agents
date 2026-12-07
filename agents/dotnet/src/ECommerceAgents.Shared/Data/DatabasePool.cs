using ECommerceAgents.Shared.Configuration;
using MySqlConnector;

namespace ECommerceAgents.Shared.Data;

/// <summary>
/// Thin wrapper around <see cref="MySqlDataSource"/> — equivalent to
/// Python's <c>shared/db.py</c> MySQL pool. Agents register a singleton
/// <see cref="DatabasePool"/> in DI and pull connections from it rather
/// than building a <see cref="MySqlDataSourceBuilder"/> ad-hoc.
/// </summary>
public sealed class DatabasePool : IAsyncDisposable
{
    private readonly MySqlDataSource _dataSource;

    public DatabasePool(AgentSettings settings)
    {
        var connectionString = MySqlConnectionString.FromUrl(settings.DatabaseUrl);
        var builder = new MySqlDataSourceBuilder(connectionString);
        _dataSource = builder.Build();
    }

    public MySqlDataSource DataSource => _dataSource;

    public async ValueTask<MySqlConnection> OpenAsync(CancellationToken ct = default)
    {
        var connection = await _dataSource.OpenConnectionAsync(ct);
        try
        {
            await using var command = new MySqlCommand("SET SESSION time_zone = '+00:00'", connection);
            await command.ExecuteNonQueryAsync(ct);
            return connection;
        }
        catch
        {
            await connection.DisposeAsync();
            throw;
        }
    }

    public ValueTask DisposeAsync() => _dataSource.DisposeAsync();
}

/// <summary>
/// Converts a Python-style DSN (<c>mysql://user:pass@host:port/db</c>)
/// into an MySqlConnector keyword connection string.
/// </summary>
public static class MySqlConnectionString
{
    public static string FromUrl(string url)
    {
        if (string.IsNullOrWhiteSpace(url))
        {
            throw new ArgumentException("DATABASE_URL is empty", nameof(url));
        }

        // Let MySqlConnector handle keyword strings directly.
        if (!url.Contains("://", StringComparison.Ordinal))
        {
            return WithDefaults(new MySqlConnectionStringBuilder(url)).ConnectionString;
        }

        var uri = new Uri(url);
        if (uri.Scheme != "mysql")
            throw new ArgumentException("DATABASE_URL must use mysql://", nameof(url));
        var userInfo = uri.UserInfo.Split(':', 2);
        var username = Uri.UnescapeDataString(userInfo[0]);
        var password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : string.Empty;
        var database = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/'));

        var builder = new MySqlConnectionStringBuilder
        {
            Server = uri.Host,
            Port = (uint)(uri.Port > 0 ? uri.Port : 3306),
            UserID = username,
            Password = password,
            Database = database,

        };
        foreach (var pair in uri.Query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var parts = pair.Split('=', 2);
            if (parts.Length != 2) continue;
            string value = Uri.UnescapeDataString(parts[1]);
            switch (parts[0])
            {
                case "ssl-mode":
                    builder.SslMode = value.ToUpperInvariant() switch
                    {
                        "DISABLED" => MySqlSslMode.Disabled,
                        "REQUIRED" => MySqlSslMode.Required,
                        "VERIFY_CA" => MySqlSslMode.VerifyCA,
                        "VERIFY_IDENTITY" => MySqlSslMode.VerifyFull,
                        _ => throw new ArgumentException("Invalid MySQL ssl-mode", nameof(url)),
                    };
                    break;
                case "ssl-ca":
                    builder.SslCa = value;
                    break;
            }
        }
        return WithDefaults(builder).ConnectionString;
    }
    private static MySqlConnectionStringBuilder WithDefaults(MySqlConnectionStringBuilder builder)
    {
        builder.GuidFormat = MySqlGuidFormat.Char36;
        builder.DateTimeKind = MySqlDateTimeKind.Utc;
        builder.TreatTinyAsBoolean = true;
        return builder;
    }
}
