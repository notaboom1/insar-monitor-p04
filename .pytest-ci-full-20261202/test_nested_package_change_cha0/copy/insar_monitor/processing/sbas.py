"""Fail-closed SBAS network preparation for a native ISCE2 stack.

Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B4.
Scope: Реальні baselines/IFG/coherence/filtering/unwrap, graph/component/closure QA і MintPy; наявний network.py лишається graph primitive.

This module screens measured temporal/perpendicular baselines and verifies the
accepted graph against actual unwrapped IFG products. It does not calculate
baselines, coherence, closure phase, or deformation itself.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

from ..network import plan_sbas_network
from .isce2 import verify_stack_outputs

IMPLEMENTED = True
TODO_ID = "P1.4"


class SBASAdapterError(ValueError):
    """Stable fail-closed error from SBAS network preparation."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def prepare_sbas_network(stack_root: Path, acquisitions: list[dict[str, Any]],
                         pair_baselines: list[dict[str, Any]], *,
                         max_temporal_days: float = 48,
                         max_perpendicular_m: float = 150,
                         coregistration: str = "NESD") -> dict[str, Any]:
    """Create an SBAS graph report bound to existing ISCE2 unwrapped products.

    Inputs must supply measured baselines for each IFG pair. Candidate limits are
    explicit policy values, not guaranteed scientific suitability thresholds.
    """
    root = Path(stack_root).resolve(strict=True)
    try:
        output_check = verify_stack_outputs(root, workflow="interferogram", coregistration=coregistration)
    except (OSError, ValueError) as exc:
        raise SBASAdapterError("ISCE2_OUTPUTS_NOT_READY", str(exc)) from exc
    if len(acquisitions) < 3:
        raise SBASAdapterError("STACK_TOO_SMALL", "SBAS needs at least three acquisition dates")
    try:
        dates = [datetime.fromisoformat(str(item["date"]).replace("Z", "+00:00")) for item in acquisitions]
        identifiers = [str(item["acquisition_id"]) for item in acquisitions]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("duplicate acquisition_id")
        if any(not item.tzinfo or item.utcoffset() is None for item in dates):
            raise ValueError("dates must be timezone-aware")
        ordered = sorted(zip(dates, identifiers), key=lambda item: item[0])
        if [item[0] for item in ordered] != dates:
            raise ValueError("acquisitions must be sorted by date")
        date_to_index = {date.date().isoformat(): i for i, date in enumerate(dates)}
        baseline_edges = []
        pair_labels = set()
        for item in pair_baselines:
            date1 = str(item["date1"])
            date2 = str(item["date2"])
            if date1 not in date_to_index or date2 not in date_to_index or date1 >= date2:
                raise ValueError("baseline pair dates must reference ordered acquisition dates")
            label = f"{date1.replace('-', '')}_{date2.replace('-', '')}"
            if label in pair_labels:
                raise ValueError("duplicate baseline pair")
            pair_labels.add(label)
            baseline_edges.append((date_to_index[date1], date_to_index[date2], float(item["perpendicular_m"])))
        if pair_labels != {p.name for p in (root / "merged" / "interferograms").iterdir() if p.is_dir()}:
            raise ValueError("measured-baseline pair set must match the actual IFG output pair set exactly")
        graph = plan_sbas_network(dates, baseline_edges,
                                  max_days=max_temporal_days,
                                  max_perpendicular_m=max_perpendicular_m)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise SBASAdapterError("SBAS_GRAPH_INPUT_INVALID", str(exc)) from exc
    accepted_pairs = {f"{dates[e['i']].date():%Y%m%d}_{dates[e['j']].date():%Y%m%d}" for e in graph["edges"]}
    if accepted_pairs != pair_labels:
        raise SBASAdapterError("SBAS_PAIR_POLICY_MISMATCH", "all supplied IFGs must be within the declared small-baseline limits")
    if not graph["connected"] or graph["cycle_count"] < 1 or any(d == 0 for d in graph["degree"]):
        raise SBASAdapterError("SBAS_GRAPH_NOT_ACCEPTED", "network must be connected and contain at least one independent cycle")
    body = {
        "schema_version": "1.0",
        "kind": "SBAS_NETWORK_PREFLIGHT_NOT_PROCESSED",
        "status": "SBAS_GRAPH_READY_FOR_MINTPY",
        "stack_root": str(root),
        "acquisitions": [{"acquisition_id": identifier, "date": date.isoformat()} for date, identifier in zip(dates, identifiers)],
        "max_temporal_days": max_temporal_days,
        "max_perpendicular_m": max_perpendicular_m,
        "network": graph,
        "isce2_outputs": output_check,
        "processing_executed": False,
        "scientific_readiness": "NOT_VALIDATED",
        "warnings": ["Graph connectivity/cycles do not establish per-pixel coherence, closure quality or deformation accuracy."] + graph["warnings"],
    }
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    body["network_report_id"] = hashlib.sha256(canonical).hexdigest()
    return body
