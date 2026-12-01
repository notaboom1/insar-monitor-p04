using System.Text.Json;
using PsInsar.Integration;

if (args.Length is < 5 or > 6)
{
    Console.Error.WriteLine("Usage: ClientSmoke worker-executable stack.h5 cancel-stack.h5 config.json output-root [fake-workers-directory]");
    return 2;
}

string worker = Path.GetFullPath(args[0]);
string stack = Path.GetFullPath(args[1]);
string cancelStack = Path.GetFullPath(args[2]);
using JsonDocument config = JsonDocument.Parse(File.ReadAllText(args[3]));
string output = Path.GetFullPath(args[4]);
Directory.CreateDirectory(output);
string? fakes = args.Length == 6 ? Path.GetFullPath(args[5]) : null;
var client = new PsInsarWorkerClient(worker, new PsInsarClientOptions
{
    JobTimeout = TimeSpan.FromMinutes(3), CancellationGracePeriod = TimeSpan.FromSeconds(10)
});
var checks = new List<object>();
int failed = 0;
string fresh = Guid.NewGuid().ToString("N");
string JobPath(string label) => Path.Combine(output, fresh + "-" + label);
void Assert(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}
async Task Check(string name, Func<Task> body)
{
    var watch = System.Diagnostics.Stopwatch.StartNew();
    try
    {
        await body();
        checks.Add(new { name, passed = true, seconds = watch.Elapsed.TotalSeconds });
        Console.WriteLine("PASS " + name);
    }
    catch (Exception error)
    {
        failed++;
        checks.Add(new { name, passed = false, seconds = watch.Elapsed.TotalSeconds,
            error_type = error.GetType().Name, message = error.Message });
        Console.WriteLine("FAIL " + name + ": " + error.Message);
    }
}

await Check("actual_worker_success_and_verified_resume", async () =>
{
    int progressCount = 0;
    string runDirectory = JobPath("success");
    PsInsarRunResult result = await client.RunAsync(stack, runDirectory, config.RootElement,
        progress: new ImmediateProgress(p => Interlocked.Increment(ref progressCount)));
    Assert(progressCount > 0, "The actual worker must emit progress.");
    Assert(result.Artifacts.ContainsKey("result_h5"), "HDF5 artifact is missing.");
    Assert(result.ScientificStatus == "NOT_INDEPENDENTLY_VALIDATED", "Computational completion was relabelled as scientific acceptance.");
    DateTime stamp = File.GetLastWriteTimeUtc(result.Artifacts["result_h5"]);
    PsInsarRunResult resumed = await client.RunAsync(stack, runDirectory, config.RootElement,
        new PsInsarJobOptions { Resume = true });
    Assert(resumed.Artifacts["result_h5"] == result.Artifacts["result_h5"], "Resume changed the artifact path.");
    Assert(File.GetLastWriteTimeUtc(resumed.Artifacts["result_h5"]) == stamp, "Completed resume rewrote its result.");
});

await Check("actual_worker_error_terminal", async () =>
{
    using var invalid = JsonDocument.Parse("{\"unknown_configuration_field\":true}");
    try
    {
        await client.RunAsync(stack, JobPath("error"), invalid.RootElement);
        throw new InvalidOperationException("Expected a worker InputError.");
    }
    catch (PsInsarWorkerException error)
    {
        Assert(error.WorkerErrorType == "InputError", "Worker error type was not retained.");
        Assert(error.ExitCode == 0, "The request-level error should retain the normal worker-loop exit.");
    }
});

await Check("actual_worker_cooperative_cancel", async () =>
{
    using var cancellation = new CancellationTokenSource();
    var progress = new ImmediateProgress(p => cancellation.Cancel());
    try
    {
        await client.RunAsync(cancelStack, JobPath("cancel"), config.RootElement,
            progress: progress, cancellationToken: cancellation.Token);
        throw new InvalidOperationException("The deliberately larger job completed before the cancellation test could exercise cancellation.");
    }
    catch (PsInsarWorkerCancelledException error)
    {
        Assert(!error.ForcedTermination, "The actual worker did not acknowledge cooperative cancellation.");
    }
});

