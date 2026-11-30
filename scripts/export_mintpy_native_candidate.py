"""Read-only diagnostic exporter for one existing MintPy timeseries product.

The output is explicitly a candidate export, not a validated
``insar-relative-los/1`` document: this product lacks a full SAR covariance
and the independent tie/phase/policy evidence required by that contract.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
from typing import Any

import h5py
import numpy as np


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _write_json(path: Path, document: Any) -> None:
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def export_candidate(
    *, timeseries: Path, geometry: Path, temporal_mask: Path, conncomp_mask: Path,
    velocity: Path, engine_receipt: Path, diagnostic_summary: Path,
    input_manifest: Path, template: Path, quality_protocol: Path, output_dir: Path,
    geodetic_evidence_inventory: Path | None = None,
) -> dict[str, Any]:
    inputs = {
        "mintpy_timeseries": timeseries,
        "geometry": geometry,
        "temporal_coherence_mask": temporal_mask,
        "connected_component_mask": conncomp_mask,
        "velocity_with_uncertainty_products": velocity,
        "mintpy_execution_receipt": engine_receipt,
        "prior_product_diagnostic": diagnostic_summary,
        "native_input_manifest": input_manifest,
        "mintpy_template": template,
        "draft_science_protocol": quality_protocol,
    }
    inventory_document = None
    if geodetic_evidence_inventory is not None:
        inputs["geodetic_evidence_inventory"] = geodetic_evidence_inventory
        inventory_document = json.loads(geodetic_evidence_inventory.read_text(encoding="utf-8"))
        if inventory_document.get("schema_version") != "insar-existing-geodetic-evidence-inventory/1":
            raise ValueError("geodetic evidence inventory has an unsupported schema_version")
    for path in inputs.values():
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"source must be a regular non-symlink file: {path}")
    output_dir = output_dir.absolute()
    if output_dir.exists():
        raise ValueError(f"output directory already exists: {output_dir}")
    if any(output_dir == p.absolute() or p.absolute() in output_dir.parents for p in inputs.values()):
        raise ValueError("output directory cannot be a source file or its ancestor")
    output_dir.mkdir(parents=True)
    copied_root = output_dir / "source_artifacts"
    copied_root.mkdir()
    artifact_records = []
    source_receipts = {}
    for source_id, source in inputs.items():
        digest = _sha256(source)
        relative = Path("source_artifacts") / f"{source_id}{source.suffix.lower()}"
        destination = output_dir / relative
        shutil.copyfile(source, destination)
        copied_digest = _sha256(destination)
        if digest != copied_digest or source.stat().st_size != destination.stat().st_size:
            raise OSError(f"source changed during export: {source}")
        record = {"source_id": source_id, "path": relative.as_posix(), "bytes": destination.stat().st_size,
                  "sha256": copied_digest, "source_path": str(source.absolute())}
        artifact_records.append({key: record[key] for key in ("source_id", "path", "bytes", "sha256")})
        source_receipts[source_id] = record

    diagnostic = json.loads(diagnostic_summary.read_text(encoding="utf-8"))
    with h5py.File(timeseries, "r") as ts_file, h5py.File(geometry, "r") as geom_file, \
            h5py.File(temporal_mask, "r") as temp_file, h5py.File(conncomp_mask, "r") as cc_file:
        if set(("date", "timeseries")) - set(ts_file.keys()):
            raise ValueError("timeseries HDF5 must contain date and timeseries datasets")
        attrs = {str(k): _json_value(v) for k, v in ts_file.attrs.items()}
        dates = [item.decode("ascii") if isinstance(item, bytes) else str(item) for item in ts_file["date"][:]]
        data = ts_file["timeseries"]
        if data.ndim != 3 or data.shape[0] != len(dates):
            raise ValueError("timeseries dimensions and date axis disagree")
        if attrs.get("UNIT") != "m":
            raise ValueError(f"unsupported native timeseries unit: {attrs.get('UNIT')!r}")
        if len(set(dates)) != len(dates) or any(len(date) != 8 or not date.isdigit() for date in dates):
            raise ValueError("acquisition date axis is not unique YYYYMMDD values")
        target_rc = diagnostic["target"]["roi_row_col_zero_based"]
        reference_rc = diagnostic["roof_reference"]["roi_row_col_zero_based"]
        ty, tx = map(int, target_rc)
        ry, rx = map(int, reference_rc)
        ref_attrs = (int(attrs["REF_Y"]), int(attrs["REF_X"]))
        if (ry, rx) != ref_attrs:
            raise ValueError("diagnostic reference pixel does not equal native REF_X/REF_Y")
        if not (0 <= ty < data.shape[1] and 0 <= tx < data.shape[2]):
            raise ValueError("diagnostic target pixel is outside the timeseries grid")
        start_date, end_date = dates[0], dates[-1]
        start_i, end_i = dates.index(start_date), dates.index(end_date)
        target_values = np.asarray([data[start_i, ty, tx], data[end_i, ty, tx]], dtype=np.float64)
        reference_values = np.asarray([data[start_i, ry, rx], data[end_i, ry, rx]], dtype=np.float64)
        target_mask = np.asarray(temp_file["mask"][ty, tx], dtype=bool) and np.asarray(cc_file["mask"][ty, tx], dtype=bool)
        reference_mask = np.asarray(temp_file["mask"][ry, rx], dtype=bool) and np.asarray(cc_file["mask"][ry, rx], dtype=bool)
        target_latlon = {
            "latitude_deg": float(geom_file["latitude"][ty, tx]),
            "longitude_deg": float(geom_file["longitude"][ty, tx]),
        }
        reference_latlon = {
            "latitude_deg": float(geom_file["latitude"][ry, rx]),
            "longitude_deg": float(geom_file["longitude"][ry, rx]),
        }
        contrast_m = float((target_values[1] - target_values[0]) - (reference_values[1] - reference_values[0]))
        finite_support = bool(np.isfinite(target_values).all() and np.isfinite(reference_values).all())
        hdf5_dataset_inventory = {
            name: {"shape": list(ts_file[name].shape), "dtype": str(ts_file[name].dtype),
                   "attrs": {str(k): _json_value(v) for k, v in ts_file[name].attrs.items()}}
            for name in ts_file.keys() if isinstance(ts_file[name], h5py.Dataset)
        }
        geometry_datasets = {
            name: {"shape": list(geom_file[name].shape), "dtype": str(geom_file[name].dtype)}
            for name in geom_file.keys() if isinstance(geom_file[name], h5py.Dataset)
        }

    control_gap = (
        {"code": "CONTROL_EVIDENCE_NOT_PRODUCT_ALIGNED", "detail":
         "Historical ZEGV/CBW1 LOS controls end before this product. STWK/ZEGV IGS20 series overlap most/all scene dates, and CBW1/DLF RINEX overlap 16/17, but these are not a normalized independent control bundle for the selected SAR target/reference supports with an admissible joint covariance."}
        if geodetic_evidence_inventory is not None else
        {"code": "CONTROL_BUNDLE_MISSING", "detail":
         "No eligible independent GNSS_ENU validation bundle with full covariance was provided."}
    )
    gaps = [
        {"code": "QUALITY_POLICY_NOT_FROZEN", "detail": "The only available protocol is DRAFT_BLOCKED and numeric thresholds are null."},
        control_gap,
        {"code": "PHASE_BRANCH_UNRESOLVED", "detail": "Native phase-to-displacement sign and date-potential cycle ambiguity are not uniquely resolved for physical validation."},
        {"code": "REFERENCE_MOVEMENT_UNVERIFIED", "detail": "MintPy single-pixel reference is a LiDAR-supported roof candidate; static roof geometry and prior internal consistency tests do not establish roof motion or stability over this acquisition interval."},
        {"code": "SAR_COVARIANCE_MISSING", "detail": "Native timeseries.h5 has no full temporal/spatial LOS covariance; velocityStd is not a substitute."},
        {"code": "PHYSICAL_SUPPORT_UNTIED", "detail": "CBW1 station logs document mechanical GNSS-antenna/reflector coupling, and the target is near the requested CBW1 coordinate; a measured ARP-to-apex vector and exact reflector-to-pixel tie are absent. The reference roof has no repeat motion survey."},
        *([] if inventory_document and inventory_document.get("sar_acquisitions") else [
            {"code": "ACQUISITION_INSTANTS_UNAVAILABLE", "detail": "HDF5 date dataset stores YYYYMMDD only; no linked SAFE provenance with exact acquisition instants was supplied."}
        ]),
        {"code": "COORDINATE_FRAME_EPOCH_UNDECLARED", "detail": "HDF5 radar geolocation has latitude/longitude arrays but no declared geodetic frame and coordinate epoch."},
    ]
    sar_candidate = {
        "schema_version": "insar-relative-los/1",
        "contract_status": "INCOMPLETE_BLOCKED",
        "product_id": attrs.get("PROJECT_NAME", "unknown"),
        "claim": "RELATIVE_LOS_DISPLACEMENT_CHANGE",
        "units": "m",
        "native_units": attrs.get("UNIT"),
        "positive_direction": "UNCONFIRMED",
        "frame_id": None,
        "coordinate_epoch_utc": None,
        "interval_start_utc": start_date,
        "interval_end_utc": end_date,
        "mintpy_time_series_reference_date_utc": (
            f"{attrs['REF_DATE'][:4]}-{attrs['REF_DATE'][4:6]}-{attrs['REF_DATE'][6:8]}"
            if isinstance(attrs.get("REF_DATE"), str) and len(attrs["REF_DATE"]) == 8 and attrs["REF_DATE"].isdigit()
            else None
        ),
        "acquisition_time_resolution": "DATE_ONLY_WITH_LINKED_SAFE_PROVENANCE" if inventory_document and inventory_document.get("sar_acquisitions") else "DATE_ONLY",
        "acquisition_provenance": inventory_document.get("sar_acquisitions") if inventory_document else None,
        "reference_id": f"mintpy-pixel-y{ry}-x{rx}",
        "reference_operator": "(target(end)-target(start)) - (reference(end)-reference(start)); exact single-pixel native reference",
        "reference_stability": "UNVERIFIED",
        "target_support": {"support_id": f"radar-pixel-y{ty}-x{tx}", "row": ty, "column": tx, **target_latlon},
        "reference_support": {"support_id": f"radar-pixel-y{ry}-x{rx}", "row": ry, "column": rx, **reference_latlon},
        "mask_status": {"target_common_support": bool(target_mask), "reference_common_support": bool(reference_mask),
                        "target_endpoint_values_finite": finite_support},
        "candidate_value_m": contrast_m if finite_support else None,
        "covariance_m2": None,
        "covariance_status": "NOT_PRESENT_FOR_FULL_TEMPORAL_CONTRAST",
        "processor": {"name": "MintPy", "version": "1.6.4", "branch": "SBAS"},
        "native_metadata": {k: attrs.get(k) for k in ("PROCESSOR", "PLATFORM", "ORBIT_DIRECTION", "relative_orbit", "swathNumber", "POLARIZATION", "WAVELENGTH", "REF_DATE", "REF_X", "REF_Y", "HEADING", "CENTER_INCIDENCE_ANGLE")},
        "dates_utc_date_only": dates,
        "phase_ambiguity_status": "UNRESOLVED",
        "blockers": gaps,
    }
    export = {
        "schema_version": "insar-mintpy-native-candidate-export/1",
        "status": "BLOCKED_NOT_A_VALIDATED_NORMALIZED_CONTRACT",
        "read_only": True,
        "native_product_sha256": source_receipts["mintpy_timeseries"]["sha256"],
        "native_product_bytes": source_receipts["mintpy_timeseries"]["bytes"],
        "hdf5": {"root_attrs": attrs, "datasets": hdf5_dataset_inventory},
        "geometry": {"datasets": geometry_datasets, "coordinate_interpretation": "MintPy geometry latitude/longitude arrays; formal frame/epoch not declared in source HDF5"},
        "acquisition_dates": dates,
        "candidate_sar": sar_candidate,
        "source_artifacts": source_receipts,
        "evidence_gaps": gaps,
    }
    _write_json(output_dir / "native_candidate_export.json", export)
    _write_json(output_dir / "evidence_gap_register.json", {"status": "BLOCKED", "gaps": gaps})

    # Supply only genuine source evidence. The existing protocol is explicitly a
    # draft and is passed unchanged so validate-science fails closed on its schema.
    controls_document = {"export_status": "BLOCKED", "expected_schema": "insar-controls/1",
                         "reason_codes": [control_gap["code"]]}
    if geodetic_evidence_inventory is not None:
        controls_document["evidence_inventory_source_id"] = "geodetic_evidence_inventory"
    documents = {
        "protocol": json.loads(quality_protocol.read_text(encoding="utf-8")),
        "controls": controls_document,
        "sar": sar_candidate,
        "comparison": {"export_status": "BLOCKED", "expected_schema": "insar-los-comparison/1", "reason_codes": ["PHYSICAL_SUPPORT_UNTIED", "SAR_COVARIANCE_MISSING"]},
    }
    refs = {}
    for name, document in documents.items():
        path = output_dir / f"{name}.json"
        _write_json(path, document)
        refs[name] = {"path": path.name, "bytes": path.stat().st_size, "sha256": _sha256(path)}
    manifest = {"schema_version": "insar-quality-manifest/1", "documents": refs, "artifacts": artifact_records}
    _write_json(output_dir / "manifest.json", manifest)
    return export


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only MintPy HDF5 candidate exporter; fails closed on missing scientific evidence")
    for name in ("timeseries", "geometry", "temporal-mask", "conncomp-mask", "velocity", "engine-receipt",
                 "diagnostic-summary", "input-manifest", "template", "quality-protocol", "output-dir"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--geodetic-evidence-inventory", type=Path)
    args = parser.parse_args()
    export_candidate(
        timeseries=args.timeseries, geometry=args.geometry, temporal_mask=args.temporal_mask,
        conncomp_mask=args.conncomp_mask, velocity=args.velocity, engine_receipt=args.engine_receipt,
        diagnostic_summary=args.diagnostic_summary, input_manifest=args.input_manifest,
        template=args.template, quality_protocol=args.quality_protocol, output_dir=args.output_dir,
        geodetic_evidence_inventory=args.geodetic_evidence_inventory,
    )
    print(str(args.output_dir.absolute()))


if __name__ == "__main__":
    main()
