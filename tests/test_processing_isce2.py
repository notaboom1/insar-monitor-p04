"""Offline contract tests for the ISCE2 topsStack adapter."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from insar_monitor.processing.isce2 import (
    ISCE2AdapterError,
    build_stack_command,
    discover_run_files,
    execute_stack,
    verify_stack_outputs,
)


def _fixture(tmp_path):
    for name in ("slcs", "orbits", "aux", "work"):
        (tmp_path / name).mkdir()
    for date in ("20200101", "20200113"):
        safe = tmp_path / "slcs" / f"S1A_IW_SLC__1SDV_{date}T010000_{date}T010003_000001_000001_0001.SAFE"
        safe.mkdir()
        (safe / "manifest.safe").write_text("safe")
    (tmp_path / "dem.wgs84").write_bytes(b"dem")
    (tmp_path / "dem.wgs84.xml").write_text("<image/>")
    manifest = {
        "kind": "SAR_INPUT_PREPARATION_MANIFEST_NOT_PROCESSED",
        "status": "INPUTS_VERIFIED",
        "processing_executed": False,
        "engine": {"name": "isce2-topsstack", "version": "2.6.5", "build_digest": "b" * 64},
        "scientific_readiness": "NOT_VALIDATED",
        "preparation_id": "a" * 64,
        "acquisitions": [
            {"acquisition_id": d, "start_utc": f"{d[:4]}-{d[4:6]}-{d[6:]}T01:00:00Z",
             "platform": "Sentinel-1A", "mode": "IW", "direction": "DESCENDING",
             "relative_orbit": 45, "swath": "IW2", "polarization": "VV",
             "burst_layout": ["045_123456_IW2"], "assets": [{"kind": "SLC_BURST"}]}
            for d in ("20200101", "20200113")
        ],
        "master_selection": {"master_acquisition_id": "20200101"},
        "orbits": [{"asset": {"identifier": "orbit"}}],
        "dem": {"asset": {"identifier": "dem"}, "height_reference": "ELLIPSOIDAL_H"},
    }
    return manifest, tmp_path


def test_builds_explicit_nesd_stack_command(tmp_path):
    manifest, root = _fixture(tmp_path)
    command = build_stack_command(
        manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
        aux_directory=root / "aux", dem_file=root / "dem.wgs84",
        work_directory=root / "work", bbox=(51.8, 52.2, 4.6, 5.1),
        workflow="interferogram", connections=2,
    )
    assert command[:2] == ["stackSentinel.py", "-s"]
    assert command[command.index("-C") + 1] == "NESD"
    assert command[command.index("-m") + 1] == "20200101"
    assert command[command.index("-b") + 1] == "51.8 52.2 4.6 5.1"
    assert command[command.index("-c") + 1] == "2"


@pytest.mark.parametrize("master", ["20200101", "20200113"])
def test_selected_reference_matches_native_safe_date_keys(tmp_path, master):
    """Match topsStack's SAFE date keys, including a non-first reference epoch."""
    manifest, root = _fixture(tmp_path)
    manifest["master_selection"]["master_acquisition_id"] = master
    command = build_stack_command(
        manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
        aux_directory=root / "aux", dem_file=root / "dem.wgs84",
        work_directory=root / "work", bbox=(51, 52, 4, 5),
    )
    reference_key = command[command.index("-m") + 1]
    # Native Stack.safeSLC.get_dates() takes fields[5] from a Sentinel-1 SAFE
    # name and creates compact date keys. stackSentinel removes the reference
    # from that list; an ISO date previously raised ValueError at that boundary.
    native_dates = sorted(p.name.split("_")[5][:8] for p in (root / "slcs").glob("*.SAFE"))
    native_dates.remove(reference_key)
    assert reference_key == master
    assert native_dates == sorted({"20200101", "20200113"} - {master})


def test_rejects_missing_assembled_safe_before_engine_launch(tmp_path):
    manifest, root = _fixture(tmp_path)
    next((root / "slcs").glob("*.SAFE")).rename(root / "slcs" / "not-a-safe")
    with pytest.raises(ISCE2AdapterError, match="SAFE_COUNT_MISMATCH"):
        build_stack_command(manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
                            aux_directory=root / "aux", dem_file=root / "dem.wgs84",
                            work_directory=root / "work", bbox=(51, 52, 4, 5))