await Check("actual_worker_tiled_run", async () =>
{
    using var tile = JsonDocument.Parse("{\"tile_size_m\":240,\"halo_m\":120}");
    PsInsarRunResult result = await client.RunAsync(stack, JobPath("tiled"), config.RootElement,
        new PsInsarJobOptions { Method = PsInsarMethod.RunTiled, TileConfiguration = tile.RootElement });
    Assert(result.Artifacts.ContainsKey("result_h5"), "Tiled run has no merged HDF5 artifact.");
    Assert(result.Artifacts.Values.All(File.Exists), "Tiled artifact is missing.");
});

if (fakes is not null)
{
    PsInsarWorkerClient Fake(string mode) => new(Path.Combine(fakes, mode), new PsInsarClientOptions
    {
        MaxLineCharacters = 1024, MaxStderrCharacters = 2048,
        CancellationGracePeriod = TimeSpan.FromMilliseconds(250), TerminalExitTimeout = TimeSpan.FromSeconds(1),
        JobTimeout = TimeSpan.FromSeconds(5)
    });
    await Check("child_thread_settings_are_private", async () =>
    {
        string[] names = ["PSINSAR_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"];
        string?[] before = names.Select(Environment.GetEnvironmentVariable).ToArray();
        var threadedClient = new PsInsarWorkerClient(Path.Combine(fakes, "check-threads"),
            new PsInsarClientOptions { NativeThreadCount = 2, JobTimeout = TimeSpan.FromSeconds(5) });
        await threadedClient.RunAsync(stack, JobPath("threads"));
        Assert(names.Select(Environment.GetEnvironmentVariable).SequenceEqual(before),
            "The client modified the host process environment.");
    });
    foreach (string mode in new[] { "wrong-id", "duplicate-json", "oversized-line", "extra-after-terminal", "partial-line" })
    {
        await Check("strict_protocol_" + mode, async () =>
        {
            try
            {
                await Fake(mode).RunAsync(stack, JobPath(mode));
                throw new InvalidOperationException("Invalid fake-worker protocol was accepted.");
            }
            catch (PsInsarWorkerException) { }
        });
    }
    await Check("forced_cancel_and_bounded_stderr", async () =>
    {
        using var cancellation = new CancellationTokenSource(TimeSpan.FromMilliseconds(400));
        try
        {
            await Fake("hang").RunAsync(stack, JobPath("forced-cancel"), cancellationToken: cancellation.Token);
            throw new InvalidOperationException("Non-cooperative fake worker was not cancelled.");
        }
        catch (PsInsarWorkerCancelledException error)
        {
            Assert(error.ForcedTermination, "Forced cancellation was not reported.");
            Assert(error.StderrTail.Length is > 0 and <= 2048, "Stderr was not drained into a bounded tail.");
        }
    });
    await Check("job_timeout_terminates_owned_child", async () =>
    {
        var timeoutClient = new PsInsarWorkerClient(Path.Combine(fakes, "hang"), new PsInsarClientOptions
        {
            JobTimeout = TimeSpan.FromMilliseconds(400), CancellationGracePeriod = TimeSpan.FromMilliseconds(250),
            MaxStderrCharacters = 2048
        });
        try
        {
            await timeoutClient.RunAsync(stack, JobPath("timeout"));
            throw new InvalidOperationException("Expected the configured timeout.");
        }
        catch (TimeoutException error)
        {
            Assert(error.Data["ForcedTermination"] is true, "Timed-out child was not forcibly stopped.");
        }
    });
}

var report = new { kind = "dotnet_worker_client_smoke", platform = Environment.OSVersion.ToString(),
    runtime = Environment.Version.ToString(), passed = failed == 0, failed, checks };
string text = JsonSerializer.Serialize(report, new JsonSerializerOptions { WriteIndented = true });
File.WriteAllText(Path.Combine(output, "dotnet_smoke_report.json"), text);
Console.WriteLine(text);
return failed == 0 ? 0 : 1;

internal sealed class ImmediateProgress(Action<PsInsarProgress> callback) : IProgress<PsInsarProgress>
{
    public void Report(PsInsarProgress value) => callback(value);
}
