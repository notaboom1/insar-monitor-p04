"""Read-only exporter for the existing S1A DESC37 PS-network diagnostics.

The exported arrays remain candidates: the source run leaves integer cycles
unselected and scientific_status=NOT_VALIDATED. This exporter does not unwrap,
refit GNSS, alter source pixels, or create an acceptance policy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any

import numpy as np


SOURCE_FILES = (
    "comparison.json",
    "run-manifest.json",
    "verification.json",
    "ps_network/run_summary.json",
    "ps_network/network_observations.npz",
    "ps_network/candidates.npz",
    "ps_network/response_stability.json",
    "ps_network/branch_feasibility.json",
    "ps_network/joint_spacetime.json",
    "ps_network/lineage.json",
    "ps_network/temporal_response_qa.json",
    "ps_network/direct_short_pairs.npz",
    "atmosphere_gnss/epochs.json",
    "atmosphere_gnss/input_receipts.json",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _resolve_evidence(value: str) -> tuple[str, Path]:
    source_id, separator, raw_path = value.partition("=")
    if not separator or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", source_id):
        raise ValueError("external evidence must be SOURCE_ID=PATH with a lowercase identifier")
    path = Path(raw_path).absolute()
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"external evidence must be a regular non-symlink file: {path}")
    return source_id, path


def export_candidate(*, source_root: Path, external_evidence: list[str], output_dir: Path) -> dict[str, Any]:
    source_root = source_root.absolute()
    required = {relative: source_root / relative for relative in SOURCE_FILES}
    for path in required.values():
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"PS source must be a regular non-symlink file: {path}")
    extras = [_resolve_evidence(item) for item in external_evidence]
    ids = [f"ps_{Path(name).stem.lower().replace('-', '_')}" for name in SOURCE_FILES]
    extra_ids = [item[0] for item in extras]
    if len(set(ids + extra_ids)) != len(ids) + len(extra_ids):
        raise ValueError("source IDs must be unique")
    output_dir = output_dir.absolute()
    if output_dir.exists():
        raise ValueError(f"output directory already exists: {output_dir}")
    output_dir.mkdir(parents=True)
    artifact_dir = output_dir / "source_artifacts"
    artifact_dir.mkdir()
    receipts: dict[str, dict[str, Any]] = {}

    def copy_source(source_id: str, source: Path, suffix: str) -> dict[str, Any]:
        rel = Path("source_artifacts") / f"{source_id}{suffix.lower()}"
        destination = output_dir / rel
        before = _sha256(source)
        shutil.copyfile(source, destination)
        after = _sha256(destination)
        if before != after or source.stat().st_size != destination.stat().st_size:
            raise OSError(f"source changed during read-only export: {source}")
        record = {"source_id": source_id, "path": rel.as_posix(), "bytes": destination.stat().st_size,
                  "sha256": after, "source_path": str(source)}
        receipts[source_id] = record
        return {key: record[key] for key in ("source_id", "path", "bytes", "sha256")}

    artifact_records = []
    source_receipts = {}
    for relative, source in required.items():
        source_id = f"ps_{Path(relative).stem.lower().replace('-', '_')}"
        source_receipts[source_id] = copy_source(source_id, source, source.suffix)
        artifact_records.append({key: source_receipts[source_id][key]
                                 for key in ("source_id", "path", "bytes", "sha256")})
    for source_id, source in extras:
        receipt = copy_source(source_id, source, source.suffix)
        source_receipts[source_id] = receipt
        artifact_records.append({key: receipt[key] for key in ("source_id", "path", "bytes", "sha256")})

    comparison = json.loads((source_root / "comparison.json").read_text(encoding="utf-8"))
    manifest_native = json.loads((source_root / "run-manifest.json").read_text(encoding="utf-8"))
    epochs = json.loads((source_root / "atmosphere_gnss/epochs.json").read_text(encoding="utf-8"))
    network_summary = json.loads((source_root / "ps_network/run_summary.json").read_text(encoding="utf-8"))
    response = json.loads((source_root / "ps_network/response_stability.json").read_text(encoding="utf-8"))
    branch = json.loads((source_root / "ps_network/branch_feasibility.json").read_text(encoding="utf-8"))
    with np.load(source_root / "ps_network/network_observations.npz", allow_pickle=False) as network:
        dates = [str(value) for value in network["dates"]]
        station_points = {}
        for station in ("ZEGV", "STWK"):
            location = response["stations"][station]
            row, col = map(int, location["fixed_rc"])
            selected = np.flatnonzero((network["rc"][:, 0] == row) & (network["rc"][:, 1] == col))
            if len(selected) != 1:
                raise ValueError(f"expected exactly one fixed PS node for {station}")
            index = int(selected[0])
            station_points[station] = {
                "support_id": f"ps_fixed_{station.lower()}_r{row}_c{col}",
                "row": row, "column": col,
                "latitude_deg": float(network["lat"][index]),
                "longitude_deg": float(network["lon"][index]),
                "coherence_min": float(np.min(network["coherence"][:, index])),
                "phase_rad_by_date": [float(value) for value in network["phase_rad"][:, index]],
            }
    if len(dates) != len(comparison["records"]) or dates != comparison["dates"]:
        raise ValueError("PS network dates do not match the scoped comparison date axis")
    if manifest_native.get("reference_date") != comparison.get("reference_date"):
        raise ValueError("PS comparison and processing manifest disagree on reference date")

    if not isinstance(epochs, list) or [item.get("date") for item in epochs] != dates:
        raise ValueError("PS epoch timing evidence does not match the scoped acquisition date axis")
    epochs_by_date = {item["date"]: item for item in epochs}
    records = []
    for item in comparison["records"]:
        sites = epochs_by_date[item["date"]].get("sites", {})
        if set(("ZEGV", "STWK")) - sites.keys():
            raise ValueError(f"missing exact acquisition UTC/look vector for {item['date']}")
        records.append({
            "date_utc_date_only": item["date"],
            "acquisition_time_utc": {station: sites[station]["utc"] for station in ("ZEGV", "STWK")},
            "look_ecef_unit_vector_candidate": {station: sites[station]["look_ecef"] for station in ("ZEGV", "STWK")},
            "platform": item["platform"],
            "relative_orbit": item["relative_orbit"],
            "raw_differential_phase_rad": item["raw_differential_phase_rad"],
            "response_coherence": item["coherence"],
            "candidate_principal_los_mm": item["corrected_principal_LOS_mm"]["neighbor"],
            "candidate_gnss_relative_los_mm": item["GNSS_relative_LOS_mm"],
            "candidate_residual_modulo_mm": item["SAR_minus_GNSS_modulo_mm"]["neighbor"],
            "accepted_integer_cycle": item["accepted_integer_cycle"],
        })

    reason_codes = [
        "QUALITY_POLICY_NOT_FROZEN",
        "CONTROL_COVARIANCE_INCOMPLETE",
        "CONTROL_HOLDOUT_NOT_BLIND",
        "PHASE_BRANCH_UNRESOLVED",
        "PHYSICAL_SUPPORT_ASSOCIATION_UNRESOLVED",
        "FRAME_EPOCH_UNRESOLVED",
        "VALIDITY_MASK_CONTRACT_UNRESOLVED",
        "SAR_COVARIANCE_INCOMPLETE",
        "ATMOSPHERE_UNCERTAINTY_UNBOUNDED",
    ]
    gaps = [
        {"code": "QUALITY_POLICY_NOT_FROZEN", "detail": "No PS-specific protocol with predeclared acceptance thresholds and comparison plan is frozen."},
        {"code": "CONTROL_COVARIANCE_INCOMPLETE", "detail": "GNSS daily/5-minute data exist, but no accepted normalized joint covariance including cross-time, cross-station, temporal alignment and local-tie terms is supplied."},
        {"code": "CONTROL_HOLDOUT_NOT_BLIND", "detail": "These same 19 dates were used in prior SAR/GNSS diagnostics; they remain useful diagnostics but cannot establish a blind acceptance PASS."},
        {"code": "PHASE_BRANCH_UNRESOLVED", "detail": "The PS comparison records accepted_integer_cycle=null; branch feasibility retains multiple integer alternatives and no displacement series is accepted."},
        {"code": "PHYSICAL_SUPPORT_ASSOCIATION_UNRESOLVED", "detail": "Published marker coordinates, catalog apex candidates and LiDAR clouds are present; the station-specific apex catalogue versions disagree and the LiDAR analyses do not identify a unique surveyed SAR phase-center tie."},
        {"code": "FRAME_EPOCH_UNRESOLVED", "detail": "Station and pixel coordinates are present, but the run does not declare a complete coordinate-frame/coordinate-epoch transformation chain for the GNSS ARP-to-apex-to-SAR support."},
        {"code": "VALIDITY_MASK_CONTRACT_UNRESOLVED", "detail": "Finite PS phase/coherence samples exist at fixed nodes; no normalized spatial validity mask with declared NoData semantics and epoch-by-epoch footprint is supplied."},
        {"code": "SAR_COVARIANCE_INCOMPLETE", "detail": "The PS network stores phases/coherence and deterministic feasibility diagnostics, not a full temporal/spatial LOS measurement covariance."},
        {"code": "ATMOSPHERE_UNCERTAINTY_UNBOUNDED", "detail": "ERA5, neighbor and local-TROP corrections produce different candidate series; no externally frozen covariance bounds the residual atmosphere."},
    ]
    sar_candidate = {
        "schema_version": "insar-ps-network-native-candidate/1",
        "status": "INCOMPLETE_BLOCKED_NOT_A_NORMALIZED_SAR_CONTRACT",
        "product_id": "s1a-desc37-iw3-vv-zegv-stwk-ps-network-2025",
        "processor": {"name": "ISCE2", "version": "source run manifest", "branch": "PS"},
        "platform": comparison["platform"], "relative_orbit": comparison["relative_orbit"],
        "swath": comparison["swath"], "polarization": comparison["polarisation"],
        "units_in_candidate_series": "mm",
        "positive_direction": "UNCONFIRMED",
        "coordinate_frame_status": "lat/lon station values and WGS84 ellipsoidal DEM reference are present; station target coordinate epoch and a frozen frame transformation chain are not established in the source run",
        "validity_mask_status": "fixed network-node phase/coherence samples only; no normalized per-pixel validity/support mask contract supplied",
        "phase_and_displacement_units": {"raw_differential_phase": "rad", "candidate_los": "mm", "candidate_gnss_los": "mm"},
        "reference_date_utc_date_only": comparison["reference_date"],
        "target_support_id": station_points["ZEGV"]["support_id"],
        "reference_support_id": station_points["STWK"]["support_id"],
        "spatial_operator": "fixed ZEGV PS response minus fixed STWK PS response; no per-epoch peak tracking",
        "temporal_operator": "each date relative to the fixed 2025-03-20 master; atmosphere corrected by the neighbor candidate",
        "stations": station_points,
        "observations": records,
        "phase_ambiguity_status": "UNRESOLVED",
        "covariance": None,
        "covariance_status": "NOT_SUPPLIED_AS_A_FULL_JOINT_MODEL",
        "scientific_status": "NOT_VALIDATED",
        "evidence_gaps": gaps,
    }
    draft_protocol = {
        "schema_version": "insar-quality-protocol-draft/1",
        "status": "DRAFT_BLOCKED",
        "scope": "S1A DESC37 IW3 VV ZEGV-minus-STWK PS network LOS diagnostic",
        "reason_codes": ["QUALITY_POLICY_NOT_FROZEN"],
        "note": "No synthetic thresholds or acceptance policy are substituted.",
    }
    controls_doc = {
        "export_status": "BLOCKED", "expected_schema": "insar-controls/1",
        "reason_codes": ["CONTROL_COVARIANCE_INCOMPLETE", "CONTROL_HOLDOUT_NOT_BLIND"],
        "available_evidence_source_ids": [source_id for source_id in source_receipts if any(token in source_id for token in ("tenv", "gnss", "coordinate", "lidar", "apex"))],
    }
    comparison_doc = {
        "export_status": "BLOCKED", "expected_schema": "insar-los-comparison/1",
        "reason_codes": reason_codes,
        "diagnostic_only_statistics": comparison["statistics"],
        "accepted_displacement_series": comparison["accepted_displacement_series"],
        "acquisition_times_utc": {row["date_utc_date_only"]: row["acquisition_time_utc"] for row in records},
        "units_sign_masks_frame_physical_support_covariance": {
            "units": "phase rad; candidate LOS and GNSS LOS mm",
            "sign": "UNCONFIRMED; candidate series is diagnostic",
            "masks": "finite fixed-node samples/coherence only; normalized mask contract absent",
            "frame_epoch": "coordinate frame/epoch chain not frozen",
            "physical_support": "GNSS, apex catalogue and LiDAR evidence attached; unique apex-to-PS phase-center tie unresolved",
            "covariance": "full joint SAR/control/cross-epoch covariance absent",
        },
    }
    docs = {"protocol": draft_protocol, "controls": controls_doc, "sar": sar_candidate, "comparison": comparison_doc}
    refs = {}
    for name, document in docs.items():
        path = output_dir / f"{name}.json"
        _write_json(path, document)
        refs[name] = {"path": path.name, "bytes": path.stat().st_size, "sha256": _sha256(path)}
    manifest = {"schema_version": "insar-quality-manifest/1", "documents": refs,
                "artifacts": artifact_records}
    _write_json(output_dir / "manifest.json", manifest)
    _write_json(output_dir / "native_candidate_export.json", {
        "schema_version": "insar-ps-network-native-candidate-export/1",
        "read_only": True,
        "scientific_status": "NOT_VALIDATED",
        "dates": dates,
        "reference_date": comparison["reference_date"],
        "PS_network_summary": network_summary,
        "branch_feasibility_status": branch.get("scientific_status"),
        "source_artifacts": source_receipts,
        "candidate_sar": sar_candidate,
    })
    _write_json(output_dir / "evidence_gap_register.json", {"status": "BLOCKED", "gaps": gaps})
    return sar_candidate


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only exporter for an existing ISCE2-derived PS network")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--external-evidence", action="append", default=[], metavar="SOURCE_ID=PATH")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    export_candidate(source_root=args.source_root, external_evidence=args.external_evidence, output_dir=args.output_dir)
    print(str(args.output_dir.absolute()))


if __name__ == "__main__":
    main()
