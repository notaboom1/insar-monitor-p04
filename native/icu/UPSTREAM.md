# ICU algorithm provenance and embedded port

The residue, tree/branch-cut and grass/component kernels are ported from
[ISCE3 ICU](https://github.com/isce-framework/isce3/tree/edc76bfdc03259b69c265997fe24d5f2250c516d/cxx/isce3/unwrap/icu),
commit `edc76bfdc03259b69c265997fe24d5f2250c516d`, dated 2026-11-20.
This is an established ICU implementation. It is separate from the package's
older independent quality-guided forest and is not a claim of complete ISCE3 or
ISCE2 compatibility.

## License

The pinned [ISCE3 LICENSE](https://github.com/isce-framework/isce3/blob/edc76bfdc03259b69c265997fe24d5f2250c516d/LICENSE)
identifies Copyright 2008-2019 California Institute of Technology and Apache-2.0,
with its government sponsorship and export notices. The ICU directory has no
separate restrictive license or contrary per-file license header. The exact
upstream license is retained in `upstream/LICENSE` and
`third_party/ISCE3_LICENSE.txt`; the full Apache license is the package `LICENSE`.
All original attribution and notices must accompany redistribution.

SNAPHU was assessed but was not copied. Its official
[README](https://web.stanford.edu/group/radar/softwareandlinks/sw/snaphu/README)
contains a restriction on charging for redistribution, as well as separate
noncommercial terms for CS2. Removing CS2 alone does not remove the former
condition. No SNAPHU or CS2 code is part of this port.

## Exact source bank and reproducible modifications

`upstream/` retains the exact ISCE3 files, including the unused GDAL-based
`Unwrap.cpp` for comparison/provenance. `upstream/manifest.json` records commit,
Git blob IDs and SHA-256 for every source file. Original Git blob identities
were checked when the files were copied. The original files are not modified.

`port_upstream.py` deterministically creates `src/` from those checked sources.
It applies these explicit changes:

- Replace the unused GDAL `Raster` include with a forward declaration. The
  GDAL raster orchestration in `Unwrap.cpp` is not linked. Our public entry is
  the separate in-memory C ABI in `isce2_s1_icu.cpp`.
- Replace raw owned arrays with RAII ownership, so cancellation, allocation
  failure and exceptions release all buffers. Exceptions become C status codes.
- Add thread-local cancellation polling. Each call owns its numerical state;
  no process exit, signal handlers, file I/O or external processes are used.
- Generate tree realizations serially, avoiding the upstream shared-Boolean
  OpenMP write race and bounding memory. The seed/order and core calculations
  otherwise remain the upstream algorithm.
- Widen component labels from 8 to 32 bits. Sparse masks can exceed 255 regions
  without label truncation.
- Track grass members/perimeters explicitly. This preserves traversal and
  arithmetic while avoiding a full-raster reset/copy for every component.
- When a bounded tree search leaves a charged twig, connect that twig to its
  nearest raster boundary. This adds a valid cut to ground rather than silently
  leaving an unresolved phase loop. The extension is enabled by the public
  adapter and disabled for raw upstream-kernel comparison.

The C ABI adapter additionally normalizes the input phase, excludes low-quality
and masked samples, and uses zero phase only as an internal masked extension.
This extension lets the charge/tree calculation see winding around masked
holes; negative coherence prohibits propagation through those holes, even at a
zero quality threshold. Reported `residue_count` counts only fully supported
four-pixel cells. `algorithm_residue_count` also counts extension-boundary charges.

All branch-cut pixels are excluded from the delivered measurements. Remaining
regions are relabelled by actual four-neighbour connectivity. Their gauge is
fixed at the highest-coherence pixel by an integer number of cycles. Published
within-component edges are checked for unresolved cycle defects; failures are
returned, not published as valid phase.

## Evidence and limits

`python native/icu/verify_upstream.py` builds the exact pristine residue/tree/
grass sources and the port separately with a developer C++ compiler. Five
synthetic cases compare every residue, cut, raw label and raw phase value:
multi-fringe ramp, residue dipole, winding masked hole, noisy multi-residue
surface and the pinned upstream Buckley residue example. The tested Linux
build gave exact equality for every compared field. The public adapter's extra
grounding/masking/gauge behavior is tested separately in `tests/test_icu.py`.

Those comparisons establish a scoped source-port check, not real-scene
equivalence, numerical identity across all toolchains or geodetic accuracy.
The native C ABI and `icu_unwrap` adapter handle one bounded raster and do not
provide ICU's GDAL tile orchestration. The separate `icu_tiled` overlap driver
is documented in `docs/ICU_TILED.md`. Optional phase-gradient/intensity neutron code is retained but
not exposed by C ABI version 1; both modes are off in upstream defaults.

Windows compilation/execution must be reported separately. No Windows
execution result is implied by the C++ source or Linux tests.
