"""Exercise the actual subprocess boundary used by a desktop host."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

from psinsar.io import read_result, write_stack
from psinsar.synthetic import assess_truth, demo_config, make_stack


ROOT = Path(__file__).resolve().parents[1]


def _execute(arguments, *, cwd, stdin=None):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    # Simulate redirected legacy Windows streams. The CLI must explicitly
    # establish UTF-8 rather than depending on a developer's terminal locale.
    env["PYTHONIOENCODING"] = "ascii"
    env["PYTHONUTF8"] = "0"
    env["PSINSAR_NATIVE"] = "off"
    env.pop("PSINSAR_NATIVE_LIBRARY", None)
    return subprocess.run(
        [sys.executable, "-m", "psinsar", *arguments], input=stdin,
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
        timeout=120, check=False,
    )


def _events(process):
    def reject_constant(value):
        raise AssertionError(f"Non-standard JSON number {value}")
    return [json.loads(line, parse_constant=reject_constant)
            for line in process.stdout.splitlines() if line.strip()]


def test_capabilities_is_one_strict_json_record(tmp_path):
    result = _execute(["capabilities"], cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    records = _events(result)
    assert len(records) == 1
    assert records[0]["protocol"] == "psinsar.worker/1"
    assert records[0]["external_executables_required"] == []
    assert records[0]["stamps_numerical_parity"] is False


def test_runtime_check_executes_known_conflicting_graph_through_highs(tmp_path):
    result = _execute(["check-runtime"], cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    record = _events(result)[0]
    assert record["status"] == "PASSED_RUNTIME_CHECK"
    assert record["temporal_consensus"]["actual_lp_executed"]
    assert record["temporal_consensus"]["rejected_temporal_edge_ids"] == [0]
    assert record["scientific_acceptance"] == "NOT_ESTABLISHED_BY_RUNTIME_CHECK"


def test_private_worker_entry_sets_only_child_numerical_thread_policy(tmp_path):
    env = os.environ.copy()
    env.update(PYTHONPATH=str(ROOT / "src"), PSINSAR_NATIVE="off", PSINSAR_NUM_THREADS="2",
               OPENBLAS_NUM_THREADS="9", OMP_NUM_THREADS="9", MKL_NUM_THREADS="9")
    env.pop("PSINSAR_NATIVE_LIBRARY", None)
    parent = {key: os.environ.get(key) for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}
    result = subprocess.run([sys.executable, str(ROOT / "packaging" / "worker_entry.py"), "check-runtime"],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    record = _events(result)[0]
    assert set(record["thread_environment"].values()) == {"2"}
    assert parent == {key: os.environ.get(key) for key in parent}
    env["PSINSAR_NUM_THREADS"] = "not-an-integer"
    result = subprocess.run([sys.executable, str(ROOT / "packaging" / "worker_entry.py"), "capabilities"],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 2
    assert _events(result)[0]["error"]["type"] == "InputError"


def test_inspect_unicode_path_from_outside_checkout(tmp_path):
    stack, _ = make_stack(side=8, epochs=24)
    path = tmp_path / "Мої дані з пробілами" / "супутниковий стек.h5"
    write_stack(path, stack)
    result = _execute(["inspect", str(path)], cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    records = _events(result)
    assert len(records) == 1
    assert records[0]["points"] == 64
    assert records[0]["epochs"] == 24
    assert records[0]["input_sha256"] == stack.fingerprint()


def test_worker_recovers_from_bad_requests_and_completes_real_numerical_job(tmp_path):
    stack, truth = make_stack()
    source = tmp_path / "Вхідний стек.h5"
    output = tmp_path / "Результат обчислень"
    write_stack(source, stack)
    requests = [
        {"id": "можливості", "method": "capabilities"},
        {"id": "огляд", "method": "inspect", "params": {"stack_path": str(source)}},
        {"id": "відсутній", "method": "run", "params": {"stack_path": str(tmp_path / "немає.h5"), "output_dir": str(tmp_path / "error")}},
        {"id": "робота", "method": "run", "params": {"stack_path": str(source), "output_dir": str(output), "config": asdict(demo_config())}},
    ]
    # One malformed line must not corrupt the next NDJSON request.
    body = "not-json\n" + "\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n"
    process = _execute(["worker"], cwd=tmp_path, stdin=body)
    assert process.returncode == 0, process.stderr
    records = _events(process)
    assert records[0]["event"] == "error" and records[0]["id"] is None
    by_id = {request["id"]: [r for r in records if r.get("id") == request["id"]] for request in requests}
    assert by_id["можливості"][-1]["event"] == "completed"
    assert by_id["огляд"][-1]["result"]["sha256"] == stack.fingerprint()
    assert by_id["відсутній"][-1]["event"] == "error"
    job = by_id["робота"]
    assert job[-1]["event"] == "completed"
    assert job[-1]["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"
    progress = [item for item in job if item["event"] == "progress"]
    assert progress and all(0 <= item["fraction"] <= 1 for item in progress)
    for path in job[-1]["artifacts"].values():
        assert Path(path).is_file()
    assessment = assess_truth(read_result(output / "result.h5"), truth)
    assert assessment["status"] == "PASSED_SYNTHETIC_ONLY", assessment


def test_run_error_is_json_and_nonzero_exit(tmp_path):
    missing = tmp_path / "неіснуючий файл.h5"
    process = _execute(["run", str(missing), "--output", str(tmp_path / "вихід")], cwd=tmp_path)
    assert process.returncode == 2
    events = _events(process)
    assert len(events) == 1 and events[0]["event"] == "error"
    assert "неіснуючий файл.h5" in events[0]["error"]["message"]
    assert not (tmp_path / "вихід" / "result.h5").exists()


def test_demo_exit_matches_saved_numerical_acceptance(tmp_path):
    output = tmp_path / "Демонстрація UTF-8"
    process = _execute(["demo", "--output", str(output)], cwd=tmp_path)
    records = _events(process)
    assert records and records[-1]["event"] == "completed", (records, process.stderr)
    saved = json.loads((output / "synthetic_validation.json").read_text(encoding="utf-8"))
    assert records[-1]["synthetic_validation"] == saved
    assert saved["status"] == "PASSED_SYNTHETIC_ONLY", saved
    assert process.returncode == 0
    assert np.isfinite(saved["velocity_rmse_mm_year"])
    assert (output / "demo_stack.h5").is_file()
    assert (output / "run" / "result.h5").is_file()


def test_worker_rejects_ambiguous_json_and_wrong_parameter_types_then_recovers(tmp_path):
    malformed = [
        '{"id":"duplicate","method":"run","params":{"resume":false,"resume":true}}',
        '{"id":"nan","method":"run","params":{"config":{"max_edge_length_m":NaN}}}',
        '{"id":"inf","method":"run","params":{"config":{"max_edge_length_m":Infinity}}}',
        '{"id":{},"method":"capabilities"}',
        '{"id":true,"method":"capabilities"}',
        '{"id":9007199254740993,"method":"capabilities"}',
        '{"id":"params","method":"inspect","params":[]}',
        '{"id":"unknown","method":"capabilities","params":{"silent_typo":3}}',
        '{"id":"resume","method":"run","params":{"stack_path":"a.h5","output_dir":"out","resume":"false"}}',
        '{"id":"path","method":"inspect","params":{"stack_path":15}}',
    ]
    body = "\n".join(malformed + ['{"id":"ok","method":"capabilities"}']) + "\n"
    process = _execute(["worker"], cwd=tmp_path, stdin=body)
    events = _events(process)
    assert len(events) == len(malformed) + 1
    assert all(event["event"] == "error" for event in events[:-1])
    assert events[-1]["id"] == "ok" and events[-1]["event"] == "completed"
    assert all(event["error"]["type"] == "InputError" for event in events[:-1])


def test_worker_runs_tiled_temporal_job_from_disk_cache_then_resumes(tmp_path):
    stack, _ = make_stack(side=8, epochs=24)
    source, output = tmp_path / "Великий стек.h5", tmp_path / "Мозаїка"
    write_stack(source, stack)
    config = asdict(replace(demo_config(), unwrap_backend="space_time"))
    params = {"stack_path": str(source), "output_dir": str(output), "config": config,
              "tile_config": {"tile_size_m": 120, "halo_m": 100, "min_shared_points": 3},
              "max_memory_mb": .001}
    requests = [{"id": "new", "method": "run_tiled", "params": params},
                {"id": "resume", "method": "run_tiled", "params": {**params, "resume": True}}]
    process = _execute(["worker"], cwd=tmp_path,
                       stdin="\n".join(json.dumps(value, ensure_ascii=False) for value in requests) + "\n")
    events = _events(process)
    for identifier in ("new", "resume"):
        job = [item for item in events if item.get("id") == identifier]
        assert job[-1]["event"] == "completed", job[-1]
    result = read_result(output / "result.h5")
    assert result.metadata["tiling"]["tile_count"] >= 4
    assert result.metadata["tiling"]["accepted_overlap_count"] >= 1
    assert result.metadata["scientific_status"] == "NOT_INDEPENDENTLY_VALIDATED"
    assert (tmp_path / "Мозаїка_input_cache" / "stack.json").is_file()
    assert any(item.get("stage") == "input_cache_reused" for item in events if item.get("id") == "resume")


def test_worker_cancellation_is_terminal_before_reading_input(tmp_path):
    signal = tmp_path / "cancel.signal"
    signal.write_text("cancel", encoding="utf-8")
    request = {"id": "cancel", "method": "run_tiled", "params": {
        "stack_path": str(tmp_path / "not-read.h5"), "output_dir": str(tmp_path / "not-created"),
        "cancel_file": str(signal)}}
    process = _execute(["worker"], cwd=tmp_path, stdin=json.dumps(request) + "\n")
    events = _events(process)
    assert events == [{"id": "cancel", "event": "cancelled", "error": {
        "type": "ProcessingCancelled", "message": "processing cancelled"}}]
    assert not (tmp_path / "not-created").exists()
