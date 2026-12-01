# .NET 8 worker client

`PsInsarWorkerClient.cs` is a framework-neutral class library example for an
application that bundles the PS-InSAR worker executable. It has no external
NuGet dependencies. Your application owns its UI and installer; the client
launches the executable included in that installer.

## Verification status

The client and its console smoke harness compiled in this Linux development
environment with Microsoft's .NET SDK 8.0.428, with zero warnings and errors.
The live harness exercised the actual Python worker through the same process
protocol, including execution, verified resume, tiled execution, request error,
and cooperative cancellation. Additional executable probes exercise malformed
protocol output, bounded stderr, timeout termination, and child-only thread
settings. The same twelve checks subsequently passed against the fresh
PyInstaller Linux worker executable directly. See
`verification/dotnet_client_report.json` for the source-worker run and
`verification/dotnet_frozen_client_report.json` for the frozen executable's
SHA-256, bundled source marker and observed checks. Reproduction steps are in
`examples/dotnet-smoke/README.md`.

This does **not** establish a native Windows integration pass. Build and run
the harness against the frozen Windows worker on the Windows build machine
before release. The downloaded verification SDK is not part of this package.

```powershell
dotnet build examples/dotnet/PsInsar.WorkerClient.csproj --configuration Release
```

## Use from a desktop application

Reference this project, or copy its source into your .NET 8 application.
Set the executable path to the actual worker in your application's installed
engine directory. A host does not need to expose Python or a command shell.

```csharp
using System.Text.Json;
using PsInsar.Integration;

var client = new PsInsarWorkerClient(
    Path.Combine(AppContext.BaseDirectory, "engines", "psinsar", "psinsar-worker.exe"),
    new PsInsarClientOptions
    {
        NativeThreadCount = 1,
        JobTimeout = TimeSpan.FromHours(8),
        CancellationGracePeriod = TimeSpan.FromSeconds(20)
    });

using var configuration = JsonDocument.Parse("""
{
  "unwrap_backend": "space_time",
  "space_time": { "max_gap_days": 48, "temporal_neighbors": 3 }
}
""");
using var cancellation = new CancellationTokenSource();

// Construct Progress<T> on the UI thread when UI-context delivery is desired.
var progress = new Progress<PsInsarProgress>(p =>
    Console.WriteLine($"{p.Stage}: {p.Fraction:P0}"));

try
{
    PsInsarRunResult result = await client.RunAsync(
        stackPath: @"C:\InSAR data\prepared_stack.h5",
        outputDirectory: @"C:\InSAR data\runs\run-001",
        configuration: configuration.RootElement,
        progress: progress,
        cancellationToken: cancellation.Token);

    foreach (var artifact in result.Artifacts)
        Console.WriteLine($"{artifact.Key}: {artifact.Value}");
    Console.WriteLine(result.ScientificStatus);
    Console.WriteLine(result.QualityStatus);
}
catch (PsInsarWorkerCancelledException)
{
    // A Cancel button calls cancellation.Cancel(). The client requests graceful
    // cancellation first; the run can then be resumed in a separate invocation.
}
catch (PsInsarWorkerException error)
{
    Console.Error.WriteLine(error.Message);
    Console.Error.WriteLine(error.StderrTail);
}
```

The backend setting above is illustrative. Choose the scientific configuration
for the data's spatial support and acquisition cadence. The client preserves
all reported quality and scientific-status fields.

For a tiled run, pass a `PsInsarJobOptions` instance:

```csharp
using var tileConfiguration = JsonDocument.Parse("""
{ "tile_size_m": 2000, "halo_m": 400 }
""");
var job = new PsInsarJobOptions
{
    Method = PsInsarMethod.RunTiled,
    TileConfiguration = tileConfiguration.RootElement,
    Resume = false,
    MaxMemoryMb = 4096
};
var result = await client.RunAsync(stackPath, outputDirectory,
    configuration.RootElement, job, progress, cancellation.Token);
```

Check the current Python `TileConfig` field names before changing tile policy.
For a resume, use the identical stack, configuration, controls, and output
directory with `Resume = true`. The worker enforces input and artifact hashes.

## Behaviour

- One process and one string request ID belong to each `RunAsync` invocation.
- Arguments use `ProcessStartInfo.ArgumentList`; `UseShellExecute` is false.
- The working directory is explicit and defaults to the executable's directory.
- Stdout is strict UTF-8 NDJSON. Duplicate JSON fields, incorrect IDs, invalid
  event shapes, oversized lines, missing terminal events, and output after a
  terminal event are rejected.
- Stdout and stderr are drained concurrently. Only a bounded stderr tail is
  retained; stderr uses UTF-8 with replacement for malformed diagnostic bytes.
- Configuration JSON is serialized as data. It is never inserted into a shell
  command or concatenated into executable arguments.
- A unique cancellation file is created only when cancellation is requested.
  After the grace period, the client may terminate only its own worker process.
  It does not search for or terminate other Python processes.
- A completed terminal event is accepted only after a clean zero-code exit.
  Completion can win a cancellation race if the worker already finished.
- An optional job timeout follows the same graceful cancellation procedure.
- `PSINSAR_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, and
  `MKL_NUM_THREADS` default to `1` in the child process only. Override
  `NativeThreadCount` within `1..256` after measuring your workloads. The
  parent's environment is unchanged; the frozen worker reads the same
  `PSINSAR_NUM_THREADS` value before importing its numerical libraries.
- Completed artifacts remain in the output directory. Temporary cancellation
  files are cleaned up after exit. If the process cannot be terminated, its
  signal is retained and the client reports the shutdown failure.

## Relevant .NET APIs

- https://learn.microsoft.com/dotnet/api/system.diagnostics.processstartinfo.argumentlist
- https://learn.microsoft.com/dotnet/api/system.diagnostics.process.waitforexitasync
- https://learn.microsoft.com/dotnet/api/system.io.streamreader.readasync
- https://learn.microsoft.com/dotnet/api/system.io.streamwriter.writelineasync

These references document the platform APIs. They are not evidence that this
example has passed a native Windows integration run.
