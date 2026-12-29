from insar_monitor.desktop_progress import DesktopProgress, operation_fraction, reconcile_workflow, stage_plan


def test_method_plans_follow_execution_modes():
    assert stage_plan({"kind": "ps"}) == ["prepare", "input", "select", "unwrap", "estimate", "write", "publish"]
    assert stage_plan({"kind": "ps", "ps_execution": {"mode": "tiled"}}) == ["prepare", "input", "solve", "publish"]
    assert stage_plan({"kind": "sbas"}) == ["prepare", "input", "invert", "verify", "publish"]
    assert stage_plan({"kind": "scene_sbas"}) == ["prepare", "scene", "input", "invert", "verify", "publish"]
    plan = stage_plan({"kind": "safe_sbas", "auto_fetch_precise_orbits": True, "bursts": {"9": {}, "2": {}}})
    assert plan == ["prepare", "orbits", "safe", "dem", "reference", "coreg", "sar_products",
                    "stack_verify", "input:2", "invert:2", "verify:2",
                    "input:9", "invert:9", "verify:9", "publish"]


def test_counter_and_equal_weight_progress():
    assert operation_fraction({"completed_pixels": 50, "total_pixels": 100}) == 0.5
    for event in ({"completed_pixels": 1, "total_pixels": 0}, {"fraction": float("nan")},
                  {"completed_points": 2, "total_points": 1}, {"fraction": True}):
        assert operation_fraction(event) is None
    tracker = DesktopProgress({"kind": "sbas"})
    tracker.update({"stage": "WORKFLOW_STEP", "workflow_step": "input"})
    state = tracker.update({"stage": "INVERTING", "completed_pixels": 50, "total_pixels": 100})
    assert state["completed_steps"] == 2
    assert state["overall_fraction"] == 0.5
    assert state["overall_exact"]
    tracker.steps = [str(i) for i in range(10)]
    tracker.index, tracker.floor, tracker.fraction = 1, 0.5, 0.5
    assert tracker.snapshot()["overall_fraction"] == 0.15


def test_unknown_progress_failure_and_attempt_isolation():
    tracker = DesktopProgress({"kind": "sbas"})
    tracker.update({"stage": "INVERTING", "completed_pixels": 1, "total_pixels": 2})
    state = tracker.update({"stage": "INVERTING"})
    assert not state["overall_exact"]
    assert state["overall_fraction"] == 0.5
    assert state["steps"][2]["fraction"] is None
    failed = reconcile_workflow(state, "FAILED", {"code": "CHECK_FAILED"})
    assert [s["state"] for s in failed["steps"]] == ["done", "done", "failed", "blocked", "blocked"]
    assert failed["error"]["code"] == "CHECK_FAILED"
    assert DesktopProgress({"kind": "sbas"}).pending()["completed_steps"] == 0
    assert reconcile_workflow(state, "COMPLETED")["overall_fraction"] == 1


def test_safe_events_and_verified_reuse():
    tracker = DesktopProgress({"kind": "safe_sbas", "bursts": {"3": {}}})
    assert tracker.update({"stage": "dem_prepare", "component": "safe"})["current_step"] == "dem"
    tracker.update({"stage": "common_reference", "component": "safe"})
    state = tracker.update({"stage": "coregister_acquisition", "component": "safe", "index": 1, "total": 4})
    assert state["current_step"] == "coreg"
    assert next(s for s in state["steps"] if s["id"] == "coreg")["fraction"] == 0.25
    tracker.update({"stage": "WORKFLOW_STEP", "workflow_reused": ["safe", "reference", "coreg", "sar_products"]})
    tracker.update({"stage": "WORKFLOW_STEP", "workflow_step": "input:3"})
    state = tracker.update({"stage": "INVERTING", "component": "sbas", "burst": 3,
                            "completed_pixels": 2, "total_pixels": 8})
    assert state["current_step"] == "invert:3"
    assert next(s for s in state["steps"] if s["id"] == "coreg")["reused"]
    assert next(s for s in state["steps"] if s["id"] == "invert:3")["fraction"] == 0.25
    assert tracker.update({"stage": "VERIFYING_OUTPUT", "component": "sbas", "burst": 3})["current_step"] == "verify:3"
    state = tracker.update({"stage": "WORKFLOW_CHECK",
                            "workflow_check": {"step": "verify:3", "code": "PRODUCT_RECEIPT_HASHED"}})
    assert next(s for s in state["steps"] if s["id"] == "verify:3")["checks"][0]["state"] == "passed"


def test_safe_ps_reports_each_burst_processing_stage():
    tracker = DesktopProgress({"kind": "safe_ps", "bursts": {"2": {}, "7": {}}})
    for event, expected in (("selection_start", "select:2"), ("unwrap_start", "unwrap:2"),
                            ("estimation_start", "estimate:2"), ("output_start", "write:2")):
        state = tracker.update({"stage": event, "component": "ps", "burst": 2, "fraction": 0.5})
        assert state["current_step"] == expected
        assert next(s for s in state["steps"] if s["id"] == expected)["fraction"] == 0.5
    assert tracker.update({"stage": "selection_start", "component": "ps", "burst": 7})["current_step"] == "select:7"
    tiled = stage_plan({"kind": "safe_ps", "ps_execution": {"mode": "tiled"}, "bursts": {"2": {}}})
    assert "solve:2" in tiled and "select:2" not in tiled


def test_aoi_crop_and_coreg_stage_counters():
    tracker = DesktopProgress({"kind": "safe_coreg", "pixel_roi": {"space": "wgs84"}})
    state = tracker.update({"component": "safe", "stage": "roi_plan", "burst_position": 1,
                            "burst_total": 2, "completed_rows": 25, "total_rows": 100})
    assert state["current_step"] == "roi"
    assert next(s for s in state["steps"] if s["id"] == "roi")["fraction"] == 0.625
    state = tracker.update({"component": "safe", "stage": "resampling", "acquisition_index": 1,
                            "acquisition_total": 4, "burst_position": 1, "burst_total": 2,
                            "completed_rows": 50, "total_rows": 100})
    assert state["current_step"] == "coreg"
    assert next(s for s in state["steps"] if s["id"] == "coreg")["fraction"] == 0.4375
    state = tracker.update({"component": "safe", "stage": "resampling"})
    assert not state["overall_exact"]
    assert state["operation_fraction"] is None


def test_joint_scene_stages():
    tracker = DesktopProgress({"kind": "scene_ps", "iw_scene": True})
    for stage in ("scene_prepare", "scene_ties", "scene_mosaic", "scene_export"):
        state = tracker.update({"stage": "SCENE_PHASE", "workflow_step": stage,
                                "completed_items": 1, "total_items": 2})
        assert state["current_step"] == stage
        assert next(s for s in state["steps"] if s["id"] == stage)["fraction"] == 0.5
    assert reconcile_workflow(state, "COMPLETED")["overall_fraction"] == 1
