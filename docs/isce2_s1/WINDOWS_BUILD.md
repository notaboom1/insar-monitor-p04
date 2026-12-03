# Windows build and embedding

This package is a source-level, embedded processing module. The repository
contains a native C ABI, a Windows build recipe, an offline payload builder, and
a PyInstaller integration example. **A build recipe is not evidence that a
Windows executable has been built or tested.** Run the Windows job and retain
its actual output before releasing the host application.

The handoff also contains a **cross-compiled** AMD64 Windows DLL at
`prebuilt/windows-x86_64/isce2_s1_native.dll`, with source hashes, dependency
inspection and compiler details beside it. Its PE format, exports and imports
were inspected from Linux. It has not been loaded or executed on Windows.
That artifact is useful for integration, but does not replace the native Windows
test and frozen-host gate below. `tools/build_windows_cross.py` rebuilds this
optional artifact; the MSVC release recipe remains separate.

## What the user installs

The end user installs your InSAR application. Its private runtime contains
`isce2_s1`, the native DLL, NumPy, SciPy, TIFF/HDF5 support, bpack, and bitstruct. Runtime
processing imports this module in the host process. It does not launch ISCE,
WSL, conda, Bash, a compiler, or a separately installed Python.

The developer/CI machine needs Windows x64, CPython 3.12 or 3.13 and MSVC C++ Build
Tools. CMake and Python packaging tools are installed into a build environment.
Those are build-time requirements. The included native code needs no Fortran
compiler, GDAL, or FFTW. NumPy/SciPy wheels carry their own numerical binaries;
PyInstaller gathers their runtime DLLs when freezing the host.

## Build a module release

From a Windows PowerShell terminal in this source tree:

```powershell
./tools/build_windows.ps1 -Python python -Output 'build\release-cp313' -FreezeSmokeHost
```

Select the desired interpreter through `-Python` or the terminal's active
interpreter. A new output directory is required. The script:

1. Copies a clean source tree, excluding any locally built `.so`, `.dylib` or
   `.dll` artifacts.
2. Creates a private build environment and installs the version-pinned runtime
   dependencies plus build tooling.
3. Builds the MSVC x64 DLL with the static MSVC runtime and places it under
   `isce2_s1/lib/isce2_s1_native.dll`.
4. Requires successful native loading before the tests. The ordinary tests also
   compare native and Python kernels; a missing native library cannot turn this
   Windows gate into a Python-only success.
5. Builds a `py3-none-win_amd64` wheel, then checks its tag and the DLL's PE AMD64
   machine type. The C ABI does not depend on the NumPy or CPython extension ABI.
6. Installs the wheel and runtime dependencies from the local wheelhouse into a
   clean environment under a path containing spaces and Cyrillic characters.
   It runs `self-test --require-native` outside the source tree.
7. Stages a private host payload with file hashes. With `-FreezeSmokeHost`, it
   also freezes and executes a small numerical/IO smoke host.

`windows-tests.xml`, `build-environment.txt`, the wheelhouse and the payload
manifest are build evidence. The GitHub Actions workflow runs this for both
target Python versions. It performs no authenticated downloads and contains no
Sentinel credentials. The smoke host is a build fixture, not an additional
application that your users must install.

## Offline preparation

`requirements-windows.lock` pins the seven runtime package versions. This is a
version lock, not a hash-locked guarantee. The builder records the selected
wheel hashes and installed build environment for the actual Python ABI. A
release process should retain those artifacts and its compiler version.

To build with an existing wheelhouse, supply `-OfflineWheelhouse`. That directory
must contain the pinned runtime packages, build tools and their dependencies
for the selected interpreter. The script then uses `--no-index`.

To stage an already built module and compatible dependency wheels:

```powershell
python tools/bundle_host.py stage `
  --wheelhouse 'build/release-cp313/wheelhouse' `
  --wheel 'build/release-cp313/wheelhouse/isce2_s1-0.4.0-py3-none-win_amd64.whl' `
  --destination 'build/host-payload-cp313' `
  --python-version 3.13
```

This build-time command uses pip only against the specified local wheelhouse,
with `--no-index`, `--no-deps`, exact runtime pins and binary-only installation.
It creates a new payload directory and never merges over an existing host.
The payload does **not** include a Python interpreter. Your application either
loads it through its existing private CPython or freezes it together with the
rest of the application. `payload-manifest.json` states this explicitly.

