"""Attempt-local presentation of actual desktop engine events.

Stage weights are equal. Unknown intra-stage work is reported as a lower bound,
never as elapsed-time progress. A completed receipt is required for 100%.
"""
from __future__ import annotations

import math


def _fraction(value):
    if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1:
        return float(value)
    return None


def operation_fraction(event):
    """Accept only valid counters or an explicit engine fraction."""
    for unit in ("bytes", "pixels", "points", "epochs", "tiles", "rows", "windows",
                 "files", "ifgrams", "pulses", "acquisitions", "products", "items"):
        done, total = event.get("completed_" + unit), event.get("total_" + unit)
        if type(done) in (int, float) and type(total) in (int, float) and 0 <= done <= total and total > 0:
            value = _fraction(done / total)
            if value is not None:
                return value
    return _fraction(event.get("fraction"))


def stage_plan(spec):
    """Ordered operations supported by this request and its execution mode."""
    kind = spec.get("kind")
    steps = ["prepare"]
    if spec.get("auto_fetch_precise_orbits") is True:
        steps.append("orbits")
    if kind == "safe_coreg":
        return steps + ["safe","dem"] + (["roi"] if spec.get("pixel_roi") else []) + ["reference","coreg","stack_verify","publish"]
    if kind in ("safe_ps", "safe_sbas"):
        steps += ["safe", "dem"] + (["roi"] if spec.get("pixel_roi") else []) + ["reference", "coreg"]
        steps.append("sar_products")
        steps.append("stack_verify")
        for burst in sorted(spec.get("bursts") or {}, key=int):
            steps.append("input:" + str(burst))
            steps += (["invert:" + str(burst), "verify:" + str(burst)] if kind == "safe_sbas"
                      else (["solve:" + str(burst)] if (spec.get("ps_execution") or {}).get("mode") == "tiled"
                            else [name + ":" + str(burst) for name in ("select", "unwrap", "estimate", "write")]))
    elif kind in ("scene_ps", "scene_sbas"):
        if spec.get("iw_scene"):
            steps.append("stack_verify")
        steps += (["scene_prepare", "scene_ties", "scene_mosaic", "scene_export", "input"] if spec.get("iw_scene") else ["scene", "input"])
        steps += ["solve"] if kind == "scene_ps" else ["invert", "verify"]
    elif kind == "ps":
        steps.append("input")
        steps += (["solve"] if (spec.get("ps_execution") or {}).get("mode") == "tiled"
                  else ["select", "unwrap", "estimate", "write"])
    elif kind == "sbas":
        steps += ["input", "invert", "verify"]
    elif kind in ("asf_stack", "asf_burst", "asf_safe", "asf_unpack"):
        steps.append("transfer")
    elif kind == "iw_ties":
        steps.append("scene")
    elif kind in ("ps_dem", "initial_dem"):
        steps.append("build_dem")
    elif kind == "comparison":
        steps.append("compare")
    return steps + ["publish"]


