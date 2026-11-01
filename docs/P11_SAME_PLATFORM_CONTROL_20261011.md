# P1.1 retained same-platform control: 2021-01-01 / 2021-01-13

Scientific readiness: `NOT_VALIDATED`. This local diagnostic does not start
production P1.2 and does not establish phase/ESD acceptance.

- Original ESA precise EOF for Jan-13 obtained under a 4 MiB, two-request,
  120-second bound: 1,199,406 response-body bytes. Provenance:
  `work/same-platform-control-20261011/orbit-provenance.json`.
- Nine interior AOI controls mapped with the retained parent annotation and
  original EOF vectors; observed integer amplitude search found nine usable
  windows, no boundary peaks, median predicted NCC 0.290883.
  Report: `work/observed-amplitude-correspondence-e34045ef01ff42c68ddb770d80bd590b.json`.
- A short-path copy of the Jan-13 SAFE preserves all 16 files byte for byte;
  hashes and original location: `work/s13/copy-evidence.json`.
- Sandboxed native SNAP failed to open its native/cache resources. Shortening
  paths alone did not resolve it. With permitted cache access, Read/Write
  passed: 77,873,120 signed-int16 complex samples, zero mismatches against the
  assembled SAFE. This is not Jan-13 parent-SLC equality.
  Evidence: `work/same-platform-control-20261011/snap-v3/source-equality.json`.
- The first Back-Geocoding attempt rejected `externalDEMApplyEGM`; installed
  operator help does not expose that parameter. The corrected graph reuses
  verified read arrays and metadata, local SRTM tile and cached EGM96. No
  Apply-Orbit-File or acquisition node was included. Original EOF vectors
  were inserted into a separate diagnostic metadata copy.
- Corrected Back-Geocoding and 600 x 210 AOI crop completed with exit code 0,
  BISINC_5_POINT_INTERPOLATION, exported deramp phase and reramp disabled.
  Execution: `work/same-platform-control-20261011/snap-v4/execution.json`.
- Nine 33 x 65 patches: median log-intensity NCC 0.303086; median normalized
  complex coherence 0.143409 **without** flat-earth/topographic phase removal.
  No phase fit or threshold was used; these overlapping patches are not
  independent validation. Report:
  `work/same-platform-control-20261011/snap-v4/aoi-patch-diagnostics.json`.

Failed attempts snap-v1/v2/v3 remain retained, alongside successful v4.
Do not report overall v3 as successful: only its Read step and equality passed.
Complete AOI coverage, independent continuity, phase/ESD acceptance and wider
approved real layout remain open. Next phase work must account explicitly for
geometric phase and burst correspondence; this run supplies reproducible local
complex arrays for that work, not scientific acceptance.

Verification: 31 amplitude/phase/support tests passed after these changes.

## Geometric phase and overlap increment

Both additional native graphs completed with exit code 0, retained input
hashes, local external DEM, cached geoid and no acquisition operators.
The reramped stack and phase-corrected interferogram are separate outputs.

- `snap-v5-geometric-phase/geometric-phase-audit.json`: nine same AOI patches,
  median coherence 0.171408 before geometric removal, 0.190706 after flat-earth,
  0.193772 after flat-earth plus topographic phase. These use the reramped
  products; do not compare the earlier deramped 0.143409 as the same stage.
- Across the retained 600 x 210 crop, `reference * conjugate(secondary) *
  exp(-i*(flatEarth+topographic))` matches the exported complex interferogram
  with phase RMS 0.000141 rad, within float32 phase-export rounding scale.
  This is algebra, not geometry acceptance.
- Restoring exported deramp phases reproduces both new reramped legs with
  phase RMS approximately 0.000014 rad and negligible amplitude differences.
- A separate eight-node EOF/terrain solver at nine patch centres yields
  median **unwrapped** model-minus-SNAP geometric phase 5.794647 rad, ranging
  about 5.60 to 5.95 rad. No cycle alignment or empirical correction was used.
  The solvers share inputs and differ in timing/orbit/flat-earth models; this
  discrepancy remains unexplained and is not interpreted as displacement.
- `snap-v6-overlap-phase/overlap-phase-audit.json`: 74,411 common finite
  nonzero candidate duplicate pairs, selected by retained nearest reference
  annotation time, same column. Corrected duplicate-interferogram complex
  coherence 0.249322 and unit-phasor concentration 0.155248; geometric phase
  removal barely changes these overlap metrics. No threshold or accepted
  matching is inferred. The overlap lies outside requested AOI.

