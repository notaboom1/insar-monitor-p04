using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;

namespace PsInsar.Integration;

public enum PsInsarMethod { Run, RunTiled }

public sealed record PsInsarClientOptions
{
    public string? WorkingDirectory { get; init; }
    public TimeSpan JobTimeout { get; init; } = Timeout.InfiniteTimeSpan;
    public TimeSpan CancellationGracePeriod { get; init; } = TimeSpan.FromSeconds(15);
    public TimeSpan TerminalExitTimeout { get; init; } = TimeSpan.FromSeconds(10);
    public TimeSpan KillWaitTimeout { get; init; } = TimeSpan.FromSeconds(5);
    public TimeSpan PipeDrainTimeout { get; init; } = TimeSpan.FromSeconds(5);
    public int MaxLineCharacters { get; init; } = 1_048_576;
    public int MaxRequestCharacters { get; init; } = 1_048_576;
    public int MaxStderrCharacters { get; init; } = 65_536;
    public int NativeThreadCount { get; init; } = 1;

    internal void Validate()
    {
        foreach (TimeSpan duration in new[] { CancellationGracePeriod, TerminalExitTimeout, KillWaitTimeout, PipeDrainTimeout })
            if (duration <= TimeSpan.Zero || duration > TimeSpan.FromDays(1))
                throw new ArgumentOutOfRangeException(nameof(duration), "Shutdown timeouts must be positive and at most one day.");
        if (JobTimeout != Timeout.InfiniteTimeSpan && (JobTimeout <= TimeSpan.Zero || JobTimeout > TimeSpan.FromDays(30)))
            throw new ArgumentOutOfRangeException(nameof(JobTimeout));
        if (MaxLineCharacters < 256 || MaxRequestCharacters < 256 || MaxStderrCharacters < 256)
            throw new ArgumentOutOfRangeException(nameof(MaxLineCharacters), "Stream limits must be at least 256 characters.");
        if (NativeThreadCount < 1 || NativeThreadCount > 256)
            throw new ArgumentOutOfRangeException(nameof(NativeThreadCount));
    }
}

public sealed record PsInsarJobOptions
{
    public PsInsarMethod Method { get; init; } = PsInsarMethod.Run;
    public JsonElement? TileConfiguration { get; init; }
    public bool Resume { get; init; }
    public string? StableControlsNpy { get; init; }
    public string? InputCacheDirectory { get; init; }
    public int? MaxMemoryMb { get; init; }
}

public sealed record PsInsarProgress(string RequestId, string Stage, double Fraction);

public sealed record PsInsarRunResult(
    string RequestId,
    IReadOnlyDictionary<string, string> Artifacts,
    string ScientificStatus,
    string QualityStatus,
    string StderrTail);

public sealed class PsInsarWorkerException : Exception
{
    public string? WorkerErrorType { get; }
    public string StderrTail { get; }
    public int? ExitCode { get; }

    public PsInsarWorkerException(string message, string stderrTail, int? exitCode,
        string? workerErrorType = null, Exception? inner = null) : base(message, inner)
    {
        WorkerErrorType = workerErrorType;
        StderrTail = stderrTail;
        ExitCode = exitCode;
    }
}

public sealed class PsInsarWorkerCancelledException : OperationCanceledException
{
    public string StderrTail { get; }
    public bool ForcedTermination { get; }

    public PsInsarWorkerCancelledException(string message, string stderrTail, bool forcedTermination,
        CancellationToken token) : base(message, token)
    {
        StderrTail = stderrTail;
        ForcedTermination = forcedTermination;
    }
}

/// <summary>
/// Framework-neutral client for psinsar.worker/1. Each job owns one child
/// process, one request ID, and one previously nonexistent cancellation signal.
/// Successful completion requires a valid completed event and exit code zero.
/// ScientificStatus is preserved; computational completion is not acceptance.
/// </summary>
public sealed class PsInsarWorkerClient
{
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private readonly string executable;
    private readonly string workingDirectory;
    private readonly PsInsarClientOptions options;

    public PsInsarWorkerClient(string workerExecutable, PsInsarClientOptions? options = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(workerExecutable);
        executable = Path.GetFullPath(workerExecutable);
        if (!File.Exists(executable))
            throw new FileNotFoundException("The bundled worker executable does not exist.", executable);
        this.options = options ?? new PsInsarClientOptions();
        this.options.Validate();
        workingDirectory = Path.GetFullPath(this.options.WorkingDirectory ?? Path.GetDirectoryName(executable)!);
        if (!Directory.Exists(workingDirectory))
            throw new DirectoryNotFoundException(workingDirectory);
    }

