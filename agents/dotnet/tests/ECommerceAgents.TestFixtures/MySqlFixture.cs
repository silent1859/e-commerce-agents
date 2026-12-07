using System.IO;
using System.Threading.Tasks;
using Testcontainers.MySql;
using Xunit;

namespace ECommerceAgents.TestFixtures;

/// <summary>
/// One MySql testcontainer per test session. Schema loaded from <c>docker/mysql/init.sql</c>
/// so the test DB matches production. Never mock asyncpg/MySqlConnector — tests run against a real DB.
/// </summary>
public sealed class MySqlFixture : IAsyncLifetime
{
    public MySqlContainer Container { get; } = new MySqlBuilder("mysql:8.4")
        .WithDatabase("ecommerce_test")
        .WithUsername("test")
        .WithPassword("test")
        .WithCommand("--log-bin-trust-function-creators=1", "--default-time-zone=+00:00")
        .Build();

    public string ConnectionString => Container.GetConnectionString() + ";GuidFormat=Char36;DateTimeKind=Utc;";

    public async Task InitializeAsync()
    {
        await Container.StartAsync();
        await ApplySchemaAsync();
    }

    public async Task DisposeAsync()
    {
        await Container.DisposeAsync();
    }

    private async Task ApplySchemaAsync()
    {
        // Walk up to the repo root to find docker/mysql/init.sql. Keeps the schema single-sourced.
        var dir = new DirectoryInfo(Directory.GetCurrentDirectory());
        while (dir != null && !File.Exists(Path.Combine(dir.FullName, "docker", "mysql", "init.sql")))
        {
            dir = dir.Parent;
        }

        if (dir == null)
        {
            throw new FileNotFoundException(
                "Could not locate docker/mysql/init.sql walking up from the test working directory.");
        }

        var schema = await File.ReadAllTextAsync(Path.Combine(dir.FullName, "docker", "mysql", "init.sql"));
        await using var conn = new MySqlConnector.MySqlConnection(ConnectionString);
        await conn.OpenAsync();
        await using var cmd = new MySqlConnector.MySqlCommand(schema, conn);
        await cmd.ExecuteNonQueryAsync();
    }
}

[CollectionDefinition(nameof(MySqlCollection))]
public sealed class MySqlCollection : ICollectionFixture<MySqlFixture>
{
    // Marker type — tests that use the DB reference [Collection(nameof(MySqlCollection))].
}
