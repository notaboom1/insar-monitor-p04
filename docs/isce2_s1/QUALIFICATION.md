# Qualification of an exact processing run

The package no longer needs to treat all future runs as permanently
unqualifiable. `isce2_s1.acceptance` evaluates actual evidence against explicit,
pre-recorded limits. It qualifies only the requested capabilities and exact
output files or HDF5 dataset planes. A successful comparison does not claim
complete ISCE2 compatibility, authenticate the reference producer, establish
independent geodetic accuracy, or approve another run/build.

The result is saved separately as `acceptance.json`. The processing manifest
contains its checksum, the qualified scope and the scoped status. Existing
reference comparison tools and unit tests do not become blanket approvals.

## What is bound

- **Engine:** installed `.py` and native library bytes, Python and numerical
  dependency versions, platform and architecture. RAW decoder dependencies
  `bpack` and `bitstruct` are included. For a frozen host, the actual executable
  and external PYZ archives bind the Python implementation even when `.py`
  files are absent beside the DLL.
- **Inputs:** content hashes and byte counts from the run's actual input
  fingerprint records. Moving input mount paths does not alter content identity.
- **Run:** configuration, processing metadata, engine identity, input identity
  and final output inventory. Attaching a qualification report does not change
  this digest; changing numerical outputs or configuration does.
- **Policy:** a separately supplied JSON file whose checksum was recorded
  before processing. Complete numerical limits and output selectors are
  required. Limits cannot be silently relaxed during evaluation.
- **Evidence:** exact reference files, provenance record and candidate outputs.
  Candidate data must be the actual files in the run's checksum inventory.
  Supplying a new convenient candidate file, a `passed: true` field or a stored
  zero-error metric does not qualify anything.

The source/runtime fingerprint intentionally differs between a developer
checkout, a wheel and a frozen executable when their actual implementation
bytes differ. Evaluate a run with its same installed processor/runtime.

## API workflow

At the start of processing, record:

```python
from isce2_s1.acceptance import engine_fingerprint, prepare_qualification

record["engine_fingerprint"] = engine_fingerprint()
record["qualification_request"] = prepare_qualification(
    "validation/policy.json",
    ["interferogram", "unwrapping"],
)
```

After writing products and the final artifact inventory:

```python
from isce2_s1.acceptance import finalize_qualification

report = finalize_qualification(
    record,
    run_directory,
    policy_path="validation/policy.json",
    evidence_path="validation/evidence.json",
    required_capabilities=["interferogram", "unwrapping"],
    require_windows_execution=True,
    cancelled=cancel_token,
)
# Persist the updated processing manifest using the host's normal atomic writer.
```

An independent oracle will usually be prepared after the run. The run can finish
with an explicit missing-evidence reason, then be evaluated later:

```python
from isce2_s1.acceptance import apply_qualification

report = apply_qualification(
    run_directory,
    policy_path="validation/policy.json",
    evidence_path="validation/evidence.json",
    require_windows_execution=True,
)
```

`apply_qualification` writes `acceptance.json` and updates the completed
`manifest.json`. It cannot retroactively introduce a policy that was absent
from the original request. Unrequested stages and child processing manifests
are not promoted.

## Numerical policy example

The numbers below illustrate the schema. They are **not recommended scientific
tolerances**. A project must choose justified limits before processing and
retain that policy. In particular, raw unwrapped phase comparisons require an
explicit common datum; the evaluator does not remove a phase bias or integer
cycle to make a result pass.

```json
{
  "schema_version": "1.0",
  "kind": "ISCE2_S1_QUALIFICATION_POLICY",
  "policy_id": "project-reviewed-IW2-VV-policy-v1",
  "created_utc": "2026-11-01T00:00:00+00:00",
  "scope": {
    "sensor": "Sentinel-1",
    "product_type": "SLC",
    "mode": "IW",
    "swaths": ["IW2"],
    "polarizations": ["VV"]
  },
  "reference_engine": {
    "name": "ISCE2",
    "revision": "b7702cfbd571681a133ebc5c3b23a10c78d52706"
  },
  "capabilities": {
    "interferogram": {
      "quantity": "complex",
      "processing_stage": "flattened_interferogram",
      "artifact_patterns": ["bursts/*/pairs/*/products/wrapped.npy"],
      "limits": {
        "min_compared_samples": 10000,
        "min_overlap_fraction": 0.98,
        "max_invalid_fraction": 0.0,
        "max_extra_support_fraction": 0.01,
        "max_phase_rmse_rad": 0.03,
        "max_abs_phase_bias_rad": 0.01,
        "min_complex_correlation": 0.99,
        "max_relative_amplitude_rmse": 0.05
      }
    },
    "unwrapping": {
      "quantity": "radians",
      "processing_stage": "unwrapped_phase_on_declared_datum",
      "phase_or_displacement_datum": "project-fixed-reference-pixel-and-component-datums-v1",
      "hdf5_datasets": [
        {
          "artifact_pattern": "bursts/*/inputs/ifgramStack.h5",
          "dataset": "unwrapPhase",
          "indices": "all"
        }
      ],
      "limits": {
        "min_compared_samples": 10000,
        "min_overlap_fraction": 0.98,
        "max_invalid_fraction": 0.0,
        "max_extra_support_fraction": 0.01,
        "max_rmse": 0.03,
        "max_abs_bias": 0.01,
        "max_error": 0.10
      }
    }
  },
  "windows_required_tests": [
    "tests.test_icu.ICUNativeTests.test_residue_dipole_is_unwrapped_with_explicit_cuts"
  ]
}
```