def test_rejects_engine_mismatch_and_unverified_workflow(tmp_path):
    manifest, root = _fixture(tmp_path)
    manifest["engine"]["name"] = "MintPy"
    with pytest.raises(ISCE2AdapterError, match="ENGINE_IDENTITY_INVALID"):
        build_stack_command(manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
                            aux_directory=root / "aux", dem_file=root / "dem.wgs84",
                            work_directory=root / "work", bbox=(51, 52, 4, 5))
    manifest["engine"]["name"] = "ISCE2"
    with pytest.raises(ISCE2AdapterError, match="WORKFLOW_UNSUPPORTED"):
        build_stack_command(manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
                            aux_directory=root / "aux", dem_file=root / "dem.wgs84",
                            work_directory=root / "work", bbox=(51, 52, 4, 5), workflow="correlation")


def test_rejects_safe_dates_that_do_not_match_prepared_epochs(tmp_path):
    manifest, root = _fixture(tmp_path)
    safe = next((root / "slcs").glob("*20200113*.SAFE"))
    safe.rename(root / "slcs" / safe.name.replace("20200113", "20200201"))
    with pytest.raises(ISCE2AdapterError, match="SAFE_DATE_MISMATCH"):
        build_stack_command(manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
                            aux_directory=root / "aux", dem_file=root / "dem.wgs84",
                            work_directory=root / "work", bbox=(51, 52, 4, 5))


def test_run_files_are_ordered_and_gaps_fail(tmp_path):
    run_dir = tmp_path / "run_files"
    run_dir.mkdir()
    (run_dir / "run_02_second").write_text("true\n")
    (run_dir / "run_01_first").write_text("true\n")
    assert [p.name for p in discover_run_files(tmp_path)] == ["run_01_first", "run_02_second"]
    (run_dir / "run_03_third").write_text("true\n")
    (run_dir / "run_05_gap").write_text("true\n")
    with pytest.raises(ISCE2AdapterError, match="RUN_FILE_SEQUENCE_INVALID"):
        discover_run_files(tmp_path)


def test_output_contract_rejects_incomplete_ifg_pair(tmp_path):
    pair = tmp_path / "merged" / "interferograms" / "20200101_20200113"
    pair.mkdir(parents=True)
    for name in ("filt_fine.int", "filt_fine.cor", "filt_fine.unw"):
        (pair / name).write_bytes(b"present")
    with pytest.raises(ISCE2AdapterError, match="IFG_OUTPUTS_INCOMPLETE"):
        verify_stack_outputs(tmp_path, workflow="interferogram", coregistration="geometry")


def test_execute_runs_generated_scripts_sequentially_and_records(tmp_path, monkeypatch):
    manifest, root = _fixture(tmp_path)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if argv[0] == "stackSentinel.py":
            run_dir = root / "work" / "run_files"
            run_dir.mkdir()
            (run_dir / "run_01_overlap").write_text("true\n")
            (run_dir / "run_02_misreg").write_text("true\n")
        elif argv[0] == "bash":
            pair = root / "work" / "merged" / "interferograms" / "20200101_20200113"
            pair.mkdir(parents=True, exist_ok=True)
            for name in ("filt_fine.int", "filt_fine.cor", "filt_fine.unw", "filt_fine.unw.conncomp"):
                (pair / name).write_bytes(b"native-output")
            esd = root / "work" / "ESD"
            esd.mkdir(exist_ok=True)
            (esd / "diagnostic.txt").write_text("diagnostic")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("insar_monitor.processing.isce2.subprocess.run", fake_run)
    record = execute_stack(
        manifest, slc_directory=root / "slcs", orbit_directory=root / "orbits",
        aux_directory=root / "aux", dem_file=root / "dem.wgs84",
        work_directory=root / "work", bbox=(51, 52, 4, 5), workflow="interferogram",
    )
    assert len(calls) == 3
    assert [Path(call[-1]).name for call in calls[1:]] == ["run_01_overlap", "run_02_misreg"]
    assert record["status"] == "ENGINE_RUN_FILES_COMPLETED_OUTPUTS_STRUCTURALLY_VERIFIED"
    assert record["scientific_readiness"] == "NOT_VALIDATED"
    assert record["output_verification"]["pair_count"] == 1
    assert (root / "work" / "isce2-execution-record.json").is_file()
