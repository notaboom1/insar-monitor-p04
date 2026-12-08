"""Deterministic private-runtime/transport doubles for ASF stack orchestration tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from insar_monitor import multiburst_runner as runner
from insar_monitor.asf_runtime import ASF_UPSTREAM_COMMIT, ASF_UPSTREAM_VERSION
from insar_monitor.burst_assets import burst_asset_sources


def install_stack_fakes(monkeypatch, tmp_path: Path, *, fail_epoch: str | None = None):
    state = {"worker_calls": [], "fail_epoch": fail_epoch, "failure_enabled": fail_epoch is not None}
    runtime_manifest = {
        "schema_version": "insar-monitor-asf-runtime/1",
        "manifest_sha256": "a" * 64,
        "upstream_version": ASF_UPSTREAM_VERSION,
        "upstream_commit": ASF_UPSTREAM_COMMIT,
        "platform": "windows-x86_64",
        "python_version": "3.12.10",
        "gdal_version": "3.10.0",
        "proj_version": "9.5.1",
        "upstream_source_sha256": "b" * 64,
        "license_file_git_blobs": {
            "LICENSE": "48c47bb0f19ff0269069b637d670470dc6c5df1b",
            "CITATION.cff": "753c1039baf0677f69dd6873b7f3c84221360770",
        },
    }

    class ResponseBudget:
        def receipt(self):
            return {"requests": 0, "response_body_bytes": 0, "test_double": True}

    class Downloader:
        def __init__(self, settings, *, credentials=None):
            self.settings = settings
            self.credentials = credentials
            self._deadline = 0
            self.response_budget = ResponseBudget()

        def close(self):
            return None

    def fetch_asset(_downloader, scene, kind, *, offline, output_root, settings):
        sources = burst_asset_sources(scene)
        source_url = sources[f"{kind}_url"]
        filename = sources[f"{kind}_filename"]
        cache_root = settings.cache_dir.expanduser().resolve()
        cache_root.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256((source_url + "\0" + filename).encode("utf-8")).hexdigest()
        path = cache_root / name
        cache_hit = path.is_file()
        if not cache_hit:
            path.write_bytes((source_url + "\nTEST FIXTURE\n").encode("utf-8"))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return {"path": str(path), "source_url": source_url, "filename": filename,
                "kind": kind, "bytes": path.stat().st_size, "sha256": digest,
                "cache_hit": cache_hit}

    def run_worker(argv, output, settings, deadline, *, environment=None, cancelled=None):
        plan_path = Path(argv[argv.index("--stack-plan") + 1])
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        state.setdefault("stack_plan_calls", []).append(plan)
        outputs = []
        for epoch in plan["epochs"]:
            work_dir = Path(epoch["output_dir"])
            state["worker_calls"].append(work_dir.name)
            if state["failure_enabled"] and work_dir.name == state["fail_epoch"]:
                (work_dir / "partial-test-only.bin").write_bytes(b"incomplete synthetic payload")
                state["failure_enabled"] = False
                raise runner.MultiBurstExecutionError("synthetic interrupted burst2stack worker")
            safe = work_dir / "assembled.SAFE"
            safe.mkdir()
            (safe / "measurement.tiff").write_bytes(b"synthetic SAFE inventory only")
            marker = {
                "schema_version": "asf-burst2stack-epoch/1",
                "status": "ASF_BURST2STACK_EPOCH_COMPLETE",
                "plan_hash": plan["plan_hash"],
                "stack_index": plan["stack_index"],
                "epoch_index": epoch["epoch_index"],
                "acquisition_id": epoch["acquisition_id"],
                "absolute_orbit": epoch["absolute_orbit"],
                "safe_name": safe.name,
                "runtime_manifest": runtime_manifest,
                "inputs": epoch["assets"],
                "granule_ids": [scene["granule_id"] for scene in epoch["scenes"]],
            }
            (work_dir / "burst2stack-complete.json").write_text(json.dumps(marker), encoding="utf-8")
            outputs.append({"epoch_index": epoch["epoch_index"], "safe_name": safe.name})
        completion = {
            "status": "ASF_BURST2STACK_COMPLETE",
            "upstream_version": ASF_UPSTREAM_VERSION,
            "all_annotations": True,
            "network_allowed": False,
            "source_cleanup": False,
            "epoch_indices": [epoch["epoch_index"] for epoch in plan["epochs"]],
            "outputs": outputs,
        }
        log = output / f"{plan_path.stem}-worker.jsonl"
        log.write_text(json.dumps(completion) + "\n", encoding="utf-8")
        return {"exit_code": 0, "stdout_log": log.name, "elapsed_seconds": 0.01}

    def resolve_runtime():
        runtime = tmp_path / "private-asf-runtime-test-double"
        return runtime, runtime / "python.exe", dict(runtime_manifest)

    def inspect_support(_safe_path, _scenes, _plan, _settings, *, stack_index=0,
                        selected_epoch_indices=None):
        state.setdefault("support_stack_indices", []).append(stack_index)
        state.setdefault("support_epoch_selections", []).append(
            None if selected_epoch_indices is None else list(selected_epoch_indices))
        validation = {
            "status": "MULTIBURST_SAFE_AOI_SAMPLE_SUPPORT_CHECKED_NOT_INSAR_READY",
            "scientific_readiness": "NOT_VALIDATED",
            "aoi_support": {
                "sampling": {"sampled_aoi_centres": 4, "spacing_m": 20},
                "valid_complex_sample_fraction": 1.0,
                "finite_complex_samples_read": 4,
            },
        }
        return validation, [True, True, True, True]

    def validate_safe(*_args, **_kwargs):
        return {"scientific_readiness": "NOT_VALIDATED"}

    def validate_pair(*_args, **_kwargs):
        return {"status": "SYNTHETIC_STRUCTURAL_PAIR_TEST_ONLY",
                "scientific_readiness": "NOT_VALIDATED"}

    monkeypatch.setattr(runner, "BurstAssetDownloader", Downloader)
    monkeypatch.setattr(runner, "_fetch_stack_asset", fetch_asset)
    monkeypatch.setattr(runner, "_run_burst2safe", run_worker)
    monkeypatch.setattr(runner, "_resolve_private_asf_runtime", resolve_runtime)
    monkeypatch.setattr(runner, "_asf_worker_environment", lambda _runtime: {})
    monkeypatch.setattr(runner, "_inspect_stack_epoch_aoi_support", inspect_support)
    monkeypatch.setattr(runner, "validate_multiburst_safe", validate_safe)
    monkeypatch.setattr(runner, "validate_multiburst_pair", validate_pair)
    return state
