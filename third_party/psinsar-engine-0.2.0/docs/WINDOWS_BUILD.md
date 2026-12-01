# One installer, bundled internal PS engine

The end user installs the parent InSAR application once. Its installer copies
the Python worker, interpreter, NumPy/SciPy/HDF5 libraries and optional C++ DLL
into the application's private engine directory. The UI launches that worker
directly or the application's bundled Python imports the package in-process.

No engine component downloads or package installation occur during processing.
Runtime data, scratch, cancel signals and outputs must be writable project
paths outside Program Files. Source/build files are for developers only.

## Build environment

- Windows x64, Python 3.12 x64.
- Visual Studio Build Tools with C++ and CMake for the optional accelerator.
- Build-time access to packages listed in `requirements-build.txt`.

The numerical pins match the verified source-test environment and PyPI has
CPython 3.12 Windows x64 wheels for NumPy 2.3.5, SciPy 1.17.0 and h5py 3.16.0.
Package availability is not a Windows runtime test. The exact bundle includes
its own installed dependency inventory and license texts.

Run `./packaging/build_windows.ps1`. Use `-SkipNative` only to build the NumPy
backend without a C++ compiler. The C++ module is an accelerator, not a required
separate program. It is compiled on the developer/CI machine, never installed
as a tool for the end user.

The script explicitly saves, sets to UTF-8 and restores PowerShell's native-pipe
and console encodings. This is required for Cyrillic NDJSON paths in Windows
PowerShell 5.1, whose native-pipeline input otherwise defaults to ASCII. The
supplied CI uses PowerShell 7 (`pwsh`). The encoding correction was reviewed
against Microsoft's [PowerShell preference-variable documentation](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_preference_variables#outputencoding);
actual execution under each Windows shell still belongs to Windows acceptance.

The script builds and tests a PyInstaller **onedir** worker. Keeping the runtime
in a private directory avoids repeatedly unpacking a large numerical runtime
on every launch. One installer can contain many internal files. Copying only
`psinsar-worker.exe` without its adjacent runtime will not work.

The supplied `.github/workflows/windows.yml` performs this build when installed
in the package's repository. It is source code for a workflow, not evidence
that a workflow was executed in this conversation.

## What the build verifies

1. Python unit/integration tests on Windows.
2. C++ ABI and numerical agreement where the compiler is available.
3. Frozen worker execution and analytic known-truth demonstration.
4. Unicode/space-containing project paths.
5. Runtime processing with developer executables hidden from PATH.
6. Frozen CLAP/space-time processing, tiled processing with disk cache, completed
   resume and a correlated NDJSON worker request.
7. .NET client compilation in the supplied Windows workflow.

A CI runner with Python hidden from PATH is still not a clean Windows VM.
The final parent installer must also be tested on a fresh machine without
developer tools, including install, process a real stack, export, restart,
cancel/recover and uninstall/update according to the parent application's rules.

## Parent application API

Direct Python: `read_stack(...)`, `run(stack, config, output_dir=..., ...)`.
For tiling: `read_stack(..., mmap_directory=...)` and `run_tiled(...)`.
Persistent process: start `psinsar-worker.exe worker`; one JSON request per
line, sequential jobs. stdout is reserved for strict JSON events. Progress,
completed/error/cancelled events echo the request ID.

For cooperative cancellation, give the worker a unique `cancel_file` path and
create that file when the user presses Cancel. Use a fresh absent path for
the next job. Stop waiting after the cancelled event; OS termination is an
application-level timeout fallback and cannot be assumed to finish the active
atomic write. Resume validates hashes and ignores no corrupted files.

The executable sets its own BLAS/OpenMP thread counts before importing NumPy.
The default `PSINSAR_NUM_THREADS=1` avoids costly oversubscription in repeated
sparse-solver reductions. The parent can set another positive count up to 256
in the private child environment. The in-process library leaves the host's
thread policy unchanged. See `WORKER_PROTOCOL.md` for the full process contract.

An Inno Setup include fragment is provided at `packaging/insar_engine.iss`.
The parent installer supplies its own product metadata, upgrade/uninstall
policy, shutdown of active jobs and signing. This fragment copies the entire
worker/runtime/license directory into `{app}/engines/psinsar`.

## Limits of this delivery

Source numerical and packaging results are recorded in the verification
report. A Windows `.exe` is not fabricated on the Linux development host.
PyInstaller is not a cross-compiler: the actual Windows bundle must be built
and executed on Windows.

Primary packaging reference:
https://pyinstaller.org/en/stable/operating-mode.html

Application integration, code signing, installer upgrades and real-stack
scientific acceptance belong to the parent product release. They are not
replaced by the presence of this build script.
