# Fernandina prepared-IFG numerical regression fixture

## Source and license

Source dataset: **InSAR stack of Fernandina volcano in Galápagos, Ecuador from Sentinel-1 descending track 128 processed with ISCE2/topsStack**, version 0.1, by **Zhang Yunjun and Falk Amelung**.

- Dataset and citation: https://doi.org/10.5281/zenodo.5498198
- Dataset license: **Creative Commons Attribution 4.0 International**, https://creativecommons.org/licenses/by/4.0/
- Original archive: `FernandinaSenDT128.tar.xz`, 277140032 bytes.
- Published archive MD5: `6870a746ec435e8b638f5550920a238e`.
- Downloaded archive SHA-256: `48809c53b382d09664958734ce2135547b127ff42d9d43b13e21f1a9f23cc9e9`.

## Changes made for this fixture

The included `crop.h5` is a derived 32 by 32 radar-coordinate crop: original rows 172:204, columns 79:111, using all 102 prepared interferograms and 36 acquisition dates. The crop reader used actual ISCE XML band, endian, interleave, dimensions and grid declarations. Unwrapped phase was converted to metres positive toward the satellite with scale `-0.05546576/(4*pi)`. Component labels and coherence were retained; no atmospheric correction, unwrapping repair, covariance calibration or geocoding was added. Source hashes are in `fernandina-crop-32.sources.json`.

The numerical reference pixel is original row188,column95, or local pixel(16,16). Its selection rule was fixed before examining displacement or comparison results and uses component validity and coherence only. The reference is not an independently verified stable physical control.

## Frozen independent software reference

`expected.npz` contains the output of the official MintPy displacement least-squares kernel at commit `054c6010b5e40e98fe16e283121fdd1ae4bc1732`, with the same spatial reference, component/coherence masks and temporal reference index0. It also stores the exact masks, source hash, protocol values and upstream source hash. Arrays load with `allow_pickle=False`.

Upstream source URL: https://raw.githubusercontent.com/insarlab/MintPy/054c6010b5e40e98fe16e283121fdd1ae4bc1732/src/mintpy/ifgram_inversion.py

Source SHA-256: `1f4337ca4a67b85324a070d4f8ff7238100656c8ac2392ce9b4e2f2a2b31ada6`.

The numerical benchmark evaluated only `estimate_timeseries` and `skip_invalid_obs` from that externally retained source, with `min_norm_velocity=False`, `inv_quality_name='no'`, `rcond=1e-12`, and `min_redundancy=1`. MintPy source code is not included in this fixture or the engine. To regenerate the reference, separately obtain that source and its original GPLv3-or-later LICENSE, then run:

```text
python scripts/benchmark_native_sbas.py tests/data/native_sbas_fernandina/crop.h5 --upstream-source /path/to/pinned/ifgram_inversion.py --output /new/comparison.json --reference-npz /new/expected.npz --reference-pixel 16 16 --min-coherence 0.3 --max-pixels 1024 --atol-m 1e-7 --rtol 1e-6
```

Normal regression tests require neither MintPy nor network access. They compare a new local workflow result against these frozen arrays.

## Meaning of the test

This fixture checks numerical software regression on real prepared measurements. The comparison does not independently validate phase ambiguity, corrections, physical reference stability, displacement accuracy or a complete MintPy pipeline. The tolerances are floating-point comparison tolerances, not geodetic accuracy claims. Scientific readiness remains `NOT_VALIDATED`.