    /// <summary>
    /// Run a prepared stack. Configuration objects are passed as JSON without
    /// hand-assembled quoting. For tiling set job.Method=RunTiled and provide
    /// job.TileConfiguration. Cancellation requests cooperative shutdown first.
    /// If completion wins the cancellation race, the completed result is returned.
    /// </summary>
    public async Task<PsInsarRunResult> RunAsync(
        string stackPath,
        string outputDirectory,
        JsonElement? configuration = null,
        PsInsarJobOptions? job = null,
        IProgress<PsInsarProgress>? progress = null,
        CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        ArgumentException.ThrowIfNullOrWhiteSpace(stackPath);
        ArgumentException.ThrowIfNullOrWhiteSpace(outputDirectory);
        string input = Path.GetFullPath(stackPath);
        string output = Path.GetFullPath(outputDirectory);
        if (!File.Exists(input) && !Directory.Exists(input))
            throw new FileNotFoundException("Prepared stack does not exist.", input);
        job ??= new PsInsarJobOptions();
        string method = job.Method switch
        {
            PsInsarMethod.Run => "run",
            PsInsarMethod.RunTiled => "run_tiled",
            _ => throw new ArgumentOutOfRangeException(nameof(job.Method))
        };
        ValidateConfiguration(configuration, nameof(configuration));
        ValidateConfiguration(job.TileConfiguration, nameof(job.TileConfiguration));
        if (job.Method != PsInsarMethod.RunTiled && job.TileConfiguration.HasValue)
            throw new ArgumentException("TileConfiguration requires the RunTiled method.", nameof(job));
        if (job.MaxMemoryMb.HasValue && job.MaxMemoryMb.Value <= 0)
            throw new ArgumentOutOfRangeException(nameof(job.MaxMemoryMb));

        Directory.CreateDirectory(output);
        string requestId = Guid.NewGuid().ToString("N");
        // A separate temporary directory avoids modifying the job's immutable
        // artifact inventory or accidentally reusing an old cancellation flag.
        string signalDirectory = Path.Combine(Path.GetTempPath(), "psinsar-client-" + requestId);
        string cancelFile = Path.Combine(signalDirectory, requestId + ".cancel");
        var parameters = new Dictionary<string, object?>
        {
            ["stack_path"] = input, ["output_dir"] = output,
            ["cancel_file"] = cancelFile, ["resume"] = job.Resume,
            ["config"] = configuration?.Clone() ?? JsonSerializer.SerializeToElement(new { })
        };
        if (job.Method == PsInsarMethod.RunTiled)
            parameters["tile_config"] = job.TileConfiguration?.Clone() ?? JsonSerializer.SerializeToElement(new { });
        if (job.StableControlsNpy is not null)
        {
            string controls = Path.GetFullPath(job.StableControlsNpy);
            if (!File.Exists(controls))
            {
                throw new FileNotFoundException("Stable-control mask does not exist.", controls);
            }
            parameters["stable_controls_npy"] = controls;
        }
        if (job.InputCacheDirectory is not null)
            parameters["input_cache_dir"] = Path.GetFullPath(job.InputCacheDirectory);
        if (job.MaxMemoryMb.HasValue)
            parameters["max_memory_mb"] = job.MaxMemoryMb.Value;
        string request = JsonSerializer.Serialize(new { id = requestId, method, @params = parameters });
        if (request.Length > options.MaxRequestCharacters)
        {
            throw new ArgumentException("Worker request exceeds the configured size limit.");
        }

        using var lifetime = new CancellationTokenSource();
        using var cancelWatch = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, lifetime.Token);
        using var process = new Process { StartInfo = CreateStartInfo(), EnableRaisingEvents = true };
        var stderr = new BoundedTail(options.MaxStderrCharacters);
        var terminalSeen = new TaskCompletionSource<TerminalEvent>(TaskCreationOptions.RunContinuationsAsynchronously);
        Task? sendTask = null;
        Task? stderrTask = null;
        Task? exitTask = null;
        Task<TerminalEvent>? stdoutTask = null;
        TerminalEvent? terminal = null;
        Exception? failure = null;
        Exception? shutdownFailure = null;
        bool started = false;
        bool signalDirectoryCreated = false;
        bool cancellationRequested = false;
        bool timedOut = false;
        bool forced = false;
        bool shutdownAttempted = false;
        int? exitCode = null;
        try
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (Directory.Exists(signalDirectory))
                throw new IOException("The unique cancellation directory already exists.");
            Directory.CreateDirectory(signalDirectory);
            signalDirectoryCreated = true;
            if (!process.Start())
                throw new InvalidOperationException("Worker process could not be started.");
            started = true;
            // Drain both streams concurrently. In particular, stderr can never
            // fill its pipe while the host waits for progress on stdout.
            stderrTask = DrainStderrAsync(process.StandardError, stderr, lifetime.Token);
            stdoutTask = ReadEventsAsync(process.StandardOutput, requestId, terminalSeen, progress, lifetime.Token);
            exitTask = process.WaitForExitAsync(lifetime.Token);
            sendTask = SendRequestAsync(process.StandardInput, request, lifetime.Token);
            Task never = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously).Task;
            Task sendWatch = sendTask;
            Task stderrWatch = stderrTask;
            Task cancelSignal = Task.Delay(Timeout.InfiniteTimeSpan, cancelWatch.Token);
            Task deadline = options.JobTimeout == Timeout.InfiniteTimeSpan
                ? never : Task.Delay(options.JobTimeout, lifetime.Token);

            while (!terminalSeen.Task.IsCompleted && !stdoutTask.IsCompleted && !exitTask.IsCompleted)
            {
                Task finished = await Task.WhenAny(terminalSeen.Task, stdoutTask, exitTask,
                    sendWatch, stderrWatch, cancelSignal, deadline).ConfigureAwait(false);
                if (finished == sendWatch)
                {
                    await sendWatch.ConfigureAwait(false);
                    sendWatch = never;
                }
                else if (finished == stderrWatch)
                {
                    await stderrWatch.ConfigureAwait(false);
                    stderrWatch = never;
                }
                else if (finished == cancelSignal || finished == deadline)
                {
                    cancellationRequested = finished == cancelSignal;
                    timedOut = finished == deadline;
                    await SignalCancellationAsync(cancelFile).ConfigureAwait(false);
                    shutdownAttempted = true;
                    forced = await WaitThenTerminateOwnedProcessAsync(process,
                        options.CancellationGracePeriod).ConfigureAwait(false);
                    break;
                }
            }
            // A protocol or callback failure needs cooperative cancellation,
            // rather than treating the failed read as a valid terminal event.
            if (stdoutTask.IsFaulted || stdoutTask.IsCanceled)
                await stdoutTask.ConfigureAwait(false);
            if (!HasExited(process))
            {
                // After a terminal event or stdout EOF the worker should leave
                // promptly because stdin was closed after the single request.
                shutdownAttempted = true;
                forced |= await WaitThenTerminateOwnedProcessAsync(process,
                    options.TerminalExitTimeout).ConfigureAwait(false);
            }
            terminal = await stdoutTask.WaitAsync(options.PipeDrainTimeout).ConfigureAwait(false);
            await sendTask.WaitAsync(options.PipeDrainTimeout).ConfigureAwait(false);
            await stderrTask.WaitAsync(options.PipeDrainTimeout).ConfigureAwait(false);
            await exitTask.WaitAsync(options.PipeDrainTimeout).ConfigureAwait(false);
        }
        catch (Exception ex)
        {
            failure = ex;
        }
        finally
        {
            if (started && !HasExited(process) && !shutdownAttempted)
            {
                // A full or unavailable temporary disk must not prevent the
                // parent from eventually stopping its own child process.
                try
                {
                    await SignalCancellationAsync(cancelFile).ConfigureAwait(false);
                }
                catch (Exception ex) { failure ??= ex; }
                try
                {
                    forced |= await WaitThenTerminateOwnedProcessAsync(process,
                        options.CancellationGracePeriod).ConfigureAwait(false);
                }
                catch (Exception ex) { shutdownFailure = ex; }
            }
            if (started && !HasExited(process))
                shutdownFailure ??= new TimeoutException("The owned worker did not exit; its cancellation signal was retained.");
            if (started && HasExited(process))
                exitCode = process.ExitCode;
            lifetime.Cancel();
            if (started)
            {
                TryDispose(process.StandardInput);
                TryDispose(process.StandardOutput);
                TryDispose(process.StandardError);
            }
            await Task.WhenAll(ObserveAsync(sendTask), ObserveAsync(stderrTask),
                ObserveAsync(stdoutTask), ObserveAsync(exitTask)).ConfigureAwait(false);
            if (signalDirectoryCreated && (!started || HasExited(process)))
            {
                try { File.Delete(cancelFile); Directory.Delete(signalDirectory); }
                catch (IOException) { /* Cleanup does not change a computed result. */ }
                catch (UnauthorizedAccessException) { }
            }
        }

        string stderrTail = stderr.Snapshot();
        if (shutdownFailure is not null)
            throw new PsInsarWorkerException("Unable to stop the owned worker process. " + shutdownFailure.Message,
                stderrTail, exitCode, inner: shutdownFailure);
        if (timedOut)
        {
            var error = new TimeoutException("PS-InSAR job exceeded its configured timeout.", failure);
            error.Data["StderrTail"] = stderrTail;
            error.Data["ForcedTermination"] = forced;
            throw error;
        }
        if (failure is null && terminal is { Kind: "completed" } completed && exitCode == 0 && !forced)
            return new PsInsarRunResult(requestId, completed.Artifacts!, completed.ScientificStatus!,
                completed.QualityStatus!, stderrTail);
        if (terminal?.Kind == "cancelled" || (cancellationRequested && terminal is null))
            throw new PsInsarWorkerCancelledException(terminal?.ErrorMessage ?? "PS-InSAR job was cancelled.",
                stderrTail, forced, cancellationToken);
        if (failure is OperationCanceledException && cancellationToken.IsCancellationRequested && !started)
            throw new PsInsarWorkerCancelledException("PS-InSAR job was cancelled before starting.", stderrTail, false, cancellationToken);
        if (failure is not null)
            throw new PsInsarWorkerException("Worker transport or protocol failed: " + failure.Message,
                stderrTail, exitCode, inner: failure);
        if (terminal is { Kind: "error" } reportedError)
            throw new PsInsarWorkerException(string.IsNullOrEmpty(reportedError.ErrorMessage)
                    ? "Worker reported an error." : reportedError.ErrorMessage,
                stderrTail, exitCode, reportedError.ErrorType);
        throw new PsInsarWorkerException($"Worker did not finish cleanly (exit code {exitCode}, forced termination {forced}).",
            stderrTail, exitCode);
    }

    private ProcessStartInfo CreateStartInfo()
    {
        var start = new ProcessStartInfo
        {
            FileName = executable, WorkingDirectory = workingDirectory,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = StrictUtf8, StandardOutputEncoding = StrictUtf8,
            StandardErrorEncoding = new UTF8Encoding(false, false)
        };
        start.ArgumentList.Add("worker");
        start.Environment.Remove("PYTHONHOME");
        start.Environment.Remove("PYTHONPATH");
        start.Environment["PYTHONUTF8"] = "1";
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        start.Environment["PYTHONUNBUFFERED"] = "1";
        // These settings belong only to this job's child process. Oversubscribed
        // BLAS pools can be slower than one thread for many small sparse solves.
        string nativeThreads = options.NativeThreadCount.ToString(CultureInfo.InvariantCulture);
        start.Environment["PSINSAR_NUM_THREADS"] = nativeThreads;
        start.Environment["OPENBLAS_NUM_THREADS"] = nativeThreads;
        start.Environment["OMP_NUM_THREADS"] = nativeThreads;
        start.Environment["MKL_NUM_THREADS"] = nativeThreads;
        return start;
    }

    private static async Task SendRequestAsync(StreamWriter stdin, string request, CancellationToken token)
    {
        try
        {
            await stdin.WriteLineAsync(request.AsMemory(), token).ConfigureAwait(false);
            await stdin.FlushAsync(token).ConfigureAwait(false);
        }
        finally { stdin.Close(); }
    }

    private async Task<bool> WaitThenTerminateOwnedProcessAsync(Process process, TimeSpan grace)
    {
        if (HasExited(process)) return false;
        using (var wait = new CancellationTokenSource(grace))
        {
            try { await process.WaitForExitAsync(wait.Token).ConfigureAwait(false); return false; }
            catch (OperationCanceledException) when (wait.IsCancellationRequested) { }
        }
        if (HasExited(process)) return false;
        // This Process instance refers only to the worker started by this job.
        // Never kill by executable name, system-wide PID search, or shell.
        try { process.Kill(entireProcessTree: false); }
        catch (InvalidOperationException) when (HasExited(process)) { return false; }
        using var killed = new CancellationTokenSource(options.KillWaitTimeout);
        try { await process.WaitForExitAsync(killed.Token).ConfigureAwait(false); }
        catch (OperationCanceledException) when (killed.IsCancellationRequested)
        { throw new TimeoutException("The owned worker did not exit after termination."); }
        return true;
    }

    private static async Task SignalCancellationAsync(string path)
    {
        try
        {
            await using var signal = new FileStream(path, FileMode.CreateNew, FileAccess.Write,
                FileShare.Read | FileShare.Delete, 4096, FileOptions.Asynchronous);
            await signal.FlushAsync().ConfigureAwait(false);
        }
        catch (IOException) when (File.Exists(path)) { /* Already signalled. */ }
    }

    private async Task<TerminalEvent> ReadEventsAsync(StreamReader reader, string requestId,
        TaskCompletionSource<TerminalEvent> terminalSeen, IProgress<PsInsarProgress>? progress, CancellationToken token)
    {
        TerminalEvent? terminal = null;
        await foreach (string line in ReadLinesAsync(reader, options.MaxLineCharacters, token).ConfigureAwait(false))
        {
            if (terminal is not null)
                throw new InvalidDataException("Worker emitted data after its terminal event.");
            using JsonDocument document = JsonDocument.Parse(line, new JsonDocumentOptions
            { AllowTrailingCommas = false, CommentHandling = JsonCommentHandling.Disallow, MaxDepth = 64 });
            JsonElement root = document.RootElement;
            ValidateJson(root);
            if (root.ValueKind != JsonValueKind.Object || RequiredString(root, "id") != requestId)
                throw new InvalidDataException("Worker response has the wrong request ID or shape.");
            string kind = RequiredString(root, "event");
            if (kind == "progress")
            {
                EnsureFields(root, "id", "event", "stage", "fraction");
                string stage = RequiredString(root, "stage");
                if (!root.TryGetProperty("fraction", out JsonElement fractionElement)
                    || fractionElement.ValueKind != JsonValueKind.Number
                    || !fractionElement.TryGetDouble(out double fraction) || !double.IsFinite(fraction)
                    || fraction < 0 || fraction > 1)
                    throw new InvalidDataException("Worker progress fraction must be finite and in [0,1].");
                progress?.Report(new PsInsarProgress(requestId, stage, fraction));
                continue;
            }
            if (kind == "completed")
            {
                EnsureFields(root, "id", "event", "artifacts", "scientific_status", "quality_status");
                if (!root.TryGetProperty("artifacts", out JsonElement artifactsElement)
                    || artifactsElement.ValueKind != JsonValueKind.Object)
                    throw new InvalidDataException("Completed event lacks an artifact object.");
                var artifacts = new Dictionary<string, string>(StringComparer.Ordinal);
                foreach (JsonProperty property in artifactsElement.EnumerateObject())
                {
                    if (string.IsNullOrWhiteSpace(property.Name) || property.Value.ValueKind != JsonValueKind.String)
                        throw new InvalidDataException("Artifact names and paths must be nonempty strings.");
                    string path = property.Value.GetString()!;
                    if (!Path.IsPathFullyQualified(path) || !File.Exists(path))
                        throw new InvalidDataException("Completed artifact does not refer to an existing absolute file path.");
                    artifacts.Add(property.Name, Path.GetFullPath(path));
                }
                if (artifacts.Count == 0)
                    throw new InvalidDataException("Completed event has no artifacts.");
                terminal = new TerminalEvent(kind, new ReadOnlyDictionary<string, string>(artifacts),
                    RequiredString(root, "scientific_status"), RequiredString(root, "quality_status"), null, null);
            }
            else if (kind is "error" or "cancelled")
            {
                EnsureFields(root, "id", "event", "error");
                if (!root.TryGetProperty("error", out JsonElement error) || error.ValueKind != JsonValueKind.Object)
                    throw new InvalidDataException("Worker error event lacks its error object.");
                EnsureFields(error, "type", "message");
                terminal = new TerminalEvent(kind, null, null, null, RequiredString(error, "type"), RequiredString(error, "message", allowEmpty: true));
            }
            else throw new InvalidDataException("Unknown worker event: " + kind);
            terminalSeen.TrySetResult(terminal);
        }
        return terminal ?? throw new InvalidDataException("Worker exited without a terminal event.");
    }

    private static async IAsyncEnumerable<string> ReadLinesAsync(StreamReader reader, int maxCharacters,
        [EnumeratorCancellation] CancellationToken token)
    {
        char[] buffer = new char[4096];
        var line = new StringBuilder();
        while (true)
        {
            int count = await reader.ReadAsync(buffer.AsMemory(), token).ConfigureAwait(false);
            if (count == 0) break;
            for (int i = 0; i < count; i++)
            {
                if (buffer[i] == '\n')
                {
                    if (line.Length > 0 && line[line.Length - 1] == '\r') line.Length--;
                    if (line.Length == 0) throw new InvalidDataException("Blank stdout lines are not worker events.");
                    string value = line.ToString();
                    line.Clear();
                    yield return value;
                }
                else
                {
                    if (line.Length >= maxCharacters) throw new InvalidDataException("Worker event exceeded the line limit.");
                    line.Append(buffer[i]);
                }
            }
        }
        if (line.Length != 0) throw new InvalidDataException("Worker stdout ended with an incomplete NDJSON line.");
    }

    private static async Task DrainStderrAsync(StreamReader reader, BoundedTail tail, CancellationToken token)
    {
        char[] buffer = new char[4096];
        int count;
        while ((count = await reader.ReadAsync(buffer.AsMemory(), token).ConfigureAwait(false)) > 0)
            tail.Append(buffer, count);
    }

    private static void ValidateConfiguration(JsonElement? value, string parameterName)
    {
        if (!value.HasValue) return;
        if (value.Value.ValueKind != JsonValueKind.Object)
            throw new ArgumentException("Configuration must be a JSON object.", parameterName);
        ValidateJson(value.Value);
    }

    private static void ValidateJson(JsonElement element, int depth = 0)
    {
        if (depth > 64) throw new InvalidDataException("JSON nesting exceeds the protocol limit.");
        if (element.ValueKind == JsonValueKind.Object)
        {
            var names = new HashSet<string>(StringComparer.Ordinal);
            foreach (JsonProperty property in element.EnumerateObject())
            {
                if (!names.Add(property.Name)) throw new InvalidDataException("Duplicate JSON property: " + property.Name);
                ValidateJson(property.Value, depth + 1);
            }
        }
        else if (element.ValueKind == JsonValueKind.Array)
            foreach (JsonElement child in element.EnumerateArray()) ValidateJson(child, depth + 1);
        else if (element.ValueKind == JsonValueKind.Number
                 && (!element.TryGetDouble(out double value) || !double.IsFinite(value)))
            throw new InvalidDataException("Non-finite JSON number.");
    }

    private static void EnsureFields(JsonElement element, params string[] allowed)
    {
        var names = new HashSet<string>(allowed, StringComparer.Ordinal);
        foreach (JsonProperty property in element.EnumerateObject())
            if (!names.Contains(property.Name)) throw new InvalidDataException("Unexpected worker field: " + property.Name);
    }

    private static string RequiredString(JsonElement element, string name, bool allowEmpty = false)
    {
        if (element.ValueKind != JsonValueKind.Object || !element.TryGetProperty(name, out JsonElement value)
            || value.ValueKind != JsonValueKind.String || (!allowEmpty && string.IsNullOrWhiteSpace(value.GetString())))
            throw new InvalidDataException("Missing nonempty string field: " + name);
        return value.GetString()!;
    }

    private async Task ObserveAsync(Task? task)
    {
        if (task is null) return;
        try { await task.WaitAsync(options.PipeDrainTimeout).ConfigureAwait(false); }
        catch (Exception) { /* The main path already retains the job failure. */ }
    }

    private static bool HasExited(Process process)
    {
        try { return process.HasExited; }
        catch (InvalidOperationException) { return false; }
    }

    private static void TryDispose(IDisposable item)
    {
        try { item.Dispose(); }
        catch (IOException) { }
        catch (InvalidOperationException) { }
    }

    private sealed record TerminalEvent(string Kind, IReadOnlyDictionary<string, string>? Artifacts,
        string? ScientificStatus, string? QualityStatus, string? ErrorType, string? ErrorMessage);

    private sealed class BoundedTail(int maximum)
    {
        private readonly StringBuilder builder = new();
        private readonly object gate = new();
        public void Append(char[] data, int count)
        {
            lock (gate)
            {
                if (count >= maximum) { builder.Clear(); builder.Append(data, count - maximum, maximum); return; }
                int excess = builder.Length + count - maximum;
                if (excess > 0) builder.Remove(0, excess);
                builder.Append(data, 0, count);
            }
        }
        public string Snapshot() { lock (gate) return builder.ToString(); }
    }
}
