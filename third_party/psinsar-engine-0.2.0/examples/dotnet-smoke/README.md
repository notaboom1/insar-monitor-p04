# .NET worker-client smoke harness

This developer harness invokes the client against a real worker and checks
execution, integrity-checked resume, error reporting, cooperative cancellation,
and tiled execution. Input paths containing Unicode and spaces can be used.
It writes `dotnet_smoke_report.json` in the supplied output directory and
returns a nonzero exit status if any check fails. Each invocation uses new
job directories, so an old success cannot satisfy a new test.

The harness has no external NuGet packages. Prepare the small deterministic
synthetic inputs from an installed development checkout:

```powershell
python examples/dotnet-smoke/prepare_fixtures.py C:\Temp\psinsar-dotnet-fixtures
dotnet build examples/dotnet-smoke/PsInsar.ClientSmoke.csproj --configuration Release
dotnet run --project examples/dotnet-smoke/PsInsar.ClientSmoke.csproj --configuration Release --no-build -- C:\MyApp\engines\psinsar\psinsar-worker.exe C:\Temp\psinsar-dotnet-fixtures\stack.h5 C:\Temp\psinsar-dotnet-fixtures\cancel-stack.h5 C:\Temp\psinsar-dotnet-fixtures\config.json C:\Temp\psinsar-dotnet-results
```

The fixture directory must not already contain the generated fixture files.
Python is used here only to prepare development test data. It is not a runtime
requirement of an application that ships the frozen worker.

On POSIX, fixture preparation also creates executable protocol probes and a
source-worker launcher. The optional final argument enables those probes:

```bash
python examples/dotnet-smoke/prepare_fixtures.py /tmp/psinsar-dotnet-fixtures
dotnet run --project examples/dotnet-smoke/PsInsar.ClientSmoke.csproj --configuration Release -- /tmp/psinsar-dotnet-fixtures/python-worker /tmp/psinsar-dotnet-fixtures/stack.h5 /tmp/psinsar-dotnet-fixtures/cancel-stack.h5 /tmp/psinsar-dotnet-fixtures/config.json /tmp/psinsar-dotnet-results /tmp/psinsar-dotnet-fixtures/fake-workers
```

The probes verify rejection of a wrong request ID, duplicate JSON properties,
an oversized stdout line, an event after a terminal event, and an incomplete
NDJSON line. A deliberately unresponsive child checks forced termination and
bounded stderr drainage. Another probe verifies that `NativeThreadCount = 2`
reaches every child thread setting without changing the host environment.
These Python executable probes are POSIX development tools. The four actual
worker checks run without them on Windows.

Observed Linux evidence is recorded in `verification/dotnet_client_report.json`
and `verification/dotnet_frozen_client_report.json`. The latter ran all twelve
checks against the actual frozen executable, including the four real worker
checks, without the source-worker launcher.
The process-client checks establish communication and lifecycle behavior, not
independent scientific accuracy or Windows installer acceptance.