Paths above are relative to `work/same-platform-control-20261011/`.
Open next steps: explain the direct-model phase difference and independently
establish burst correspondence before phase/ESD acceptance. No new data were
downloaded in this increment; original arrays and previous products remain.

## Orbit-model discrepancy isolated by native controls

The previously unexplained 5.794647 rad signed median is now largely explained
by orbit representation/interpolation, rather than radar-array corruption.

- `orbit-interpolation-timing-audit.json` isolates EOF eight-node Lagrange,
  retained DIMAP vectors, cubic fits and removal of annotation time correction.
  TOPS flat-earth uses 8 adjacent vectors: the retained reference subset spans
  7 seconds, secondary subset 70 seconds. Fitting all retained vectors is a
  deliberately contrasting sensitivity and does not reproduce TOPS processing.
- Reproducing adjacent-eight cubic fits lowers signed model-minus-SNAP median
  from 5.794647 to -0.212893 rad. Disabling annotation time correction changes
  this negligibly; it does not explain the large initial difference.
- Native `snap-v7-orbit-degree5` changes only Interferogram orbit degree 3→5.
  Both reference and secondary stack complex arrays are identical to v5.
  Native phase change median 6.216517 rad supports the interpolation cause;
  approximate numerical prediction is 6.450492 rad, not exact Java equivalence.
- Native `snap-v9-both-original-eof-relative-paths` uses a separate reference
  metadata copy with original EOF vectors, degree 5 and unchanged source arrays.
  Comparison with the original-EOF model at nine points: median absolute
  unwrapped residual 0.008505 rad, RMS 0.015322, maximum absolute 0.026335.
  No empirical phase fitting or cycle adjustment. All reference crop complex
  samples remain identical. Secondary resampling may change with orbit metadata.
- Corrected patch coherence median is 0.197115 in this control, versus 0.193772
  in degree-3 v5. Better model agreement does not establish image registration.
- `snap-v8-both-original-eof` failed because relocated DIMAP absolute data links
  did not load tie-point grids. It is retained; v9 uses verified relative links
  to original data. No input product or original metadata was overwritten.

Evidence: `native-orbit-phase-controls.json`, plus native v7/v9 execution graphs,
logs, exported phases and complex arrays. Independent phase/ESD, burst matching
and complete coverage gates remain OPEN; scientific readiness NOT_VALIDATED.

## Within-epoch common-ground and native ESD increment

`within-epoch-common-ground-amplitude.json` maps each first-burst ground point
back into the second burst using the same epoch's original EOF and parent XML.
At nine overlap locations per epoch, raw TIFF searches use complete annotation
support, two window sizes and six-pixel search radius. All 36 searches usable,
no boundary peaks; row shifts zero, column shifts at most one pixel. Reciprocal
returns: Jan-01 9/9 and 8/9, Jan-13 8/9 and 9/9 for 33x65 and 49x97 windows.
These patches overlap and are outside requested AOI; no accepted subpixel
accuracy or complex phase correspondence is inferred.

`snap-v10-esd-control` ran native Enhanced-Spectral-Diversity on the retained
original-EOF pair, then wrote only the 600x210 AOI crop. Estimator settings:
128x128 fine correlation windows, 8-pixel accuracy search, oversampling 32;
Periodogram, 10 blocks per overlap, inverse-quadratic weights, native internal
coherence threshold 0.3 and cross-correlation threshold 0.1. These are estimator
settings, not scientific acceptance criteria. Output/deadline limits retained.
No manually supplied shifts, acquisition node or radar download.

Execution succeeded in 84.578 seconds. Preserved native JSON estimates for
exact selected pair: range 0.015625 pixels; azimuth -0.004170606463 pixels.
Native shared shift JSON files were copied promptly into this attempt directory
and matched to the pair and execution interval; future audits use retained copies.

`snap-v10-esd-control/esd-audit.json`: reference crop complex samples unchanged.
On common finite nonzero support in nine AOI patches, median log-intensity NCC
0.303086 before and 0.302991 after; corrected complex coherence 0.197111 before
and 0.197923 after. This comparison reuses the pre-ESD geometric phase on the
unchanged reference grid, rather than claiming a newly exported native IFG.
AOI patches lie outside the azimuth-estimator overlap; independence from range
estimation training windows has not been established.

Native ESD execution is now evidenced. Independent ESD precision, accepted
burst correspondence, broader continuity and scientific acceptance remain OPEN.


### ESD estimator sensitivity: Periodogram versus Average

Completed a second native SNAP control in `snap-v11-esd-average-control` (81.594 s, exit 0). Inputs, preprocessing graph, crop, and all other ESD parameters match the retained Periodogram control; only estimator and output path differ. Both shift reports were retained separately, checked against the date pair and execution interval. Nine AOI patches have identical support-mask hashes and baseline metrics.

