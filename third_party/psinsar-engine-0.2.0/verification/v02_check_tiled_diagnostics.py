"""Verify serialized mosaic diagnostics against their actual chosen tile rows.

No phase arrays or pointwise diagnostic values are written to the report.
Usage: python verification/v02_check_tiled_diagnostics.py \
    --output /private/completed_tiled_run --report verification/diagnostics.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import h5py
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    report = {"schema": "psinsar.tiled_diagnostic_fidelity/1", "status": "STARTED",
              "validation_scope": "exact serialized chosen-source diagnostic retention, not physical accuracy"}
    try:
        with h5py.File(args.output / "result.h5", "r") as mosaic:
            metadata = json.loads(mosaic.attrs["manifest_json"])
            point_ids = mosaic["point_ids"][...]
            source = mosaic["source_tile_index"][...]
            pairs = mosaic["source_temporal_link_pairs"][...]
            fields = sorted(key for key in mosaic if key.startswith("source_temporal_consensus_"))
            if not fields:
                raise ValueError("No source temporal consensus diagnostics are present")
            if np.any(source < 0) or np.any(source >= metadata["tiling"]["tile_count"]):
                raise ValueError("Invalid source tile indexes")
            checked = 0
            for tile_index in np.unique(source):
                positions = np.flatnonzero(source == tile_index)
                path = args.output / "tiles" / f"tile_{int(tile_index):05d}" / "result.h5"
                with h5py.File(path, "r") as tile:
                    original_ids = tile["point_ids"][...]
                    order = np.argsort(original_ids)
                    location = np.searchsorted(original_ids[order], point_ids[positions])
                    if (np.any(location >= len(original_ids))
                            or not np.array_equal(original_ids[order[location]], point_ids[positions])):
                        raise ValueError("Mosaic point ID is absent from its recorded source tile")
                    rows = order[location]
                    if not np.array_equal(pairs, tile["temporal_link_pairs"][...]):
                        raise ValueError("Serialized temporal-link axes disagree")
                    for key in fields:
                        original_key = key.removeprefix("source_")
                        actual = mosaic[key][positions]
                        expected = tile[original_key][...][rows]
                        if (actual.dtype != expected.dtype or actual.shape != expected.shape
                                or not np.array_equal(actual, expected, equal_nan=True)):
                            raise ValueError(f"Chosen-source diagnostic mismatch: {key}, tile {tile_index}")
                        checked += actual.size
            report.update(status="PASSED", engine_sha256=metadata["engine_sha256"],
                points=len(point_ids), epochs=len(mosaic["dates"]), temporal_links=len(pairs),
                rejected_link_mask_shape=list(mosaic["source_temporal_consensus_rejected_link_mask"].shape),
                checked_fields=fields, checked_scalar_values=int(checked),
                checks="original point ID join, exact dtype/shape/value equality including NaN, identical Kx2 link axis")
    except Exception as exc:
        report.update(status="FAILED", error_type=type(exc).__name__, error=str(exc))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