## Add it to the existing application

For a Python host, install the built wheel into the host's controlled build
environment and import the package through the API described in the main README.
Heavy work belongs in the application's processing worker or background thread,
with progress/cancellation callbacks. Keep the existing GUI and project model.

For a PyInstaller host, merge the collection logic from `packaging/host.spec`
into its existing spec. A standalone spec invocation can point directly at the
host's real entrypoint:

```powershell
$env:ISCE2_HOST_ENTRY = 'C:\source\insar-monitor\main.py'
$env:ISCE2_HOST_NAME = 'InSAR-Monitor'
python -m PyInstaller packaging/host.spec
```

The spec creates one folder containing the host executable, private Python and
all dependencies. Your normal installer packages this folder as one installed
application. Code signing, installer branding, upgrading and uninstall behavior
belong to the host release. An installer for the complete existing application
is not fabricated by this module build.

The native loader searches beside the package, including a frozen package. It
does not resolve the processor DLL from the current directory or system PATH.
An installed but unloadable DLL raises an error, rather than silently replacing
native computation with another implementation.

## Scope-bound qualification in 0.2.0

The current admission API is documented in `QUALIFICATION.md`. The Windows
builder records actual execution receipts both from the source build and the
clean installed wheel. It saves numeric native probes, their hashes, the actual
DLL, the environment fingerprint and JUnit evidence. These are inputs to
qualification, not real-scene scientific evidence by themselves.

`self-test` and the frozen smoke host exercise ICU branch cuts, RAW Huffman,
bpack/bitstruct, range compression, backprojection, Hermite, sinc, terrain and
TIFF/HDF5 IO. The release wheel must export all eight native ABI entry points.

## Legacy comparison utility

The utility below is retained as an independent diagnostics tool. Its report
does not change scientific admission. Use the predeclared policy and actual
per-output numerical evidence in `QUALIFICATION.md` to qualify an exact run.

## Compare with actual ISCE2 output

`tools/compare_reference.py` consumes existing `.npy` arrays and a manifest. It
does not generate an oracle. Export a reference from the pinned ISCE2 commit,
keep its command/configuration and input hashes, and put reference and candidate
arrays on the exact same grid and processing stage.

For `data_kind=real_scene`, both sides must also declare matching mission,
platform, workflow, input/output product types, acquisition IDs/count, swaths,
bursts, and ordered processing stages. Each side needs a distinct `run_id`, a
SHA-256 for every required stage, and hashes for its compared complex and mask
files. The final-stage hash must equal that side's complex-file hash. The matrix
runner supports only `slc_pair`, `three_swath_scene`, `multidate_stack`, and
`raw_focusing`; it compares each outer coverage row to this typed inner scope.

The manifest has the following shape. Replace every example value and digest
with the actual values; the literal strings shown below are not accepted hashes.

