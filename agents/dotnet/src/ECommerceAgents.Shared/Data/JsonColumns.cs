using System.Text.Json;

namespace ECommerceAgents.Shared.Data;

public static class JsonColumns
{
    public static string[]? StringArray(string? value) =>
        value is null ? null : JsonSerializer.Deserialize<string[]>(value);
}
