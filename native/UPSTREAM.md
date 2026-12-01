# Native source provenance

`orbitHermite.c` is copied byte for byte from ISCE2 2.6.5, commit
`b7702cfbd571681a133ebc5c3b23a10c78d52706`, path
`components/isceobj/Util/Library/orbit/src/orbitHermite.c`.

Source: https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/components/isceobj/Util/Library/orbit/src/orbitHermite.c

The upstream repository LICENSE identifies Copyright 2008 California Institute
of Technology and Apache-2.0. The full upstream LICENSE and distribution notices
are included with this package. The original file has no separate license header.

The new C++ wrapper preserves four-state-vector selection from `orbit.c`, shifts
the time origin for numerical conditioning, rejects extrapolation, removes
process termination/global state, and exposes a C ABI. Its interpolation calls
the original routine directly. Returned velocity is the Hermite polynomial's
derivative, as in upstream, not a separate velocity-only polynomial fit.

The resampler is newly implemented normalized Lanczos-windowed sinc. It is not
the ISCE2 finite lookup-table sinc implementation and is not bitwise equivalent.
Optional azimuth Doppler removal/addition follows the operation in upstream
`components/stdproc/stdproc/resamp_slc/src/resamp_slc.f90`. Inputs and outputs
are complex64, accumulators float64. Unsupported source support is invalid,
never filled from neighbouring values. No FFTW, GDAL, Fortran, CUDA, shell,
Python headers, NumPy C ABI, or global process PATH is needed by this library.
