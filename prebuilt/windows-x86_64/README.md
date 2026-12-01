# Windows x64 native library

Release 0.3.0 contains the Hermite orbit, Doppler sinc, ICU, RAW Huffman and
backprojection kernels in one DLL. Its eight exported C ABI symbols are:
`s1_native_version`, `s1_orbit_interpolate`, `s1_resample_complex`,
`s1_icu_version`, `s1_icu_unwrap`, `s1_huffman_decode`, `s1_backproject`,
`s1_backproject_calibrated`.
The release binary is 399,360 bytes. Its SHA-256 is
`69f6a7f6e75ca715af6b0703ea0500a4a099e85ff8bf0b1acd1ed44867ebeb00`.

`isce2_s1_native.dll` is a real PE32+ AMD64 DLL cross-compiled from this package's
native sources using Zig 0.15.2 on Linux. The intended application target is
Windows 10/11 x64. The C ABI is independent of the CPython and NumPy binary ABIs.

## Integration

Copy `isce2_s1_native.dll` into the installed package's `isce2_s1/lib/` directory.
The package resolves that absolute package-relative path. Keep the upstream
notices and `toolchain-notices/` with the application's third-party notices.
The `.lib` is an optional native linker import library; the `.pdb` is an
optional debugging artifact. Python's ctypes loader needs only the `.dll`.

On the Windows validation machine, run:

```powershell
python -c "from isce2_s1._native import backend_info; print(backend_info())"
```

Then execute the numerical and integration tests with the native backend.
The ordinary MSVC release build remains available through
`python tools/build_native.py` and the Windows CI workflow.

## Recorded verification boundary

`build-report.json` records the compiler, commands, source SHA-256 values,
binary SHA-256, architecture, imported DLLs and exported functions.

The binary has been inspected, but has **not been loaded or executed on
Windows** in this development environment. Cross-compilation does not establish
Windows runtime correctness or real-scene scientific parity.

Its inspected import table contains `KERNEL32.dll` and Windows UCRT
`api-ms-win-crt-*` system libraries. It has no imported Python, NumPy, Fortran,
libstdc++ or separately distributed compiler-runtime DLL.

## Rebuild on a supported host

```text
python -m pip install ziglang==0.15.2
python tools/build_windows_cross.py
```

The helper does not download a toolchain itself. It records a fresh report,
checks the PE architecture and required C exports, and rejects unexpected
non-system dynamic dependencies. It does not perform Windows execution tests.