Replace artifact patterns with paths actually inventoried by the chosen
pair/stack/scene API. A pattern matching no output fails. Every matched `.npy`
output needs one reference comparison. For `indices: "all"`, every first-axis
plane of the actual HDF5 dataset needs one comparison. An explicit index list
can qualify a declared subset; the reported scope then lists only those planes.
Leaving `indices` out compares the entire 2D dataset, or a 3D ECEF coordinate
array for a geometry gate. It does not implicitly compare every stack pair.

This example deliberately requests two capabilities. The complete processing
wrappers request every stage they actually produce, so a policy supplied to a
pair, stack, scene or RAW wrapper must include gates for its complete recorded
`required_capabilities` list. Use the lower-level API for an explicitly narrower
comparison scope. A subset report does not qualify the omitted stages.

### Capability and quantity names

| Capability | Permitted quantity |
|---|---|
| `geometry` | `ecef_metres` |
| `coregistration`, `interferogram`, `raw_focusing` | `complex` |
| `internal_calibration_gain`, `internal_calibration_replica` | `complex` |
| `internal_calibration_delay` | `seconds` |
| `antenna_illumination` | `mask` |
| `radiometry` | `linear_power` |
| `coherence` | `coherence` |
| `unwrapping`, `temporal_closure` | `radians` |
| `terrain_visibility` | `mask` |
| `atmosphere` | `radians` or `metres` |
| `mosaic` | `complex` or `radians` |
| `los_displacement` | `metres` |

All gates require sample count, common-support fraction, invalid-sample fraction
and extra-support fraction limits. Complex gates additionally require raw
phase RMSE, absolute circular bias, normalized complex correlation and relative
amplitude RMSE limits. ECEF gates require coordinate-error RMSE and maximum
error, in metres. Scalar gates require RMSE, absolute bias and maximum error in
their declared units. A binary visibility-mask gate requires mismatch fraction.
No default numerical pass threshold is supplied.

RAW focusing uses `product_type: "RAW"`, `mode: "RAW_PULSES"`, an explicit
`platforms` list and a `selection` object that must match the run's instrument
selection. It does not guess an IW label from an instrument swath number.
Reference engines can be `ISCE2`, `ISCE3` or `ESA_IPF` with an explicitly recorded
revision. ISCE2 must use the audited commit above. Other reference producers
retain the same declared-authenticity limitation.

Version0.3 automatically adds the internal-calibration, antenna and radiometry
capabilities when those stages are requested. Gain/delay arrays use shape
`(pulses,1)`; each measured replica is saved as `(1,samples)` under
`calibration_replicas/` with its own mask, input provenance and digest. A replica
gate can select `calibration_replicas/replica_[0-9][0-9][0-9][0-9][0-9].npy`
without accidentally selecting the validity arrays. Antenna support is
`antenna_valid.npy`; calibrated powers are `beta0.npy`, `sigma0.npy`,
`gamma0.npy` with `radiometry_valid.npy`. Point-target `rcs.npy` has its own
`rcs_valid.npy`. Select every intended power product explicitly in the policy.
Physical calibration alone does not bypass these evidence checks.

## Evidence schema

Use `run_fingerprint(record)` and `input_fingerprint(record)` to obtain the
binding digests. File digests must be actual SHA-256 values; placeholders below
must be replaced. References must already exist, produced by the documented
independent processing workflow. The evaluator never creates an oracle.

