using System.Text.Json;
using System.Security.Cryptography;
using System.Text;
using Tools.Types;

// Read-only observation of an existing local Desktop owner.
var output = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
void Emit(object value) => Console.WriteLine(JsonSerializer.Serialize(value, output));
if (args.Length != 3 || args[0] != "observe" || !Guid.TryParse(args[1], out _))
{ Emit(new { disposition="not_started", detail="Invalid bridge arguments." }); return 2; }
var tid = args[1];
var home = Environment.GetEnvironmentVariable("CODEX_HOME") ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".codex");
bool IsProtected()
{
    var protectionFile = Path.Combine(home, "context-keeper-protected-threads.json");
    if (File.Exists(protectionFile))
    {
        var protectedIds = JsonSerializer.Deserialize<string[]>(File.ReadAllText(protectionFile)) ?? throw new FormatException();
        if (protectedIds.Any(id => !Guid.TryParse(id, out _))) throw new FormatException();
        return protectedIds.Any(id => Guid.Parse(id) == Guid.Parse(tid));
    }
    return false;
}
try
{
    if (IsProtected())
    { Emit(new { disposition="not_started", detail="Thread excluded by local protection settings." }); return 2; }
}
catch
{ Emit(new { disposition="not_started", detail="Invalid local protection settings; operation stopped." }); return 2; }
string ContextKey(CodexContextSnapshot snapshot) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(
    snapshot.ContextWindow + "|" + string.Join("|", snapshot.Compactions.Where(c => c.ItemCompleted && c.TurnStatus == "completed")
        .Select(c => c.ItemId).OrderBy(id => id, StringComparer.Ordinal)))));
using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(3));
try
{
    await using var stream = new CodexContextStream(tid);
    var before = await stream.ReadAsync(timeout.Token);
    Emit(new { disposition="observed", threadId=tid, before.OwnerId, before.Idle, before.UsedTokens,
        before.ContextWindow, remainingTokens=before.ContextWindow - before.UsedTokens,
        contextKey=ContextKey(before), before.Revision });
    return 0;
}
catch(Exception ex)
{ Emit(new { disposition="not_started", detail=ex.GetType().Name+": "+ex.Message }); return 1; }
