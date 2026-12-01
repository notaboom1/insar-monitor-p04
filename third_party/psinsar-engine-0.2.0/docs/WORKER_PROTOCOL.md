# Embedded worker protocol v1

Start the private executable with the single argument `worker`, without a shell.
Use an absolute executable path and an explicit working directory. The parent
application owns stdin/stdout/stderr pipes and the lifetime of its child.
The engine neither downloads software nor invokes SAR command-line tools.

## Transport

Every request is a UTF-8 JSON object terminated by a newline. Every response is
one complete UTF-8 JSON object on one stdout line. stderr is diagnostic text:
drain it concurrently so a full stderr pipe cannot deadlock a running job.
The server executes requests sequentially and exits after stdin reaches EOF
and the active request has finished. It does not multiplex simultaneous jobs.

Request fields: `id`, `method`, optional `params`. IDs should be strings.
The server also accepts null or integers within the exactly representable JSON
range [-2^53+1, 2^53-1]. It rejects boolean/object IDs, duplicate JSON keys,
nonfinite JSON constants, unknown fields, and mistyped parameters. Invalid
requests produce terminal error events; the next valid line is still handled.

```json
{"id":"job-1","method":"run","params":{"stack_path":"C:/Project/stack.h5","output_dir":"C:/Project/ps-job-1","config":{"unwrap_backend":"space_time","selection":{"filter_backend":"clap"}},"cancel_file":"C:/Project/signals/job-1.cancel","resume":false}}
```

Partial configuration objects are allowed: omitted dataclass fields use their
declared defaults. Unknown configuration fields fail validation. `resume` must
be a JSON boolean, never the text `"false"` or `"true"`.

## Methods

| Method | Parameters | Terminal completed payload |
|---|---|---|
| `capabilities` | Empty object | `result`: engine/version/protocol/features |
| `inspect` | `stack_path`; optional `input_cache_dir`, `max_memory_mb`, `cancel_file` | `result`: points, epochs, dates, reference, SHA-256 |
| `run` | `stack_path`, `output_dir`; optional `config`, `resume`, `cancel_file`, `stable_controls_npy`, `input_cache_dir`, `max_memory_mb` | `artifacts`, `scientific_status`, `quality_status` |
| `run_tiled` | Same as run, plus optional `tile_config` | Same as run, with mosaic quality/provenance |

`stable_controls_npy` is a non-pickled boolean vector in the original input
point order. It is required when the optional orbital-plane model is enabled.
It is never inferred from low fitted velocities.

The ordinary reader checks its uncompressed-array budget before loading HDF5
or NPZ data. `input_cache_dir` requests a disk-backed canonical input cache.
`run_tiled` creates a default sibling `<output_dir>_input_cache`; callers can
override that path. The cache must remain outside the owned output directory.
It includes array and source integrity checks. Existing edited or mismatched
caches are rejected, and a new cache path is required.

## Events

```json
{"id":"job-1","event":"progress","stage":"selection_iteration","fraction":0.5}
{"id":"job-1","event":"completed","artifacts":{"result_h5":"C:/Project/ps-job-1/result.h5","csv":"C:/Project/ps-job-1/points.csv","quality_json":"C:/Project/ps-job-1/quality.json"},"scientific_status":"NOT_INDEPENDENTLY_VALIDATED","quality_status":"REVIEW_REQUIRED"}
```

`fraction` describes the named stage, not a monotonically increasing global
job percentage. Tiled runs publish tile-prefixed stages. Do not infer successful
completion from a progress value of 1. Read the terminal `completed` event.
The completed event follows artifact writes and committed run state.

Errors and cancellation are explicit:

```json
{"id":"job-1","event":"error","error":{"type":"InputError","message":"..."}}
{"id":"job-1","event":"cancelled","error":{"type":"ProcessingCancelled","message":"processing cancelled"}}
```

The event tells whether the operation finished, failed or was cancelled.
Scientific acceptance is a separate result property. `INTERNAL_CONSISTENCY_ONLY`
and `REVIEW_REQUIRED` must remain visible in the product's QC workflow.

## Cancellation and ownership

Create a fresh unique cancellation path for every invocation and pass it as
`cancel_file`. The path is initially absent. Creating the file requests
cooperative cancellation during I/O, point selection, graph processing or
export boundaries. Wait for the terminal event. Cancel is not a stdin request,
because the synchronous worker is occupied by the active computation.

If the process does not respond within the host's configured grace period,
terminate only the child owned by that client. Never kill processes by executable
name. A crash may leave a RUNNING journal or incomplete temporary files; resume
uses file hashes and OS locks and rejects corrupted completed artifacts. Use
the same input/configuration/build for resume. Input cache files and all
intermediate/final output must be in a writable project location.

`examples/dotnet/PsInsarWorkerClient.cs` implements owned-process management,
bounded NDJSON and stderr, cancellation, timeouts, exact ID correlation and
resource cleanup. `examples/insar_monitor_adapter.py` provides the in-process
Python integration boundary.

## Numerical threads

The frozen executable defaults to `PSINSAR_NUM_THREADS=1` and sets its private
BLAS/OpenMP environment before importing numerical libraries. Set this variable
in the child environment to an integer from 1 to 256 to choose another limit.
The parent process's environment and thread pool are not changed. The .NET
client exposes `NativeThreadCount` for this purpose.

For an in-process Python host, choose BLAS/OpenMP limits before importing NumPy,
or manage them in the application's own process policy. The library does not
change a host application's global numerical thread pool. Oversubscription is
particularly expensive for repeated medium-sized sparse-solver reductions.

## CLI equivalence

```text
psinsar-worker.exe capabilities
psinsar-worker.exe check-runtime
psinsar-worker.exe inspect stack.h5
psinsar-worker.exe run stack.h5 --config config.json --output result
psinsar-worker.exe run-tiled stack.h5 --config config.json --tile-config tiles.json --output mosaic
psinsar-worker.exe run-tiled stack.h5 --config config.json --tile-config tiles.json --output mosaic --resume
```

The CLI uses `run-tiled` with a hyphen; NDJSON uses `run_tiled` with an underscore.
The application should generate paths/configuration and present its own UI.
These developer commands are not an end-user installation requirement.

`check-runtime` solves a fixed graph with one deliberately incorrect integer
constraint through the actual compiled HiGHS backend and checks its known
solution and uniqueness certificate. It catches missing optimizer binaries in
an installation. Its `PASSED_RUNTIME_CHECK` is a deployment check, not evidence
of real-scene accuracy or StaMPS equivalence.
