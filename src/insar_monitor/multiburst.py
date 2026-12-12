"""Prepare a strict, explicit burst2safe request for one ASF acquisition epoch.

This module does not execute the command or download data. The request is built
only from an integrity-checked, prepared subset plan and always names every
burst in the selected epoch. The upstream tool remains responsible for its
documented SAFE assembly and contiguity checks.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import math
from shapely.geometry import shape
from shapely.ops import unary_union
from .aoi import parse_aoi, buffered_aoi, coverage_fraction
import re
from typing import Any

from .ingestion import select_burst
from .models import Scene
from .planning import canonical_hash


IMPLEMENTED = True
CAPABILITY_STATUS = "PARTIAL"
TODO_ID = "P1.1"

_GRANULE = re.compile(
    r"S1_(?P<burst>\d+)_(?P<swath>IW[123])_(?P<time>\d{8}T\d{6})_"
    r"(?P<pol>VV|VH|HH|HV)_(?P<checksum>[A-Fa-f0-9]{4})-BURST"
)
_FULL_BURST = re.compile(r"(?P<orbit>\d{3})_(?P<burst>\d+)_(?P<swath>IW[123])")


class MultiBurstPlanError(ValueError):
    """The selected epoch is not a safe explicit burst2safe input."""


@dataclass(frozen=True)
class MultiBurstRequest:
    """Reviewable command description; credentials and execution are excluded."""

    stack_index: int
    epoch_index: int
    stack_key: str
    acquisition_id: str
    direction: str
    relative_orbit: int
    absolute_orbit: int
    platform: str
    subswath: str
    polarization: str
    granule_ids: tuple[str, ...]
    parent_slc_ids: tuple[str, ...]
    catalogued_burst_bytes: int
    catalogue_footprint_coverage: dict[str, float]
    argv: tuple[str, ...]
    scientific_readiness: str = "NOT_VALIDATED"
    limitations: tuple[str, ...] = (
        "No download or SAFE assembly was performed.",
        "burst2safe must independently confirm burst contiguity and assemble the SAFE.",
        "SAFE assembly does not validate phase overlap, ESD, coregistration or InSAR suitability.",
    )

    def model_dump(self) -> dict[str, Any]:
        return {
            "status": "MULTIBURST_REQUEST_PREPARED_NOT_EXECUTED",
            "provider": "ASF",
            "stack_index": self.stack_index,
            "epoch_index": self.epoch_index,
            "stack_key": self.stack_key,
            "acquisition_id": self.acquisition_id,
            "direction": self.direction,
            "relative_orbit": self.relative_orbit,
            "absolute_orbit": self.absolute_orbit,
            "platform": self.platform,
            "subswath": self.subswath,
            "polarization": self.polarization,
            "granule_ids": list(self.granule_ids),
            "parent_slc_ids": list(self.parent_slc_ids),
            "catalogued_burst_bytes": self.catalogued_burst_bytes,
            "catalogue_footprint_coverage": self.catalogue_footprint_coverage,
            "argv": list(self.argv),
            "scientific_readiness": self.scientific_readiness,
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class MultiBurstPairRequest:
    """Offline candidate pair for one same-track InSAR epoch pair."""

    stack_key: str
    direction: str
    relative_orbit: int
    subswath: str
    polarization: str
    full_burst_ids: tuple[str, ...]
    reference: MultiBurstRequest
    secondary: MultiBurstRequest
    scientific_readiness: str = "NOT_VALIDATED"
    limitations: tuple[str, ...] = (
        "No download, SAFE assembly, or SAR processing was performed.",
        "Burst ID/time checks do not prove annotation-level spatial continuity or valid-sample AOI coverage.",
        "The pair remains a candidate until both assembled SAFEs pass structural and processor-specific checks.",
    )

    def model_dump(self) -> dict[str, Any]:
        return {
            "status": "MULTIBURST_PAIR_PREPARED_NOT_EXECUTED",
            "provider": "ASF",
            "stack_key": self.stack_key,
            "direction": self.direction,
            "relative_orbit": self.relative_orbit,
            "subswath": self.subswath,
            "polarization": self.polarization,
            "full_burst_ids": list(self.full_burst_ids),
            "reference": self.reference.model_dump(),
            "secondary": self.secondary.model_dump(),
            "pair_checks": {
                "same_direction_and_relative_orbit": True,
                "same_platform": self.reference.platform == self.secondary.platform,
                "same_swath_and_polarization": True,
                "same_ordered_full_burst_ids": True,
                "reference_acquired_before_secondary": True,
                "each_epoch_span_seconds_max": 120,
            },
            "scientific_readiness": self.scientific_readiness,
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True)
class MultiBurstStackRequest:
    """Exact, chronologically ordered acquisitions in one prepared ASF stack."""

    stack_key: str
    platform: str
    direction: str
    relative_orbit: int
    subswath: str
    polarization: str
    epochs: tuple[MultiBurstRequest, ...]
    catalogued_burst_bytes: int
    unknown_size_count: int
    scientific_readiness: str = "NOT_VALIDATED"

    def model_dump(self) -> dict[str, Any]:
        return {
            "status": "MULTIBURST_STACK_PREPARED_NOT_EXECUTED",
            "provider": "ASF",
            "stack_key": self.stack_key,
            "platform": self.platform,
            "direction": self.direction,
            "relative_orbit": self.relative_orbit,
            "subswath": self.subswath,
            "polarization": self.polarization,
            "epoch_count": len(self.epochs),
            "epochs": [epoch.model_dump() for epoch in self.epochs],
            "catalogued_burst_bytes": self.catalogued_burst_bytes,
            "unknown_size_count": self.unknown_size_count,
            "scientific_readiness": self.scientific_readiness,
            "limitations": [
                "This is a metadata-bound stack selection; no asset download or SAFE assembly was performed.",
                "Catalogue size hints are not transfer-byte limits; execution must enforce DownloadSettings independently.",
                "Burst footprint coverage does not prove valid-sample AOI support, phase continuity or InSAR readiness.",
            ],
        }


def prepare_multiburst_request(
    plan: dict[str, Any],
    stack_index: int,
    epoch_index: int,
    output_dir: Path | str,
    *,
    executable: str = "burst2safe",
) -> MultiBurstRequest:
    """Build a burst2safe CLI request for all bursts in one prepared epoch.

    No network access is made here. This function deliberately rejects plans
    that select single bursts, omit part of a required layout, mix acquisitions,
    or contain metadata that disagrees with the canonical ASF burst identity.
    """
    digest = plan.get("manifest_hash") if isinstance(plan, dict) else None
    if not digest or canonical_hash({k: v for k, v in plan.items() if k != "manifest_hash"}) != digest:
        raise MultiBurstPlanError("Plan integrity check failed")
    if (
        plan.get("schema_version") != "0.2"
        or plan.get("kind") != "acquisition_plan_not_deformation"
        or plan.get("provider") != "ASF"
        or plan.get("subset_status") != "PREPARED_METADATA_ONLY"
        or plan.get("preparation_errors")
        or plan.get("full_slc_fallback_allowed") is not False
    ):
        raise MultiBurstPlanError("A prepared ASF subset plan without errors/fallback is required")
    if any(type(index) is not int or index < 0 for index in (stack_index, epoch_index)):
        raise MultiBurstPlanError("Stack and epoch indices must be non-negative integers")
    if not isinstance(executable, str) or not executable.strip():
        raise MultiBurstPlanError("burst2safe executable must be a non-empty command name")

    try:
        stack = plan["stacks"][stack_index]
        epoch = stack["epochs"][epoch_index]
        required_ids = list(stack["required_full_burst_ids"])
        granule_ids = list(epoch["granule_ids"])
    except (KeyError, IndexError, TypeError):
        raise MultiBurstPlanError("Selected stack or epoch does not exist") from None

    if epoch.get("complete_burst_set") is not True or epoch.get("missing_full_burst_ids"):
        raise MultiBurstPlanError("Incomplete epoch is blocked")
    if len(granule_ids) < 2:
        raise MultiBurstPlanError("Multi-burst assembly requires at least two explicit bursts")
    if not required_ids or len(required_ids) != len(set(required_ids)):
        raise MultiBurstPlanError("Required burst layout is empty or contains duplicates")
    if len(granule_ids) != len(set(granule_ids)):
        raise MultiBurstPlanError("Selected epoch contains duplicate burst granule IDs")

    products = plan.get("burst_products")
    if not isinstance(products, list):
        raise MultiBurstPlanError("Prepared plan has no burst product metadata")
    product_by_id: dict[str, Scene] = {}
    try:
        for item in products:
            scene = Scene.model_validate(item)
            if scene.granule_id in product_by_id:
                raise MultiBurstPlanError("Prepared plan contains duplicate burst metadata")
            product_by_id[scene.granule_id] = scene
    except (TypeError, ValueError) as exc:
        if isinstance(exc, MultiBurstPlanError):
            raise
        raise MultiBurstPlanError("Prepared plan contains invalid burst metadata") from None

    if set(granule_ids) - set(product_by_id):
        raise MultiBurstPlanError("Selected epoch has missing burst metadata")
    scenes = [product_by_id[granule_id] for granule_id in granule_ids]
    if {scene.full_burst_id for scene in scenes} != set(required_ids):
        raise MultiBurstPlanError("Selected epoch does not match the required burst layout")

    coverage_checks = [
        check for check in plan.get("epoch_coverage_checks", [])
        if check.get("stack_key") == stack.get("stack_key")
        and check.get("acquisition_id") == epoch.get("acquisition_id")
    ]
    if len(coverage_checks) != 1 or coverage_checks[0].get("problems"):
        raise MultiBurstPlanError("Epoch has no passing AOI footprint coverage check")
    coverage = {
        "target": coverage_checks[0].get("target_coverage_fraction"),
        "processing": coverage_checks[0].get("processing_coverage_fraction"),
    }
    if any(type(value) not in (float, int) or not 0 <= value <= 1 for value in coverage.values()):
        raise MultiBurstPlanError("Epoch AOI footprint coverage values are invalid")

    policy = plan.get("query", {}).get("stack_policy", {})
    threshold = policy.get("min_coverage_fraction")
    if type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise MultiBurstPlanError("Missing or invalid AOI coverage policy")
    # The plan's coverage report is acquisition-wide: IW1/IW2 products jointly
    # cover the requested AOI, while this SAFE request contains only one
    # subswath. Recompute against all catalogue bursts for this acquisition so
    # a valid per-swath SAFE is not judged against AOI regions handled by
    # another subswath.
    acquisition_products = [
        scene for scene in product_by_id.values()
        if scene.stack_key == stack.get("stack_key")
        and scene.acquisition_id == epoch.get("acquisition_id")
    ]
    if not acquisition_products:
        raise MultiBurstPlanError("Selected acquisition has no burst metadata for AOI coverage")
    try:
        target = parse_aoi(plan["query"]["aoi"])
        processing = parse_aoi(plan["processing_aoi"])
        acquisition_union = unary_union([shape(scene.footprint) for scene in acquisition_products])
        actual = {"target": coverage_fraction(acquisition_union, target),
                  "processing": coverage_fraction(acquisition_union, processing)}
    except (KeyError, TypeError, ValueError) as exc:
        raise MultiBurstPlanError("Selected burst AOI geometry is incomplete") from exc
    if any(actual[key] + 1e-10 < threshold or abs(actual[key] - coverage[key]) > 1e-8
           for key in actual):
        raise MultiBurstPlanError("Selected bursts fail declared AOI coverage policy or report")

    first = scenes[0]
    sequence_numbers: list[int] = []
    for scene in scenes:
        if (
            scene.product_type != "BURST"
            or scene.stack_key != stack.get("stack_key")
            or scene.acquisition_id != epoch.get("acquisition_id")
            or scene.subswath != stack.get("subswath")
            or scene.platform != stack.get("platform", scene.platform)
            or scene.platform != first.platform
            or scene.absolute_orbit != first.absolute_orbit
            or scene.relative_orbit != first.relative_orbit
            or scene.direction != first.direction
            or scene.polarization != first.polarization
            or scene.burst_index is None
            or not scene.parent_slc_id
        ):
            raise MultiBurstPlanError("Burst identity does not match one stack, epoch and SAFE layout")

        granule_match = _GRANULE.fullmatch(scene.granule_id)
        full_match = _FULL_BURST.fullmatch(scene.full_burst_id or "")
        if (
            not granule_match
            or not full_match
            or granule_match["burst"] != full_match["burst"]
            or granule_match["swath"] != scene.subswath
            or granule_match["pol"] != scene.polarization
            or int(full_match["orbit"]) != scene.relative_orbit
            or full_match["swath"] != scene.subswath
        ):
            raise MultiBurstPlanError("ASF burst granule/fullBurstID fields disagree")
        sequence_numbers.append(int(full_match["burst"]))

    ordered_sequence = sorted(sequence_numbers)
    if any(right != left + 1 for left, right in zip(ordered_sequence, ordered_sequence[1:])):
        raise MultiBurstPlanError("Required burst layout is not contiguous; burst2safe cannot assemble it")
    for parent in {scene.parent_slc_id for scene in scenes}:
        local_indices = sorted(scene.burst_index for scene in scenes if scene.parent_slc_id == parent)
        if any(right != left + 1 for left, right in zip(local_indices, local_indices[1:])):
            raise MultiBurstPlanError("Burst indices are not contiguous within one parent SLC")

    # Reuse the single-burst selector as the canonical endpoint and parent-ID
    # validator for every member; it performs no network access.
    for burst_index in range(len(granule_ids)):
        selected, _url = select_burst(plan, stack_index, epoch_index, burst_index)
        if selected.granule_id != granule_ids[burst_index]:
            raise MultiBurstPlanError("Selected burst order changed during validation")

    # burst2safe supports explicit granule arguments and output-dir. Keep the
    # exact argument vector in evidence; callers must pass it to subprocess.run
    # without shell=True.
    argv = (executable, "--output-dir", str(Path(output_dir)), *granule_ids)
    return MultiBurstRequest(
        stack_index=stack_index,
        epoch_index=epoch_index,
        stack_key=first.stack_key,
        acquisition_id=first.acquisition_id,
        direction=first.direction,
        relative_orbit=first.relative_orbit,
        absolute_orbit=first.absolute_orbit,
        platform=first.platform,
        subswath=first.subswath or "",
        polarization=first.polarization,
        granule_ids=tuple(granule_ids),
        parent_slc_ids=tuple(sorted({scene.parent_slc_id for scene in scenes if scene.parent_slc_id})),
        catalogued_burst_bytes=sum(scene.size_bytes or 0 for scene in scenes),
        catalogue_footprint_coverage={key: float(value) for key, value in coverage.items()},
        argv=argv,
    )


def prepare_multiburst_pair_request(
    plan: dict[str, Any],
    stack_index: int,
    reference_epoch_index: int,
    secondary_epoch_index: int,
    output_dir: Path | str,
    *,
    executable: str = "burst2safe",
) -> MultiBurstPairRequest:
    """Validate a reference/secondary pair without downloading or assembling data.

    The pair is selected from one stack, so ascending and descending tracks can
    never be mixed. Both epochs must contain the exact same ordered burst layout,
    be co-polarized, and each acquisition must span no more than two minutes.
    Sentinel-1A/B cross-platform pairs are allowed on the same relative orbit.
    """
    if reference_epoch_index == secondary_epoch_index:
        raise MultiBurstPlanError("Reference and secondary epochs must be different")
    base = Path(output_dir)
    reference = prepare_multiburst_request(
        plan, stack_index, reference_epoch_index, base / "reference", executable=executable,
    )
    secondary = prepare_multiburst_request(
        plan, stack_index, secondary_epoch_index, base / "secondary", executable=executable,
    )
    if reference.polarization not in {"VV", "HH"}:
        raise MultiBurstPlanError("InSAR pair requires co-polarized VV or HH bursts")
    if (
        reference.stack_key != secondary.stack_key
        or reference.direction != secondary.direction
        or reference.relative_orbit != secondary.relative_orbit
        or reference.subswath != secondary.subswath
        or reference.polarization != secondary.polarization
    ):
        raise MultiBurstPlanError("Reference and secondary do not share one orbit stack")

    products = plan.get("burst_products")
    product_by_id = {item.get("granule_id"): Scene.model_validate(item) for item in products}
    ref_scenes = [product_by_id[granule_id] for granule_id in reference.granule_ids]
    sec_scenes = [product_by_id[granule_id] for granule_id in secondary.granule_ids]
    ref_bursts = tuple(scene.full_burst_id for scene in ref_scenes)
    sec_bursts = tuple(scene.full_burst_id for scene in sec_scenes)
    if ref_bursts != sec_bursts:
        raise MultiBurstPlanError("Reference and secondary full burst IDs/order do not match")

    def span_seconds(scenes: list[Scene]) -> float:
        times = [scene.acquired_at for scene in scenes]
        return (max(times) - min(times)).total_seconds()

    if span_seconds(ref_scenes) > 120 or span_seconds(sec_scenes) > 120:
        raise MultiBurstPlanError("Each acquisition's selected bursts must span no more than two minutes")
    if max(scene.acquired_at for scene in ref_scenes) >= min(scene.acquired_at for scene in sec_scenes):
        raise MultiBurstPlanError("All reference bursts must precede all secondary bursts")

    return MultiBurstPairRequest(
        stack_key=reference.stack_key,
        direction=reference.direction,
        relative_orbit=reference.relative_orbit,
        subswath=reference.subswath,
        polarization=reference.polarization,
        full_burst_ids=ref_bursts,
        reference=reference,
        secondary=secondary,
    )


def prepare_multiburst_stack_request(
    plan: dict[str, Any],
    stack_index: int,
    output_dir: Path | str,
    *,
    executable: str = "burst2safe",
) -> MultiBurstStackRequest:
    """Validate every complete epoch in one stack without starting downloads."""
    if any(type(index) is not int or index < 0 for index in (stack_index,)):
        raise MultiBurstPlanError("Stack index must be a non-negative integer")
    try:
        stack = plan["stacks"][stack_index]
        epoch_count = len(stack["epochs"])
    except (KeyError, IndexError, TypeError):
        raise MultiBurstPlanError("Selected stack does not exist") from None
    if epoch_count < 2:
        raise MultiBurstPlanError("A multi-date stack needs at least two complete acquisitions")
    base = Path(output_dir)
    epochs = tuple(
        prepare_multiburst_request(
            plan, stack_index, epoch_index, base / f"epoch-{epoch_index:04d}", executable=executable,
        )
        for epoch_index in range(epoch_count)
    )
    first = epochs[0]
    product_by_id = {item.get("granule_id"): Scene.model_validate(item) for item in plan["burst_products"]}
    ordered_times = []
    expected_bursts = None
    unknown_size_count = 0
    for epoch in epochs:
        if (epoch.stack_key, epoch.platform, epoch.direction, epoch.relative_orbit,
                epoch.subswath, epoch.polarization) != (
                first.stack_key, first.platform, first.direction, first.relative_orbit,
                first.subswath, first.polarization):
            raise MultiBurstPlanError("Stack epochs do not share one platform/direction/orbit/swath/polarization")
        scenes = [product_by_id[granule_id] for granule_id in epoch.granule_ids]
        burst_layout = tuple(sorted(scene.full_burst_id for scene in scenes if scene.full_burst_id))
        if expected_bursts is None:
            expected_bursts = burst_layout
        elif burst_layout != expected_bursts:
            raise MultiBurstPlanError("Stack epochs do not share the same full-burst layout")
        ordered_times.append(min(scene.acquired_at for scene in scenes))
        unknown_size_count += sum(scene.size_bytes is None for scene in scenes)
    if any(right <= left for left, right in zip(ordered_times, ordered_times[1:])):
        raise MultiBurstPlanError("Stack acquisitions must be strictly chronological")
    return MultiBurstStackRequest(
        stack_key=first.stack_key,
        platform=first.platform,
        direction=first.direction,
        relative_orbit=first.relative_orbit,
        subswath=first.subswath,
        polarization=first.polarization,
        epochs=epochs,
        catalogued_burst_bytes=sum(epoch.catalogued_burst_bytes for epoch in epochs),
        unknown_size_count=unknown_size_count,
    )