```json
{
  "schema_version": "1.0",
  "data_kind": "real_scene",
  "geometry_coordinates": "ECEF_METRES",
  "reference": {
    "engine": "ISCE2",
    "commit": "b7702cfbd571681a133ebc5c3b23a10c78d52706",
    "reference_tag": "ISCE2_PINNED_REAL_OUTPUT",
    "mission": "S1A",
    "platform": "S1A",
    "workflow": "slc_pair",
    "capability": "interferogram",
    "input_product_type": "SLC",
    "output_product_type": "IFG",
    "scene_ids": ["actual_reference_scene", "actual_secondary_scene"],
    "acquisition_ids": ["actual_reference_scene", "actual_secondary_scene"],
    "acquisition_count": 2,
    "swath_coverage": ["IW1"],
    "burst_ids": [0],
    "run_id": "pinned-reference-run-id",
    "stage_sequence": ["coregistration", "flattened_ifg"],
    "stage_hashes": {"coregistration": "actual_sha256", "flattened_ifg": "actual_sha256"},
    "output_hashes": {"complex_sha256": "actual_sha256", "mask_sha256": "actual_sha256"},
    "input_hashes": {"reference_safe": "actual_sha256", "secondary_safe": "actual_sha256", "dem": "actual_sha256"},
    "grid_id": "actual_common_grid_identifier",
    "phase_convention": "reference_times_conjugate_secondary",
    "processing_stage": "flattened_ifg",
    "height_datum": "ELLIPSOIDAL_H"
  },
  "candidate": {
    "engine": "isce2-s1",
    "version": "0.4.0",
    "mission": "S1A",
    "platform": "S1A",
    "workflow": "slc_pair",
    "capability": "interferogram",
    "input_product_type": "SLC",
    "output_product_type": "IFG",
    "scene_ids": ["actual_reference_scene", "actual_secondary_scene"],
    "acquisition_ids": ["actual_reference_scene", "actual_secondary_scene"],
    "acquisition_count": 2,
    "swath_coverage": ["IW1"],
    "burst_ids": [0],
    "run_id": "native-candidate-run-id",
    "stage_sequence": ["coregistration", "flattened_ifg"],
    "stage_hashes": {"coregistration": "actual_sha256", "flattened_ifg": "actual_sha256"},
    "output_hashes": {"complex_sha256": "actual_sha256", "mask_sha256": "actual_sha256"},
    "input_hashes": {"reference_safe": "actual_sha256", "secondary_safe": "actual_sha256", "dem": "actual_sha256"},
    "grid_id": "actual_common_grid_identifier",
    "phase_convention": "reference_times_conjugate_secondary",
    "processing_stage": "flattened_ifg",
    "height_datum": "ELLIPSOIDAL_H"
  },
  "files": {
    "reference_complex": {"path": "reference/ifg.npy", "sha256": "actual_sha256"},
    "candidate_complex": {"path": "candidate/ifg.npy", "sha256": "actual_sha256"},
    "reference_mask": {"path": "reference/valid.npy", "sha256": "actual_sha256"},
    "candidate_mask": {"path": "candidate/valid.npy", "sha256": "actual_sha256"},
    "reference_xyz": {"path": "reference/ecef.npy", "sha256": "actual_sha256"},
    "candidate_xyz": {"path": "candidate/ecef.npy", "sha256": "actual_sha256"}
  }
}
```

Every `actual_sha256` placeholder must be replaced with a lowercase 64-digit
SHA-256. Each `stage_hashes.flattened_ifg` must match its corresponding complex
array descriptor, and each `output_hashes` value must match the corresponding
complex or mask descriptor. `run_id` values must differ between the two sides.

Geometry arrays are optional as a pair for `slc_pair` and `raw_focusing`, and
required for `three_swath_scene` and `multidate_stack`. Masks must be Boolean.
Single-image workflows use 2-D complex arrays; a multidate stack uses one
complex plane per acquisition. Geometry is `(rows, columns, 3)` ECEF metres, or
`(epochs, rows, columns, 3)` for a stack; latitude and longitude are not
compared as metre coordinates.

```powershell
python tools/compare_reference.py --manifest validation/comparison.json --output validation/result.json
```

This reports common support, circular phase bias, raw and bias-removed phase
RMSE, phase quantiles, normalized complex correlation, and geometry discrepancy.
It verifies file hashes and declared metadata. It cannot independently prove
that a supplied reference was actually produced by ISCE2.

An optional `--thresholds limits.json` evaluates limits that the project has
explicitly chosen. Supported keys are `min_overlap_fraction`,
`max_abs_phase_bias_rad`, `max_phase_rmse_rad`, `min_complex_correlation`,
`max_relative_complex_error_median`, and `max_geometry_rmse_m`. The selected
workflow requires its complete metric set; no default scientific tolerances are invented. Failed
numerical thresholds return exit code 1; invalid input returns 2. Reports always
keep `scientific_acceptance: false`, since scene equivalence, reference validity,
DEM/orbit quality and independent physical validation remain separate decisions.

## Sources checked for packaging

- PyInstaller 6.22.3 package and platform support:
  https://pypi.org/project/pyinstaller/6.22.3/
- PyInstaller installation and hook version guidance:
  https://pyinstaller.org/en/stable/installation.html
- Pinned hooks package:
  https://pypi.org/project/pyinstaller-hooks-contrib/2026.10/
- h5py 3.16.0 wheels include HDF5:
  https://pypi.org/project/h5py/3.16.0/
- SciPy 1.17.0 CPython requirement and Windows wheels:
  https://pypi.org/project/scipy/1.17.0/

These sources establish available build support, not execution results for this
particular module. Preserve the output of the included Windows workflow as the
evidence for an actual Windows release.
