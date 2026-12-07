using System.Data;
using Dapper;

namespace ECommerceAgents.Shared.Data;

public static class MySqlWrites
{
    public static async Task<Guid> InsertAsync(
        this IDbConnection connection, string sql, object parameters, IDbTransaction? transaction = null)
    {
        var id = await connection.InsertIfSelectedAsync(sql, parameters, transaction);
        return id ?? throw new InvalidOperationException("The insert did not create a row.");
    }

    public static async Task<Guid?> InsertIfSelectedAsync(
        this IDbConnection connection, string sql, object parameters, IDbTransaction? transaction = null)
    {
        var id = Guid.NewGuid();
        var values = new DynamicParameters(parameters);
        values.Add("insertId", id);
        return await connection.ExecuteAsync(sql, values, transaction) == 1 ? id : null;
    }

    public static async Task<dynamic> InsertAndFetchAsync(
        this IDbConnection connection, string sql, string select, object parameters)
    {
        using var transaction = connection.BeginTransaction();
        var id = await connection.InsertAsync(sql, parameters, transaction);
        var row = await connection.QuerySingleAsync(select, new { insertId = id }, transaction);
        transaction.Commit();
        return row;
    }

    public static async Task<dynamic?> UpdateAndFetchAsync(
        this IDbConnection connection, string sql, string select, object parameters)
    {
        using var transaction = connection.BeginTransaction();
        var changed = await connection.ExecuteAsync(sql, parameters, transaction);
        var row = changed == 0 ? null : await connection.QuerySingleAsync(select, parameters, transaction);
        transaction.Commit();
        return row;
    }
}
