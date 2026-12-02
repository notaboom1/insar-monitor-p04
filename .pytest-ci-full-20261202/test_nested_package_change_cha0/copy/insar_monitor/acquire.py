"""Explicit local CLI acquisition through ASF's burst2safe, never through arbitrary shell text."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .planning import canonical_hash

_GRANULE = re.compile(r"S1_\d+_IW[123]_\d{8}T\d{6}_(VV|VH|HH|HV)_[A-Fa-f0-9]{4}-BURST")


def burst2safe_command(granule_ids: list[str], output_dir: Path) -> list[str]:
    if not granule_ids or len(set(granule_ids)) != len(granule_ids):
        raise ValueError("Need a non-empty unique burst granule list")
    if not all(_GRANULE.fullmatch(g) for g in granule_ids):
        raise ValueError("Invalid Sentinel-1 IW burst granule ID")
    return ["burst2safe", *granule_ids, "--output-dir", str(output_dir.resolve())]


def acquire_epoch(plan: dict[str, Any], stack_index: int, epoch_index: int, output: Path) -> dict[str, Any]:
    expected = plan.get("manifest_hash")
    body = {k: v for k, v in plan.items() if k != "manifest_hash"}
    if not expected or canonical_hash(body) != expected:
        raise ValueError("Plan integrity check failed")
    if plan.get("schema_version") == "0.2" and plan.get("subset_status") != "PREPARED_METADATA_ONLY":
        raise ValueError("Subset preparation is blocked; no download is allowed")
    if plan.get("kind") != "acquisition_plan_not_deformation":
        raise ValueError("Not an acquisition plan")
    raise RuntimeError(
        'Legacy unbounded epoch download is disabled. Use preflight-burst and download-burst '
        'to receive ONE bounded ASF SAFE ZIP. This is not a complete acquisition/stack.'
    )