```json
{
  "schema_version": "1.0",
  "kind": "ISCE2_S1_QUALIFICATION_EVIDENCE",
  "data_kind": "real_scene",
  "created_utc": "actual timestamp after processing",
  "run_sha256": "actual run_fingerprint(record)",
  "engine_sha256": "actual record.engine_fingerprint.sha256",
  "input_sha256": "actual input_fingerprint(record)",
  "policy_sha256": "actual policy-file SHA-256",
  "reference_engine": {
    "name": "ISCE2",
    "revision": "b7702cfbd571681a133ebc5c3b23a10c78d52706"
  },
  "reference_provenance": {
    "path": "reference/provenance.json",
    "sha256": "actual SHA-256"
  },
  "comparisons": [
    {
      "capability": "unwrapping",
      "quantity": "radians",
      "processing_stage": "unwrapped_phase_on_declared_datum",
      "phase_or_displacement_datum": "project-fixed-reference-pixel-and-component-datums-v1",
      "grid_id": "actual-common-radar-grid-ID",
      "reference": {
        "path": "reference/ifgramStack.h5",
        "sha256": "actual SHA-256",
        "dataset": "unwrapPhase",
        "index": 0
      },
      "reference_mask": {
        "path": "reference/ifgramStack.h5",
        "sha256": "actual SHA-256",
        "dataset": "connectComponent",
        "index": 0
      },
      "candidate": {
        "run_artifact": "bursts/burst_0001/inputs/ifgramStack.h5",
        "sha256": "actual inventoried SHA-256",
        "dataset": "unwrapPhase",
        "index": 0
      },
      "candidate_mask": {
        "run_artifact": "bursts/burst_0001/inputs/ifgramStack.h5",
        "sha256": "actual inventoried SHA-256",
        "dataset": "connectComponent",
        "index": 0
      }
    }
  ],
  "windows_execution": {
    "path": "windows/receipt.json",
    "sha256": "actual execution receipt SHA-256"
  }
}
```

The example shows one HDF5 plane only. A real `indices: "all"` policy requires
one such case for every plane, plus cases for all other requested capabilities.
For NPY, omit `dataset` and `index`. `reference_mask` and `candidate_mask` may be
Boolean masks or unsigned component labels; positive labels mean support.

The hash-bound `reference/provenance.json` must record `reference_engine`,
`input_sha256`, `data_kind: "real_scene"`, a nonempty `producer`, and the actual
`command_or_workflow`. Preserve input hashes, configurations and original
processing logs as part of the independent reference record. Matching declared
grid/stage/datum and file hashes checks consistency; it does not prove who ran
the reference or independently establish that its declared provenance is true.

HDF5 external links, soft links, virtual datasets and external raw storage are
rejected because the HDF5 file's own hash would not bind their external data.
Arrays are read in chunks of at most 256 rows, reduced further for wide radar
rasters using a conservative 64 MiB temporary-memory estimate. A single row
exceeding that bound is rejected before reading. HDF5/memmap handles close on
success, failure and cancellation. A large stack file is checksummed once per
evaluation, with file-change checks, while every selected plane is compared.

## Native Windows execution is a separate gate

Run the tests on native Windows using the same installed/frozen build, retain
JUnit output, then collect actual native probe data:

```python
from isce2_s1.acceptance import record_windows_execution

receipt_path = record_windows_execution(
    "validation/windows",
    "validation/windows-tests.xml",
)
```

The collector refuses to manufacture Windows execution evidence on Linux or
macOS. On Windows, it loads the packaged DLL, executes native Hermite, Doppler
sinc, ICU, RAW Huffman decoding and RAW backprojection probes, saves the actual
output arrays, captures a structured log,
and binds the loaded DLL bytes and JUnit file. The evaluator verifies PE AMD64
exports, engine identity, log/file hashes, executed policy-required JUnit cases
and independently recomputes the analytic probe errors. Failed test cases and
skipped required tests block the gate. Optional unrelated skipped cases do not
stand in for executed policy-required tests.

The RAW probes decode the complete signed BRC0 codebook and refocus three
constant range lines with a known propagation phase. Their expected symbols,
consumed bit count, complex amplitude/phase and pulse count are recomputed from
the persisted arrays. These small analytic identities establish that the RAW
native entry points execute and satisfy those numerical contracts. They do not
establish real-packet timing, antenna illumination, radiometric accuracy or
real-scene focusing quality. Those claims require independent reference
products and the corresponding pre-recorded capability gates.

A cross-compilation report, PE inspection or `passed: true` JSON cannot satisfy
this gate. Persisted logs are hash-verified evidence, not signed remote platform
attestation; reference and execution authenticity remain explicitly declared.
The repository's unit tests include a clearly simulated receipt contract test
using actual PE bytes and synthetic numeric data. That test is not an actual
Windows execution report and must not be redistributed as one.

Setting `require_windows_execution=False` permits a scoped numerical result for
the actual non-Windows run/build. Its output explicitly records that native
Windows execution is not qualified. This cannot establish Windows support.

## Reading the result safely

`scientific_acceptance: true` in this module means the exact declared
reference-comparison scope and any requested Windows gate satisfied their
predefined criteria. Always consume `qualified_scope`, `capabilities`, engine/
run digests and `windows_execution` together with that status. Do not wire the
Boolean alone into a host gate that promises a complete workflow, every sensor,
independent geodetic validation or all ISCE2 behavior.

Missing evidence, unsupported scope, changed policy/code/inputs/outputs,
incomplete stack coverage, numerical limit failures and absent Windows
execution produce concrete reason codes. Synthetic test evidence is rejected
for real-scene qualification regardless of its numerical quality. A report
never sets `full_isce2_equivalence` or
`physical_accuracy_independently_established` to true.