| Estimator | Range shift, pixels | Azimuth shift, pixels | Median corrected complex coherence |
| --- | ---: | ---: | ---: |
| Periodogram | 0.015625 | -0.004170606463 | 0.197922803 |
| Average | 0.015625 | -0.007159758473 | 0.197903624 |

Average minus Periodogram azimuth shift is -0.002989152010 pixels. Reference complex samples have zero mismatches in both controls. Range agreement is expected because the estimator switch controls azimuth ESD, not range correlation. These are method-sensitivity measurements, not an independent precision bound or physical motion. The small coherence change does not establish accepted coregistration. Both methods reuse the same inputs and one overlap; independent phase/ESD acceptance remains open. No new downloads occurred.

Reproduce with `scripts/run_same_platform_esd_control.py --estimator Average` in a fresh attempt directory, then `scripts/audit_same_platform_esd_control.py --estimator Average` and `scripts/compare_same_platform_esd_estimators.py`. The runner refuses to overwrite an existing attempt. Evidence: `work/same-platform-control-20261011/esd-estimator-sensitivity.json`.

### Detailed native ESD metadata capture: retained failed attempts

The bandless estimate-only graph (`snap-v12-periodogram-block-metadata`) exited
zero but wrote no DIMAP. Its historical execution JSON incorrectly retained a
completed status alongside a missing-output error. This attempt is FAILED for
metadata capture and is not acceptance evidence. The runner now resets status
to FAILED on every execution/output-verification exception; a regression test
exercises exactly a zero native exit with no output.

