# Positive-control preregistration: S1A 2024-08-08 → 2024-08-20

**Written before the native ESD run.** Purpose: compare the native two-burst IW2/VV engine with the independent SNAP 13.0.0 processing on a bounded overlap ROI. This is a run-specific diagnostic, not scientific acceptance.

## Inputs and processing held fixed

| Input | Locked value |
|---|---|
| Reference / secondary | `STWK-REFERENCE.SAFE` / `STWK-SECONDARY.SAFE`, S1A, IW2/VV, acquisition IDs `20240808T051442` / `20240820T051443` |
| Selected bursts | Native burst indices 0 and 1; SNAP split indices 1 and 2 |
| Native precise orbits | `S1A_OPER_AUX_POEORB_OPOD_20240828T070608_V20240807T225942_20240809T005942.EOF` and `S1A_OPER_AUX_POEORB_OPOD_20240909T070622_V20240819T225942_20240821T005942.EOF` |
| DEM | Existing ellipsoidal SWEPOS DEM; native DEM array SHA-256 `75ce1b859a83a4d03b139eb82bf25512c7438f44c1b62f6b302c480a5e660c13` |
| Looks / coherence | 3×7 multilook; amplitude-weighted 5×5 coherence; phase correction before coherence-window summation |
| Native estimator | ESD, maximum shift 0.1 px, minimum coherence 0.3, minimum 32 samples, range/azimuth strides 16/4, max 1,000,000 samples, residual tolerance 0.01 px, Lanczos resampling |
| SNAP ESD | 10 overlap blocks, `Average`, threshold 0.3, `Linear` weights; no supplied shift |
| SNAP IFG phase | Flat-earth and topographic phase subtraction enabled using the same ellipsoidal DEM; 5×5 coherence |

The SNAP graph requests `Sentinel Precise (Auto Download)` rather than a named EOF path. Its orbit product is precise, but identity of the downloaded EOF by hash is not recorded; retain this as a comparison limitation.

## Frozen comparison area

The SNAP product is the no-Deburst radar-grid ROI `x=7994, y=1230, width=6006, height=648` before 3×7 multilook, producing 858×216 samples. The range start and width align with the native 7-sample look grid. Compare each burst separately, excluding the mixed transition row:

- Burst 0 overlap: SNAP ROI rows 37–95 against native looked rows 447–505 (59×858).
- Burst 1 overlap: SNAP ROI rows 97–154 against the native burst-1 grid at fractional row positions 0.667–57.667 (58×858). The fractional offset is required because the stacked SNAP crop starts two source lines after the second burst start.

Use radar sample/burst timing for alignment. Do not use the SNAP DIMAP latitude tie-point grid for pixel-level alignment: its sparse rows interpolate across the nonuniform time spacing of concatenated burst starts. The saved 5×5 SNAP coherence texture cross-correlates with the native geometry-only product at 0.996 for burst 0 and 0.963 after the burst-1 fractional-row mapping.

## Independent support and prior evidence

SNAP completed ESD on all 10 blocks. The weighted mean azimuth shift is `+0.007327 px`; nine block values cluster around the robust median `−0.016898 px` (MAD `0.003464 px`), while `+0.146916 px` is a clear outlier. Range shift is `+0.105469 px`; resultant is `0.95412`. This supports using the pair as a bounded diagnostic while preserving the outlier in the report.

On common overlap support, matched-window coherence is suitable for this comparison:

- Burst 0: SNAP median `0.3101`, native geometry-only median `0.3057`, correlation `0.9958`; fractions with γ≥0.3 are `53.9%` and `52.3%`.
- Burst 1, after fractional row alignment: SNAP median `0.3084`, native median `0.3053`, correlation `0.9628`; fractions with γ≥0.3 are `53.4%` and `52.5%`.

The acquisition-bound prior is frozen at center `0.0 px`, half-width `0.1 px`, equal to the already configured outer limit; it is not narrowed from the SNAP ESD result. The separate amplitude-domain estimator on saved geometry-only I/Q produced 12 parabolic estimates with median `−0.01335 px`, MAD `0.00365 px`, range `−0.0198…+0.0101 px`. This is an independent method, but it uses the native geometry-only resampled data; it is not an independent processing chain. The prior authenticity therefore remains `declared_not_independently_attested`.

## Native-run criteria, fixed before processing

1. Inputs, acquisition IDs, exact prior, and frozen ROI must match this record. Keep the January 05→17 SWEPOS pair as the separate difficult unwrap case.
2. The native ESD run must satisfy its configured numerical gates: no ambiguity or prior-bound failure, effective support accepted by the engine, and final residual ≤0.01 px. Record the applied shift and compare it with both SNAP’s weighted estimate and robust block median; do not claim processor equivalence from one pair.
3. Compare coherence on common valid support with the same 5×5 window, phase correction, and 3×7 look order. Report masks, distributions, correlation, and threshold support; do not infer quality from looks alone.
4. Compare wrapped phase on common support after the same total phase correction. Report each burst’s circular bias and residual quantiles for both γ≥0.3 and γ≥0.5. A useful diagnostic outcome is reduced high-coherence residual spread relative to the geometry-only baseline in both bursts; any remaining divergence is localized to its first stage.
5. Run native ICU tiled unwrap at the locked γ≥0.3 threshold. Report valid coverage and connected-component counts. Align each component by its own nearest integer 2π gauge before phase residual summaries. SNAP has not been unwrapped in this preregistration, so unwrap comparison is diagnostic unless an independent SNAP unwrap is produced on the matching burst grids.

No result from this pair changes `scientific_acceptance=false`; physical accuracy and general scientific acceptance remain outside this bounded control.

## Reproducibility artifacts

- SNAP graph: `validation_data/snap-positive-control-20240808-20240820/snap_positive_control_overlap_matched_graph.xml`
- SNAP output: `validation_data/snap-positive-control-20240808-20240820/snap_overlap_roi_native_matched_5x5_topo_3x7.dim`
- ESD prior: `validation_data/p0820_esd_prior_20261211.json`
- Amplitude evidence: `validation_data/p0820_amplitude_prior_evidence_20261211.json`
- Matched SNAP ESD logs: `validation_data/snap-positive-control-20240808-20240820/esd_logs_matched/`
