"""Descriptive sensitivity of native ESD blocks, without accuracy acceptance."""
from __future__ import annotations

import math

import numpy as np


def summarize_esd_blocks(records: list[dict]) -> dict:
    """Preserve block signs and describe weighted aggregation and deletion effects.

    Block weights are processor weights, not inverse variances. Neither their
    spread nor the deletion range is a confidence interval or surveyed error.
    """
    if not isinstance(records, list) or not 1 <= len(records) <= 4000:
        raise ValueError("Expected 1..4000 ESD block records")
    identities=set()
    for record in records:
        if not isinstance(record, dict):raise ValueError("Invalid block record")
        identity=tuple(record.get(key) for key in ("overlapIndex","blockIndex"))
        if any(type(v) is not int or v < 0 for v in identity) or identity in identities:
            raise ValueError("Invalid or duplicate block indices")
        identities.add(identity)
        for key in ("azimuthShift","weight"):
            value=record.get(key)
            if type(value) not in (int,float) or not math.isfinite(value):
                raise ValueError("Missing or nonfinite block shift/weight")
        if record["weight"] < 0:raise ValueError("Negative block weight")
    positive=[r for r in records if r["weight"] > 0]
    result={"status":"ESD_BLOCK_SENSITIVITY_NOT_ACCURACY_ACCEPTANCE",
        "block_count":len(records),"positive_weight_blocks":len(positive),
        "zero_weight_blocks":len(records)-len(positive),"shift_unit":"pixel",
        "weighted_block_mean_pixels":None,"weighted_block_rms_spread_pixels":None,
        "weight_concentration_equivalent_blocks":None,"leave_one_block_out":[],
        "leave_one_block_out_mean_range_pixels":None,
        "limitations":["Block signs are retained; native overall correction can have the opposite sign.",
            "Processor weights are not inverse variances; spread and deletion range are not confidence intervals.",
            "Blocks share one processing chain and may be correlated; no independent accuracy criterion is applied."]}
    if not positive:
        result["status"]="NO_POSITIVE_WEIGHT_ESD_BLOCKS"
        return result
    shifts=np.asarray([r["azimuthShift"] for r in positive],dtype=float)
    weights=np.asarray([r["weight"] for r in positive],dtype=float)
    weights/=weights.max()
    weights/=weights.sum()
    mean=float(np.dot(weights,shifts))
    spread=float(np.linalg.norm(np.sqrt(weights)*(shifts-mean)))
    if not math.isfinite(mean) or not math.isfinite(spread):
        raise ValueError("Block diagnostic numeric overflow")
    result.update(weighted_block_mean_pixels=mean,weighted_block_rms_spread_pixels=spread,
        weight_concentration_equivalent_blocks=float(1/np.dot(weights,weights)),
        positive_weight_shift_range_pixels=[float(shifts.min()),float(shifts.max())])
    if len(positive) < 2:
        result["status"]="ONLY_ONE_POSITIVE_WEIGHT_ESD_BLOCK"
        return result
    # Recompute after each deletion; subtraction of a dominant block's weighted
    # contribution would amplify cancellation and could produce a false zero.
    deletion=[]
    for i,record in enumerate(positive):
        keep=np.arange(len(positive))!=i
        remaining=np.asarray([r["weight"] for j,r in enumerate(positive) if j!=i],dtype=float)
        remaining/=remaining.max()
        remaining/=remaining.sum()
        value=float(np.dot(remaining,shifts[keep]))
        deletion.append({"omitted_overlap_index":record["overlapIndex"],
            "omitted_block_index":record["blockIndex"],"weighted_block_mean_pixels":value,
            "change_from_full_mean_pixels":value-mean})
    result["leave_one_block_out"]=deletion
    result["leave_one_block_out_mean_range_pixels"]=[min(p["weighted_block_mean_pixels"] for p in deletion),max(p["weighted_block_mean_pixels"] for p in deletion)]
    return result
