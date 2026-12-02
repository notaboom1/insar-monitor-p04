# Pinned original ISCE2 numerical reference sources

These files are unchanged bytes from ISCE2 commit
`b7702cfbd571681a133ebc5c3b23a10c78d52706`. `PROVENANCE.json` records their
original repository paths, SHA-256 values, byte counts and Git blob identifiers.
The reference harness pins the hash of that manifest, so modifying a source and
rewriting its manifest cannot silently redefine the expected implementation.

`LICENSE` is the original ISCE2 Caltech notice; `LICENSE-2.0.txt` is its original
Apache license. Selected files have no contrary per-file license notice.
The legacy-restricted `orbit.h`, `geometry.h`, Fortran resampler, old Stanford
components and the rest of the ISCE2 framework are not included.

`tools/verify_upstream_subset.py` compiles the original orbit and interpolation
source files without changing their numerical code. The newly authored
`tools/reference_orbit_api.h` supplies only a private structure, declarations
and a Windows text-reader compatibility helper; it does not reimplement orbit
selection or Hermite arithmetic. The private structure is used consistently by
the reference source and its adapter. No original framework binary is loaded.
Original Python function bodies are extracted through AST without edits.

These files are developer comparison material. Production processing does not
import them, run their command-line applications or compile anything at runtime.
Run the offline comparison from the source handoff:

```text
python tools/verify_upstream_subset.py --build-dir build/upstream-reference --output reports/local-upstream-reference.json
```

The separately supplied metadata fixtures have no measured SLC samples.
The resulting comparisons are bounded numerical evidence, with scientific
acceptance and full ISCE2 equivalence explicitly false.