An explicitly labelled one-pixel export marker (`snap-v14-periodogram-block-export`)
wrote a DIMAP but lacked the ESD Measurement section. The marker is not SAR data
and is excluded from scientific evidence. Installed SNAP creates detailed ESD
metadata during operator execution, after graph initialization has copied it
into downstream products. This agrees with the current upstream
[SpectralDiversityOp source](https://github.com/senbox-org/microwave-toolbox/blob/master/sar-op-sentinel1/src/main/java/eu/esa/sar/sentinel1/gpf/SpectralDiversityOp.java).
The unsuccessful graph-export option was removed from the reusable runner.

Direct native capture uses a separate pinned JPype 1.6.0 diagnostic installation
under `work/jpype-runtime`, rather than altering the API environment. The exact
CPython 3.12 Windows wheel SHA256 was checked against PyPI metadata: two HTTPS
requests, 385,527 response-body bytes (355,702 wheel bytes), within a 2 MiB/60 s
scope. Evidence: `work/snap-bridge-dependency-20261011/result.json`.
`snap-v16-direct-blocks` failed before ESD estimation because the default Java
locale could not parse English date tags. The follow-up fixes only the process
locale to English; it preserves the failed attempt and the same radar inputs.

`esd_block_diagnostics.py` describes native weighted block means, weight
concentration, weighted RMS spread and leave-one-block-out sensitivity. Zero
weights are excluded explicitly; no supported blocks or only one supported
block cannot fabricate a precision result. These quantities are descriptive,
not confidence intervals, inverse-variance uncertainties or independent accuracy.
The new diagnostics, native metadata importer and missing-output guard pass
36 targeted tests using the existing workspace temporary-directory helper.
The initial ordinary test attempt encountered nine Windows temporary-directory
ACL setup errors; rerun assertions were unchanged. Log:
`work/p11-esd-block-tests-20261011.log`.


### Direct native block capture completed

`snap-v19-direct-blocks-ordered-sources` completed in 143.375 s, exit 0, using
installed SNAP directly with a 2 GiB Java heap, 512 MiB JAI cache and two active
processors. The native operator executes before metadata is read; captured
native fields are stored in a metadata-only DIMAP-shaped envelope, not a full
DIMAP scene. No radar bands, export markers or physical displacement were
created by this successful diagnostic. Both methods reproduce the retained
raster-control JSON shifts exactly (difference 0.0 pixels).

| Method | Positive-weight blocks | Weighted RMS spread, pixels | Correction range when deleting any one block, pixels |
| --- | ---: | ---: | --- |
| Periodogram | 10/10 | 0.000643242080 | -0.004284349879 to -0.004063866756 |
| Average | 10/10 | 0.001506353878 | -0.007474464853 to -0.006837655330 |

Weight concentration corresponds to 9.8092 equally weighted blocks for both
methods; this is an algebraic description, not 9.8092 independent observations.
Native overall sign is opposite to the weighted block mean for this two-node
pair. Reconstruction residuals from native float32 metadata are -5.77e-12 and
2.25e-10 pixels respectively. Deleting one block does not bridge the difference
between the methods. No confidence interval, inverse-variance interpretation
or scientific accuracy threshold is inferred.

Retained troubleshooting evidence: the 512 MiB bridge run (`snap-v17`) exhausted
Java heap while resampling the overlap, and was stopped after the recorded
error; the 2 GiB run (`snap-v18`) captured metadata but the source-role check
rejected it because GPF's array overload reordered sources. The final run uses
an explicit ordered source map and validates Jan-01 reference / Jan-13 secondary
band roles before ESD. These failed attempts are excluded from acceptance. The
historical v12 status has an appended `capture-status-correction.json`, retaining
its original report unchanged. No global Java locale, SNAP memory configuration
or source products were edited.

Reproduce in a fresh attempt with `scripts/run_direct_snap_esd_blocks.py`, then
`scripts/audit_direct_snap_esd_blocks.py`. Both refuse incomplete evidence; the
runner refuses to overwrite its retained attempt directory. The auditor checks
native module, graph/input/metadata/evidence hashes, the executed script snapshot,
source roles, identical parameters except estimate-only output mode, and
independently recomputes weighted block statistics from captured native records.
Evidence: `work/same-platform-control-20261011/snap-v19-direct-blocks-ordered-sources/block-audit.json`.

Independent phase/ESD accuracy and broader continuity remain OPEN. This is a
successful extraction and numerical audit of native estimates, not independent
scientific truth or production P1.2 processing.

### Independent processor runtime available (2026-10-11)

Installed and smoke-checked ISCE2 2.6.5 in Ubuntu 26.04.1 on WSL1. Core imports succeeded and `stackSentinel.py --help` returned exit 0 after adding documented package paths. A real SAFE-processing smoke test is still needed. The WSL1 kernel predates modern Linux; passing imports/help does not validate processor compatibility or scientific output. No real SAR inputs were acquired/processed. Evidence: `work/isce2-wsl1-runtime-20261011.json`; P1.1 remains OPEN / NOT_VALIDATED.

### ISCE2 metadata-only SAFE read (2026-10-11)

The retained Jan-01 and Jan-13 `S1B_IW_SLC` SAFE inputs were parsed with ISCE2
2.6.5 `Sentinel1.parse()` in Ubuntu 26.04.1 / WSL1, using each annotation,
manifest and already retained precise EOF. ISCE2 loaded nine and eight orbit
vectors and populated the SAFE metadata for both dates. Each measurement TIFF
is 311,544,304 bytes; neither was opened and zero SAR pixel samples were read.
No network requests or new data downloads occurred; `extractImage()` and
`stackSentinel.py` were not run.

The parse succeeds with the precise EOF. If ISCE2 instead falls back to the
annotation orbit, its `OrbitExtender` path cannot load native
`orbit2sch.abi3.so` (`undefined symbol: orbit2sch_`). This check establishes
metadata parsing with a retained orbit file, not TIFF compatibility, full
processing, interferometric output or scientific quality. Evidence:
`work/isce2-safe-metadata-20210101-20261011.json` and
`work/isce2-safe-metadata-20210113-20261011.json`. The evidence ledger records
the pair as a bounded local diagnostic; it does not close any science gate.

### Bounded TIFF payload read (2026-10-11)

GDAL 3.10.3 in the same WSL1 ISCE2 environment opened both existing
measurement TIFFs read-only. Each reports one `CInt16` band of 25,820 × 3,016
and 25,820 × 1 blocks. Three 32×8 windows per file returned valid-shaped,
finite arrays; 1,536 values were requested in total. Since each TIFF block is a
full-width row, 24 rows per file (619,680 complex values) may have been decoded
to satisfy those requests. Physical bytes read from disk were not measured.
No complete raster scan, `extractImage()`, stack processing or download ran.
This is a selected payload-reader compatibility check, not full SAFE
compatibility or scientific acceptance. Evidence:
`work/isce2-safe-window-read-20261011.json`.

### TIFF windows within annotation support (2026-10-11)

The first three-window probe did not select pixels inside the SAFE
`firstValidSample`/`lastValidSample` masks. Its edge zeros are therefore only
outside-support padding, and its nonzero middle values are not treated as SAR
evidence. A follow-up selected one 32×8 window from the common valid-sample
interval in each of the two bursts, for both Jan-01 and Jan-13. All 1,024
requested sample positions were annotation-supported and finite; all were
nonzero. Four windows touched 16 full-width scanline blocks per TIFF in total
(413,120 complex values potentially decoded per TIFF). No full raster scan,
download or stack processing occurred. This confirms bounded GDAL access to
annotation-supported payload values, but does not establish AOI coverage,
geolocation, phase quality, continuity or scientific readiness. Evidence:
`work/isce2-safe-window-valid-payload-20261011.json`. P1.1 remains OPEN /
NOT_VALIDATED.

### One-metre AOI support audit (2026-10-12)

Expanded the annotation-based estimate to a 1 m grid using bounded row chunks.
The grid contained 4,100,550 centres inside the pilot AOI. Both dates located
and supported all centres; all map to burst 0. This is 25 times as many points
as the 5 m grid and 100 times as many as the 10 m grid. Only the two SAFE
annotation XML files were read; no measurement TIFF samples, network or stack
processing were used. Evidence:
`work/kyiv-pilot-2km-aoi-support-1m-20261012.json`.

The dense result substantially narrows the space in which a support gap could
be missed, but it remains an annotation model using sparse geolocation tie
points. It does not establish exact area coverage or independent geolocation
accuracy. The AOI gate therefore remains OPEN.

### Finer sampled AOI valid-sample support (2026-10-12)

Repeated the existing annotation-geolocation support estimate at 5 m spacing
for the structurally validated Jan-01/Jan-13 pair. The projected grid had
164,000 centres inside the pilot AOI. Both SAFE annotations located and
supported all 164,000; all mapped centres fall in burst 0. The calculation
read two annotation XML files only: no measurement TIFF pixels, network data,
or stack processing. Evidence: `work/kyiv-pilot-2km-aoi-support-5m-20261012.json`.

This is four times as many sample centres as the retained 10 m grid and sixteen
times as many as the 20 m grid. A 1.0 sampled support fraction does not establish
exact geographic coverage: the method interpolates sparse geolocation tie
points and a 5 m grid can still miss narrower gaps. AOI coverage acceptance
remains OPEN; phase/ESD, continuity and overall P1.1 readiness remain
NOT_VALIDATED.

### Independent ISCE2 pair interferogram diagnostic (2026-10-12)

Ran ISCE2 2.6.5 `stackSentinel.py` locally for the retained 2021-01-01 / 2021-01-13 IW2 VV pair, using geometry coregistration, both bursts, retained precise EOFs and the cached SRTM 3Sec tile. Reference unpack/topography, secondary unpack, baseline, `geo2rdr`, `resamp_withCarrier`, common-valid-region extraction, reference/secondary merging, burst and merged interferograms, and filtered interferogram/coherence completed. No network requests or SAFE edits occurred. No phase unwrapping or deformation estimation was run.

The merged product is 2868 x 949. The 2,917 AOI geolocation cells had finite, nonzero interferogram values and valid band-2 coherence; median coherence was 0.363 and mean was 0.404. These are output and signal diagnostics only. The cached DEM is slightly short at the western edge of burst 2, while the AOI longitude begins at 30.7918 degrees and is within the DEM. Full intermediate rasters remain in the WSL temporary processing tree; the retained diagnostic records product sizes, hashes and AOI summaries. Evidence: `work/isce2-independent-pair-aoi-diagnostic-20261012.json`.

Audited the installed resampling source, run configuration and actual output hashes. The TOPS wrapper estimates and supplies the secondary azimuth carrier; it leaves the range carrier unset, for which ISCE2 explicitly constructs a zero polynomial. This is expected in this code path. SLC flattening was enabled during `resamp_withCarrier` (`True` in the run log); the later `generateIgram` offset flattening flag was explicitly false. SHA-256 hashes for all four reported IFG/coherence rasters match the files in the retained WSL processing tree. This confirms run configuration and artifact identity, not phase correctness. Evidence: `work/isce2-resampling-carrier-audit-20261012.json`.

A nine-control comparison with the SNAP ESD crop was also recorded. The SNAP subset offsets are 10950/780. Median absolute wrapped differences were 1.917 rad for the direct phase convention and 1.322 rad for its conjugate. The local SNAP windows have weak complex concentration and are not identical in support or filtering to the geometry-multilooked ISCE2 pixels; therefore this is inconclusive and does not close phase/ESD acceptance. Evidence: `work/snap-isce2-same-ground-phase-diagnostic-20261012.json`.

This is one two-date, one-swath pair. Independent external phase truth, validated geolocation, cross-slice AOI continuity and accepted criteria remain missing. The AOI, continuity and phase/ESD gates remain OPEN; P1.1 remains OPEN and scientific readiness remains NOT_VALIDATED.

### Independent GNSS reference feasibility check (2026-10-12)

Reviewed the official Ukrainian GNSS station inventory, IGS station record and EUREF product catalogue. Public archive links expose daily RINEX v3 from 2021, but date-specific files were not checked or downloaded. The nearest candidate with a coordinate source found in this pass is KVDA at an older 2012 reference position, about 9.1 km from the AOI bounding box; IGS station GLSV is about 21.1 km away. Neither is a collocated ground-truth point. No independent 2021 displacement series or station inside the AOI was verified, so this search does not close geolocation or phase/ESD acceptance. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.

Follow-up review of the MAO observations archive found a public GLSV 30-second record series and a daily RINEX v3 archive entry point from 2021. The archive table inspected does not list KVDA, and it does not prove availability on the two target SAR dates. No GNSS files were downloaded; this confirms a candidate data source only. Sources: [MAO station inventory](https://gnss.mao.kiev.ua/node/141), [MAO observation archive](https://gnss.mao.kiev.ua/en/node/139).

Used the year selector on both official MAO daily availability pages and inspected 2021. The RINEX v2 and v3 pages show monthly charts for March through December; they do not show January or February charts. This is a negative archive-page finding, not proof that individual January raw files do not exist. No RINEX files were downloaded. The January 1/13 observation availability remains unverified. The MAO observations page lists GLSV 30-second Compact RINEX data from 1997/343 and gives RINEX v2/v3 path and filename patterns, but the exact target-day files were not queried or opened. Sources: [MAO observations page](https://gnss.mao.kiev.ua/node/3), [RINEX v2 2021 availability](https://gnss.mao.kiev.ua/?q=node/176), [RINEX v3 2021 availability](https://gnss.mao.kiev.ua/?q=node/177).

### GLSV archive and station metadata follow-up (2026-10-12)

The official MAO GLSV station page identifies DOMES 12356M001, installation on 1997-12-16, and the receiver/antenna configuration from 2019-06-21. It publishes IGb08 and ETRF2000 coordinates and velocities at epoch 2005.0 and links daily RINEX archives. The MAO observation catalog lists GLSV 30-second Compact RINEX records from 1997/343 and documents the path/name pattern. This is useful station metadata and a route to possible epoch-specific observations; it is not an independently processed coordinate for 2021-01-01 or 2021-01-13 and is not an AOI-collocated control. Exact-day archive access could not be checked from the current shell because outbound connection attempts failed; no GNSS or SAR payloads were downloaded. P1.1 geolocation remains OPEN / NOT_VALIDATED. Evidence updated in `work/p11-independent-geodetic-reference-feasibility-20261012.json`. Sources: [GLSV station record](https://gnss.mao.kiev.ua/?q=node%2F2), [MAO observation catalog](https://gnss.mao.kiev.ua/node/3).

### Exact-date GLSV observation files confirmed (2026-10-12)

Used the public EPN Historical GNSS Data Center API as an alternate mirror after the MAO FTP host could not be reached from the shell. It confirmed and supplied one daily RINEX 3 file for each SAR acquisition date: `GLSV00UKR_R_20210010000_01D_30S_MO.crx.gz` (2,520,932 bytes) and `GLSV00UKR_R_20210130000_01D_30S_MO.crx.gz` (2,503,328 bytes). Both files were saved under `work/gnss-glsv-daily-20210101-20210113/`; SHA-256 hashes and EPN API metadata are recorded in `work/p11-independent-geodetic-reference-feasibility-20261012.json`. The compressed headers identify marker GLSV / DOMES 12356M001, the same TRIMBLE NETR9 5.45 receiver and TRM115000.00 antenna, and 30-second observations spanning the full GPS day on each date. The headers provide the same approximate ECEF coordinates, not a date-specific independent solution. This confirms availability of the input observations; the published NGL final daily coordinate products are summarized below. GLSV remains about 21 km from the AOI and P1.1 geolocation remains OPEN / NOT_VALIDATED. Sources: [EPN HDC API documentation](https://gnss.be/documentation.php), [GLSV station record](https://network.igs.org/GLSV00UKR).

### Published TOPS ESD reference check (2026-10-12)

Reviewed ESA conference and SNAP documentation for external accuracy context. An ESA-hosted TOPS coregistration abstract describes better than 0.001 azimuth pixels as necessary to avoid phase ramps and notes that ESD accuracy depends on overlap phase/coherence; its network method usually selected coherent pixels above 0.85. SNAP's generic complex-image guidance gives better than 0.05 pixels for same-geometry flat areas, but that is not a TOPS ESD residual criterion. ESA's ETAD help says the correction can improve geometric accuracy to centimetric levels, but does not certify these retained products or replace AOI ground control. Sources: [ESA LPS16 TOPS coregistration abstract](https://lps16.esa.int/page_session100.php), [SNAP coregistration guidance](https://step.esa.int/main/wp-content/help/versions/13.0.0/snap-toolboxes/eu.esa.microwavetbx.microwavetbx.rcp/tutorials/coregistering_products.html), [SNAP ETAD help](https://step.esa.int/main/wp-content/help/versions/13.0.0/snap-toolboxes/eu.esa.microwavetbx.sar.op.sentinel1.ui/operators/S1ETADCorrectionOp.html).

The retained ESD method difference is 0.002989 pixels; block RMS spreads are 0.000643 (Periodogram) and 0.001506 pixels (Average). Those are estimator-sensitivity statistics, not residual registration error or independent truth. The reference values do not establish that this AOI passes or fails, and no project acceptance threshold was inferred. The selected patch median coherence is 0.194, far below the >0.85 example in the ESA network method; these are different measures and scopes, so this flags limited evidence quality rather than a universal cutoff failure. Gate remains OPEN. Evidence: `work/p11-esd-literature-reference-audit-20261012.json`.

### NGL daily final position series extracted (2026-10-12)

The Nevada Geodetic Laboratory station page links a 24-hour final `tenv3` position series in IGS20. Its format notes define east, north, and vertical coordinates as split integer/fractional values in meters, with daily east/north/up standard deviations; the nominal longitude is wrapped for this station (`-329.503...°`, equivalent to `30.4967...°`). The file `work/gnss-glsv-daily-20210101-20210113/GLSV.tenv3` has SHA-256 `CFC3B945310E26424824B85B0720CFDB03E5C55287B6BD653C83AF4FF9B1036F` and contains these daily final solutions:

| Date | East (m) | North (m) | Up / height (m) | 1-sigma E/N/U (m) |
|---|---:|---:|---:|---|
| 2021-01-01 | -232.146907 | 5,581,356.230559 | 226.306667 | 0.000644 / 0.000882 / 0.002613 |
| 2021-01-13 | -232.148956 | 5,581,356.230531 | 226.308765 | 0.000646 / 0.000881 / 0.002627 |

The difference between these two reported station solutions is -2.049 mm east, -0.028 mm north, and +2.098 mm up over 12 days. This is a difference between processed coordinates at the remote GLSV monument, not a verified deformation measurement at the AOI; daily noise, reference-frame behavior, and intervening time-series variation have not been assessed. The station page identifies 24-hour final solutions and IGS20, while the format README documents coordinate fields and sigmas. The RINEX inputs remain header-inspected only; no independent PPP was run. GLSV is about 21 km from the AOI, so this adds regional context only and closes no P1.1 gate. Sources: [NGL GLSV station page](https://geodesy.unr.edu/NGLStationPages/stations/GLSV.sta), [NGL tenv3 format README](https://geodesy.unr.edu/gps_timeseries/readmes/README_tenv3.txt). Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.

### Kyiv municipal geodetic control source (2026-10-12)

Identified the official Kyiv Municipal Geodetic Network portal as a possible source of in-city control monuments. It is not a free-download catalogue: coordinates/elevations are issued through an order workflow to entities legally entitled to perform the relevant work. The currently published agreement states the service is free of charge, while allowing the administrator to change price terms with notice. The paper application is for a defined object and purpose; the agreement also requires work materials and a point inspection/update report with photos after the work. The portal is public and the order documents are published; no MGN-specific wartime suspension notice was found, but an individual approval is not guaranteed. No AOI coordinates were transmitted, and no request or agreement was submitted. This is a feasible lead, not validation data; the geolocation gate remains OPEN. Sources: [Kyiv Municipal Geodetic Network](https://mgm.kyivland.gov.ua/), [published agreement](https://mgm.kyivland.gov.ua/docs/dogovor.pdf). Evidence: `work/p11-kyiv-municipal-control-feasibility-20261012.json`.

### Historical DGM point extract supplied by user (2026-10-12)

The user found a table that exactly matches an official State Geodetic Service PDF: an extract of coordinates and elevations of State Geodetic Network points from the Geodetic Data Bank, prepared 2017-09-18 for the State Enterprise Center of the State Land Cadastre. It declares UA_UCS_2000/LCS_32 (Kyiv Oblast local coordinate system based on UCS-2000; x=northing, y=easting) and Baltic 1977 heights. The extract explicitly says it was valid through 2018-03-31. It contains ten named points, several with heights and leveling classes; the Voskresenskyi point has no height in the table. This is a genuine geodetic-control source and a stronger lead than Google Earth terrain/imagery readouts. A preliminary conversion of the AOI bbox into LCS_32 puts Voskresenskyi about 17.1 km and Hoholiv about 18.1 km from the bbox; the EPSG:9821 operation reports no stated transformation accuracy, so treat the distances as approximate (about 17.23 km and 18.05 km). The points are not collocated controls. The extract is historical: current monument condition and coordinate status have not been verified. Do not treat the expiration date as proof that monument coordinates are invalid, but obtain current confirmation before using any point as validation. No P1.1 acceptance gate closes yet. Sources: [matching official Geodetic Data Bank extract](https://dzk.gov.ua/wp-content/uploads/2018/02/Tehnichna-dokumentatsiya-shhodo-inventar.pdf), [official Kyiv Oblast LCS_32 CRS reference](https://dgm.gki.com.ua/files/uploads/documents/Kyivska_20170301.pdf), [DGC CRS/EPSG mapping](https://land.gov.ua/wp-content/uploads/2025/01/td_10k_specification.pdf). Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.

### User's GNSS field points received (2026-10-12)

The user supplied six named points (`1340`, `1338`, `B1`, `B4`, `L1`, `B2`) with X/Y/Z values; exact values are preserved in the feasibility JSON. The user confirmed horizontal CRS UA_UCS_2000/LCS_32 for Kyiv Oblast. Vertical datum/geoid, survey date, GNSS method, and uncertainties remain unknown. The user recalls a Ukrainian height system, but this is not confirmed: the cited DGC specification states that Ukraine used Baltic Height System 1977 through 2025 and EVRS from 2026-01-01. GNSS output may also be ellipsoidal height, so do not assign a vertical datum without date/settings. The EPSG:9821 projection places the cluster around 50.3822 N, 30.4750 E, about 22.5 km west of the AOI bbox edge, and roughly 2.7 km from the old Самбурки DGM point. The CRS operation reports no stated transformation accuracy, so the AOI offset remains approximate. This is regional data, not AOI ground control, unless the AOI definition/site is revised. The six reported Z values span 3.089 m across a roughly 51 m east-west by 23 m north-south cluster; this is spatial variation, not measurement error. Acceptance effect NONE pending vertical/reference and survey-quality metadata and confirmation of point-to-AOI relationship. Source for vertical-system transition: [DGC 1:10,000 specification](https://land.gov.ua/wp-content/uploads/2025/01/td_10k_specification.pdf).

### User GNSS points: horizontal placement updated (2026-10-12)

The user confirmed UA_UCS_2000/LCS_32 (Kyiv Oblast) for six field points.
Transforming their coordinates with pyproj's EPSG:9821 definition places
them around 50.3822 N, 30.4750 E. Their distances to the pilot AOI bounding
rectangle are 22.51-22.56 km. The nearest point in the historical DGM extract
is Самбурки, 2.729 km from the closest user point. The CRS operation reports
no stated transformation accuracy, so AOI offsets remain approximate. The
user has no survey date, GNSS processing details, uncertainty estimates, or
confirmed vertical datum; do not interpret Z as Baltic77, EVRS, or ellipsoidal
height. This is regional horizontal context, not AOI ground truth. The exact
point list and calculations are retained in
`work/p11-independent-geodetic-reference-feasibility-20261012.json`.

This does not close any scientific gate. Independent AOI geolocation/terrain
accuracy, cross-slice continuity, and independent phase/ESD acceptance remain
open; P1.1 remains open and `scientific_readiness` remains
`NOT_VALIDATED`.

### GLSV 13-day published coordinate-series context (2026-10-12)

The local NGL IGS20 `tenv3` file contains 13 consecutive 24-hour final
solutions for GLSV from 2021-01-01 through 2021-01-13. Across the window,
sample standard deviation / full range were 0.851 / 3.264 mm east,
1.193 / 4.104 mm north, and 3.386 / 9.506 mm up. The Jan-13 minus Jan-01
coordinate differences are -2.049, -0.028, and +2.098 mm, respectively.
Combining only the two endpoint formal daily sigmas under an independence
assumption gives 0.912, 1.247, and 3.705 mm; these ratios do not model shared
frame errors or temporal correlation. Thus the endpoint up difference is small
relative to its formal uncertainty; the east difference exceeds the formal
endpoint combination but is still not a verified displacement. Daily scatter
includes unresolved noise and possible station motion. GLSV remains about 21 km
from the AOI, and the series is published station context rather than a new
PPP solution or AOI ground truth. No P1.1 gate closes. Evidence and all 13
solutions: `work/gnss-glsv-jan2021-timeseries-context-20261012.json`.
