using Dapper;
using ECommerceAgents.Shared.A2A;
using ECommerceAgents.Shared.Configuration;
using ECommerceAgents.Shared.Context;
using ECommerceAgents.Shared.Data;
using ECommerceAgents.TestFixtures;
using FluentAssertions;
using Xunit;

namespace ECommerceAgents.Shared.Tests;

/// <summary>
/// Mirrors Python's <c>_rehydrate_history_from_session</c> (audit fix #14):
/// specialists rehydrate their own recent context straight from MySql
/// when no history is forwarded on the A2A payload.
/// </summary>
[Collection(nameof(LocalMySqlCollection))]
public sealed class HistoryRehydratorTests : IAsyncLifetime
{
    private readonly MySqlFixture _pg;
    private DatabasePool _pool = null!;

    public HistoryRehydratorTests(MySqlFixture pg) => _pg = pg;

    public async Task InitializeAsync()
    {
        _pool = new DatabasePool(new AgentSettings { DatabaseUrl = _pg.ConnectionString });
        await using var conn = await _pool.OpenAsync();
        await conn.ExecuteAsync("SET FOREIGN_KEY_CHECKS=0; TRUNCATE TABLE messages; TRUNCATE TABLE conversations; TRUNCATE TABLE users; SET FOREIGN_KEY_CHECKS=1");
    }

    public async Task DisposeAsync() => await _pool.DisposeAsync();

    [Fact]
    public async Task RehydrateAsync_ReturnsNullForEmptySessionId()
    {
        var result = await HistoryRehydrator.RehydrateAsync(_pool, "");
        result.Should().BeNull();
    }

    [Fact]
    public async Task RehydrateAsync_ReturnsNullForNonGuidSessionId()
    {
        var result = await HistoryRehydrator.RehydrateAsync(_pool, "not-a-conversation-id");
        result.Should().BeNull();
    }

    [Fact]
    public async Task RehydrateAsync_ReturnsNullForUnknownConversation()
    {
        using var _ = RequestContext.Scope("rehydrate@example.com", "customer", "", []);

        var result = await HistoryRehydrator.RehydrateAsync(_pool, Guid.NewGuid().ToString());
        result.Should().NotBeNull();
        result.Should().BeEmpty();
    }

    [Fact]
    public async Task RehydrateAsync_ReturnsNullWithoutACallerIdentity()
    {
        // The read is scoped to the caller's own conversation (#9), so an
        // absent X-User-Email refuses rather than reading unscoped.
        var conversationId = await SeedConversationAsync();
        using var _ = RequestContext.Scope("", "customer", "", []);

        var result = await HistoryRehydrator.RehydrateAsync(_pool, conversationId.ToString());

        result.Should().BeNull();
    }

    [Fact]
    public async Task RehydrateAsync_RefusesAConversationTheCallerDoesNotOwn()
    {
        // The session id reaches a specialist in a header, and on the
        // orchestrator's anonymous path it originates in the request body —
        // so knowing a conversation UUID must not be enough to read it.
        var conversationId = await SeedConversationAsync();
        await using (var conn = await _pool.OpenAsync())
        {
            await conn.ExecuteAsync(
                "INSERT INTO messages (conversation_id, role, content) VALUES (@cid, 'user', 'private')",
                new { cid = conversationId }
            );
            await conn.ExecuteAsync(
                "INSERT INTO users (email, password_hash, name, role) VALUES ('attacker@example.com', 'x', 'A', 'customer')"
            );
        }

        using var _ = RequestContext.Scope("attacker@example.com", "customer", "", []);

        var result = await HistoryRehydrator.RehydrateAsync(_pool, conversationId.ToString());

        result.Should().BeEmpty("another user's conversation must not be readable by id alone");
    }

    [Fact]
    public async Task RehydrateAsync_KeepsTheMostRecentMessagesWhenOverTheLimit()
    {
        // The gap that let the oldest-50 bug survive on this stack: Python has
        // this test, .NET never did. With ORDER BY ASC LIMIT 50 the assertion
        // below returns "m0".."m49" — the start of the conversation — so a
        // follow-up is answered without ever seeing what was just said.
        var conversationId = await SeedConversationAsync();
        await using (var conn = await _pool.OpenAsync())
        {
            for (var i = 0; i < 60; i++)
            {
                await conn.ExecuteAsync(
                    @"INSERT INTO messages (conversation_id, role, content, created_at)
                      VALUES (@cid, @role, @content, NOW() - INTERVAL @ago SECOND)",
                    new
                    {
                        cid = conversationId,
                        role = i % 2 == 0 ? "user" : "assistant",
                        content = $"m{i}",
                        ago = 60 - i,
                    }
                );
            }
        }

        using var _ = RequestContext.Scope("rehydrate@example.com", "customer", "", []);

        var result = await HistoryRehydrator.RehydrateAsync(_pool, conversationId.ToString());

        result.Should().NotBeNull();
        result!.Should().HaveCount(50);
        result![0].Content.Should().Be("m10");
        result[^1].Content.Should().Be("m59");
    }

    [Fact]
    public async Task RehydrateAsync_ReturnsChronologicalRoleFilteredHistory()
    {
        var conversationId = await SeedConversationAsync();
        await using (var conn = await _pool.OpenAsync())
        {
            await conn.ExecuteAsync(
                @"INSERT INTO messages (conversation_id, role, content, agent_name, created_at) VALUES
                  (@cid, 'user', 'q1', NULL, NOW() - INTERVAL '2 minutes'),
                  (@cid, 'assistant', 'a1', 'order-management', NOW() - INTERVAL '1 minutes'),
                  (@cid, 'system', 'ignored system row', NULL, NOW() - INTERVAL '30 seconds'),
                  (@cid, 'user', 'q2', NULL, NOW())",
                new { cid = conversationId }
            );
        }

        using var _ = RequestContext.Scope("rehydrate@example.com", "customer", "", []);

        var result = await HistoryRehydrator.RehydrateAsync(_pool, conversationId.ToString());

        result.Should().NotBeNull();
        result!.Select(h => (h.Role, h.Content)).Should().Equal(
            ("user", "q1"),
            ("assistant", "a1"),
            ("user", "q2")
        );
    }

    private async Task<Guid> SeedConversationAsync()
    {
        await using var conn = await _pool.OpenAsync();
        var userId = await conn.InsertAsync("INSERT INTO users (id, email, password_hash, name, role) VALUES (@insertId, 'rehydrate@example.com', 'x', 'R', 'customer')", new { });
        return await conn.InsertAsync("INSERT INTO conversations (id, user_id, title) VALUES (@insertId, @uid, 'test')",
            new { uid = userId }
        );
    }
}
