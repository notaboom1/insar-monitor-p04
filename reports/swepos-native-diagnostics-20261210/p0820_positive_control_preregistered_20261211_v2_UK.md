# Positive-control addendum: conditional ESD prior v2

**11 December 2026. Written after the v1 preflight rejection and before any native ESD phase fit.** This addendum preserves v1 and supersedes only its numerical prior for a conditional follow-up run. It is not a blind preregistration: the preflight rejection is already observed and is disclosed here.

## What happened in v1

The v1 run used the declared `center=0.0 px`, `half-width=0.1 px` prior and stopped at `esd_preflight`. It measured `max |sensitivity|=125.55185699 rad/px`, giving the strict ambiguity limit `π/max|sensitivity|=0.0250222715 px`; the prior exceeded that limit by `0.0749777 px`. The run did **not** call the ESD fitter, estimate or apply a shift, resample for ESD, form an interferogram, or unwrap. Evidence is in `validation_data/p0820_native_esd_unwrap_20261211.log` and `validation_data/p0820-native-esd-unwrap-20261211/manifest.json`.

## v2 prior and its basis

The follow-up prior is centered at `0.0 px` with half-width `0.022 px`. The archived amplitude-only block estimates range from `−0.0198` to `+0.0101 px`; the bound is `max(abs(offsets)) + 0.0022 px`. Thus all 12 estimates fit with a 0.0022 px envelope. This decision uses the saved amplitude evidence only; it does not use a native phase fit or shift estimate. The SNAP block median (`−0.016898 px`) and weighted mean (`+0.007327 px`) also fall inside, but SNAP's `+0.146916 px` block outlier does not and remains disclosed in the v1 report.

Against the already measured v1 sensitivity, the new interval leaves `0.0030223 px` below the ambiguity limit. The engine's outer `esd_maximum_shift=0.1 px` remains unchanged; the pair-specific prior interval bounds the actual estimator. The margin is narrow, so a subsequent ESD uncertainty/bound rejection is a valid diagnostic outcome, not grounds for further narrowing after seeing a fit.

The amplitude estimator uses native geometry-only resampled I/Q. It is a separate method, not an independent processing chain or a wholly independent confirmation of phase suitability. SNAP remains the independent processor for the matched coherence and ESD-block evidence. Its auto-downloaded precise orbit identity is still not hashed.

## Follow-up run: fixed items and criteria

All v1 inputs, selected bursts, SNAP comparison ROI, alignment, 5×5 coherence window, 3×7 looks, phase corrections, masks, and analysis criteria remain as recorded in `p0820_positive_control_preregistered_20261211_UK.md`. Only the pair-specific prior changed as described above. The run uses the same S1A IW2/VV acquisitions (`20240808T051442` → `20240820T051443`), two bursts, exact saved SAFE/orbit/DEM inputs, native ESD, and ICU tiled unwrap at coherence `≥0.3`.

The ESD gate remains: enough valid support, no ambiguity or prior-bound failure, and a final residual no larger than `0.01 px`. Then compare per-burst geometry/alignment, overlap ESD, matched coherence and wrapped phase on common support, and native unwrap coverage/components. Keep `scientific_acceptance=false`; this bounded pair does not establish general scientific acceptance.

## Reproduction artifacts

- v1 prior and preflight log: `validation_data/p0820_esd_prior_20261211.json`, `validation_data/p0820_native_esd_unwrap_20261211.log`
- amplitude basis: `validation_data/p0820_amplitude_prior_evidence_20261211.json`
- v2 prior: `validation_data/p0820_esd_prior_ambiguity_v2_20261211.json`
- exact run entry point: `validation_data/run_p0820_native_esd_positive_control_20261211.py`
- initial v2 launch traceback (wrong installed package selected; no processing): `validation_data/p0820_native_esd_unwrap_20261211_v2.log`
- v2 output: `validation_data/p0820-native-esd-unwrap-20261211-v2/`
- v2 engine-run log: `validation_data/p0820_native_esd_unwrap_20261211_v2_run.log`