class DesktopProgress:
    """Track one attempt. Transitions follow engine boundaries and emitted events."""

    def __init__(self, specification):
        self.kind = specification.get("kind")
        self.steps = stage_plan(specification)
        self.index = 0
        self.fraction = None
        self.floor = 0.0
        self.operation = None
        self.operation_fraction = None
        self.operation_detail = None
        self.reused = set()
        self.checks = {}

    def snapshot(self, state=None, error=None):
        done = state == "COMPLETED"
        stopped = state in {"FAILED", "CANCELLED", "INTERRUPTED"}
        pending = state == "QUEUED"
        steps = []
        for i, name in enumerate(self.steps):
            status = ("done" if done or (not pending and i < self.index) else
                      "pending" if pending or i > self.index else
                      "failed" if state == "FAILED" else
                      "stopped" if stopped else "active")
            if stopped and i > self.index:
                status = "blocked" if state == "FAILED" else "pending"
            steps.append({"id": name, "state": status, "reused": name in self.reused,
                          "checks": list(self.checks.get(name, [])),
                          "fraction": 1.0 if status == "done" else
                          self.fraction if i == self.index and not pending else None})
        known = 1.0 if done else 0.0 if pending else self.fraction
        lower = 1.0 if done else (0 if pending else self.index + self.floor) / len(self.steps)
        return {"steps": steps, "overall_fraction": lower,
                "overall_exact": done or pending or known is not None,
                "completed_steps": sum(s["state"] == "done" for s in steps),
                "total_steps": len(steps), "operation": self.operation,
                "operation_fraction": self.operation_fraction, "operation_detail": self.operation_detail,
                "current_step": self.steps[self.index], "error": error if stopped else None}

    def update(self, event):
        stage = str(event.get("stage") or "")
        target = event.get("workflow_step")
        if stage == "FINALIZING":
            target = "publish"
        if self.kind == "sbas" or (self.kind == "scene_sbas" and event.get("component") == "sbas"):
            target = {"VALIDATING_INPUT": "input", "INVERTING": "invert",
                      "VERIFYING_OUTPUT": "verify"}.get(stage, target)
        if self.kind == "safe_sbas" and event.get("component") == "sbas":
            burst = event.get("burst")
            if burst is not None:
                target = {"INVERTING": f"invert:{burst}", "VERIFYING_OUTPUT": f"verify:{burst}"}.get(stage, target)
        for name in event.get("workflow_reused", ()):
            if name in self.steps:
                self.reused.add(name)
        check = event.get("workflow_check")
        if isinstance(check, dict) and check.get("step") in self.steps:
            self.checks.setdefault(check["step"], []).append({"code": check["code"], "state": "passed"})
        if self.kind == "ps" or (self.kind == "safe_ps" and event.get("component") == "ps"):
            target = {"selection_start": "select", "selection_resumed": "select",
                      "unwrap_start": "unwrap", "unwrap_resumed": "unwrap",
                      "estimation_start": "estimate", "output_start": "write",
                      "complete": "write", "resumed_completed": "write"}.get(stage, target)
            if self.kind == "safe_ps" and event.get("burst") is not None and target in ("select", "unwrap", "estimate", "write"):
                target = f"{target}:{event['burst']}"
        if self.kind in ("safe_ps", "safe_sbas", "safe_coreg") and event.get("component") == "safe":
            target = {"safe_prepare": "safe", "safe_cache_verify": "safe", "safe_cache_stage": "safe",
                      "safe_source_verify": "safe",
                      "dem_prepare": "dem", "dem_verify": "dem", "common_reference": "reference", "coregister_acquisition": "coreg",
                      "roi_plan": "roi", "reference_tile": "reference", "resampling": "coreg", "esd_auto_prior": "coreg", "esd_auto_verify": "coreg", "esd_auto_retry": "coreg",
                      "ps_amplitude_dispersion": "sar_products",
                      "stack_interferogram": "sar_products", "temporal_closure": "sar_products",
                      "hdf5_export": "sar_products"}.get(stage, target)
        if self.kind in ("scene_ps","scene_sbas") and target == "scene" and "scene_prepare" in self.steps:
            target = "scene_prepare"
        if target in self.steps:
            index = self.steps.index(target)
            if index > self.index:
                self.index, self.fraction = index, None
                self.floor = 0.0
                self.operation, self.operation_fraction = None, None
        step = self.steps[self.index]
        local = operation_fraction(event)
        fraction = None
        if stage in ("safe_prepare", "safe_cache_verify", "safe_cache_stage", "safe_source_verify") and step == "safe":
            fraction = _fraction(event.get("workflow_fraction"))
        elif stage in ("dem_prepare", "dem_verify") and step == "dem":
            fraction = _fraction(event.get("workflow_fraction")) if "workflow_fraction" in event else local
        elif stage in ("roi_plan","reference_tile") and step in ("roi","reference"):
            i,n = event.get("burst_position"),event.get("burst_total")
            if type(i) is int and type(n) is int and 0 <= i < n and local is not None:
                fraction = (i+local)/n
        elif stage in ("esd_auto_prior", "esd_auto_verify", "esd_auto_retry") and step == "coreg":
            fraction = None  # Pair-local patch counts do not measure the whole stack.
        elif stage == "resampling" and step == "coreg":
            a,na = event.get("acquisition_index"),event.get("acquisition_total")
            b,nb = event.get("burst_position"),event.get("burst_total")
            if (all(type(v) is int for v in (a,na,b,nb)) and 0 <= a < na and 0 <= b < nb
                    and local is not None):
                fraction = (a+(b+local)/nb)/na
        elif stage == "SCENE_PHASE" and step.startswith("scene_"):
            fraction = local
        elif (step == "invert" or step.startswith("invert:")) and stage == "INVERTING":
            fraction = local
        elif step == "build_dem" and stage == "INITIAL_DEM":
            fraction = local
        elif step == "coreg" and stage == "coregister_acquisition":
            index, total = event.get("index"), event.get("total")
            if type(index) is int and type(total) is int and 0 <= index <= total and total > 0:
                fraction = index / total
        elif step == "sar_products" and event.get("component") == "safe" and "total_products" in event:
            fraction = local
        elif step.split(":")[0] == "solve" and self.kind in ("ps", "safe_ps") and event.get("component") == "ps":
            # Tiled callbacks report a fraction across the complete solve.
            fraction = local
        elif step.split(":")[0] in ("select", "unwrap", "estimate", "write") and stage in (
                "selection_start", "selection_resumed", "unwrap_start", "unwrap_resumed",
                "estimation_start", "output_start", "complete", "resumed_completed"):
            fraction = local
        if fraction is not None:
            self.floor = max(self.floor, fraction)
            self.fraction = self.floor
        elif stage not in {"WORKFLOW_STEP", "WORKFLOW_CHECK"}:
            # A sub-operation's fraction cannot stand for the whole stage.
            self.fraction = None
        if stage not in {"WORKFLOW_STEP", "WORKFLOW_CHECK"}:
            self.operation = stage or None
            self.operation_fraction = local if self.operation else None
            self.operation_detail = ({k: event[k] for k in ("attempt", "code") if k in event}
                                     if stage.startswith("esd_auto_") else None)
        return self.snapshot()

    def pending(self):
        return self.snapshot("QUEUED")


def reconcile_workflow(workflow, state, error=None):
    """Apply the queue's authoritative terminal state to a saved snapshot."""
    if not workflow:
        return workflow
    result = {**workflow, "steps": [dict(step) for step in workflow["steps"]]}
    if state == "COMPLETED":
        for step in result["steps"]:
            step.update(state="done", fraction=1.0)
        result.update(overall_fraction=1.0, overall_exact=True,
                      completed_steps=len(result["steps"]), operation=None, operation_fraction=None)
    elif state in {"FAILED", "CANCELLED", "INTERRUPTED"}:
        found = False
        for step in result["steps"]:
            if step["state"] == "active":
                step["state"] = "failed" if state == "FAILED" else "stopped"
                found = True
            elif found and state == "FAILED":
                step["state"] = "blocked"
        result["error"] = error
    return result
