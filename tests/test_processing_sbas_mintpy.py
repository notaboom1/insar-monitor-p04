import json
import hashlib
from pathlib import Path
import sys

import pytest

from insar_monitor.processing.mintpy import (
    MintPyAdapterError,
    create_mintpy_template,
    execute_mintpy,
    prepare_mintpy_launch,
    verify_mintpy_outputs,
)
from insar_monitor.processing.sbas import SBASAdapterError, prepare_sbas_network


DATES = ["2020-01-01", "2020-01-13", "2020-01-25"]
PAIRS = [(0, 1), (1, 2), (0, 2)]
ENGINE_BUILD = "c" * 64


def _stack(root: Path):
    run = root / "run_files"
    run.mkdir(parents=True)
    (run / "run_01_overlap_geo2rdr").write_text("true\n")
    (run / "run_02_misreg").write_text("true\n")
    esd = root / "ESD"
    esd.mkdir()
    (esd / "diagnostic.txt").write_text("esd")
    for a, b in PAIRS:
        pair = root / "merged" / "interferograms" / f"{DATES[a].replace('-', '')}_{DATES[b].replace('-', '')}"
        pair.mkdir(parents=True)
        for name in ("filt_fine.int", "filt_fine.cor", "filt_fine.unw", "filt_fine.unw.conncomp"):
            (pair / name).write_bytes(b"raster")
    (root / "reference").mkdir()
    (root / "reference" / "IW2.xml").write_text("metadata")
    (root / "baselines").mkdir()
    (root / "baselines" / "20200101_20200113.txt").write_text("baseline")
    geometry = root / "merged" / "geom_reference"
    geometry.mkdir(parents=True)
    for name in ("hgt.rdr", "lat.rdr", "lon.rdr", "los.rdr", "shadowMask.rdr"):
        (geometry / name).write_bytes(b"geometry")
    return root


def _network(root):
    acquisitions = [
        {"acquisition_id": f"S1-{i}", "date": f"{date}T00:00:00Z"}
        for i, date in enumerate(DATES)
    ]
    baselines = [
        {"date1": DATES[a], "date2": DATES[b], "perpendicular_m": 10.0}
        for a, b in PAIRS
    ]
    return prepare_sbas_network(root, acquisitions, baselines, max_temporal_days=48)


def test_prepares_sbas_graph_only_when_pairs_match_stack(tmp_path, monkeypatch):
    root = _stack(tmp_path / "stack")
    report = _network(root)
    assert report["status"] == "SBAS_GRAPH_READY_FOR_MINTPY"
    assert report["network"]["connected"] is True
    assert report["network"]["cycle_count"] == 1
    assert report["scientific_readiness"] == "NOT_VALIDATED"
    with pytest.raises(SBASAdapterError, match="SBAS_GRAPH_INPUT_INVALID"):
        prepare_sbas_network(root, [
            {"acquisition_id": f"S1-{i}", "date": f"{date}T00:00:00Z"}
            for i, date in enumerate(DATES)
        ], [{"date1": DATES[0], "date2": DATES[1], "perpendicular_m": 10.0}])


def test_mintpy_template_binds_exact_pairs_and_reference(tmp_path):
    root = _stack(tmp_path / "stack")
    report = _network(root)
    record = create_mintpy_template(root, report, tmp_path / "mintpy.cfg", reference_lalo=(52.1, 4.8))
    template = Path(record["template_path"]).read_text(encoding="utf-8")
    assert record["pair_count"] == 3
    assert "mintpy.load.processor = isce" in template
    assert f"mintpy.load.demFile = {root.resolve() / 'merged' / 'geom_reference' / 'hgt.rdr'}" in template
    assert "mintpy.reference.lalo = 52.1, 4.8" in template
    assert record["scientific_readiness"] == "NOT_VALIDATED"


def test_mintpy_rejects_pair_set_different_from_graph(tmp_path):
    root = _stack(tmp_path / "stack")
    report = _network(root)
    report["network"]["edges"].pop()
    with pytest.raises(MintPyAdapterError, match="NETWORK_PRODUCT_SET_MISMATCH"):
        create_mintpy_template(root, report, tmp_path / "mintpy.cfg", reference_lalo=(52.1, 4.8))


def test_mintpy_outputs_require_all_core_products_and_hash_streaming(tmp_path):
    (tmp_path / "inputs").mkdir()
    for name in ("inputs/ifgramStack.h5", "timeseries.h5", "velocity.h5", "temporalCoherence.h5", "maskTempCoh.h5", "inputs/geometryRadar.h5"):
        (tmp_path / name).write_bytes(b"hdf5-placeholder")
    output = verify_mintpy_outputs(tmp_path)
    assert output["artifact_count"] == 6
    assert "inputs/ifgramStack.h5" in output["artifacts"]
    assert output["hdf5_semantic_validation"] == "NOT_RUN"
    (tmp_path / "velocity.h5").write_bytes(b"")
    with pytest.raises(MintPyAdapterError, match="MINTPY_OUTPUTS_INCOMPLETE"):
        verify_mintpy_outputs(tmp_path)


def test_mintpy_rejects_stack_outside_native_inputs_directory(tmp_path):
    """A stale root-level stack must not replace MintPy's native inputs artifact."""
    for name in ("ifgramStack.h5", "timeseries.h5", "velocity.h5", "temporalCoherence.h5", "maskTempCoh.h5"):
        (tmp_path / name).write_bytes(b"hdf5-placeholder")
    with pytest.raises(MintPyAdapterError, match=r"MINTPY_OUTPUTS_INCOMPLETE.*inputs/ifgramStack\.h5"):
        verify_mintpy_outputs(tmp_path)


def test_execute_mintpy_records_structural_outputs_only(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_ENGINE_BUILD_DIGEST", ENGINE_BUILD)
    root = _stack(tmp_path / "stack")
    report = _network(root)
    report_path = tmp_path / "network.json"
    report_path.write_text(json.dumps(report))
    template = tmp_path / "mintpy.cfg"
    receipt = tmp_path / "mintpy-launch.json"
    work = tmp_path / "mintpy-work"

    def fake_supervised(argv, **kwargs):
        log_path = Path(kwargs["log_path"])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if len(argv) == 2 and argv[1] == "--version":
            output = b"Python test runtime\n"
        else:
            output = b"MintPy run complete\n"
            (work / "inputs").mkdir()
            for name in ("inputs/ifgramStack.h5", "timeseries.h5", "velocity.h5", "temporalCoherence.h5", "maskTempCoh.h5", "inputs/geometryRadar.h5"):
                (work / name).write_bytes(b"hdf5-placeholder")
        log_path.write_bytes(output)
        from insar_monitor.processing.supervisor import ProcessResult
        return ProcessResult(0, False, False, str(log_path), hashlib.sha256(output).hexdigest(),
                             len(output), len(output), False, True, 0.01)

    monkeypatch.setattr("insar_monitor.processing.mintpy.run_supervised", fake_supervised)
    monkeypatch.setattr("insar_monitor.processing.launch_contract.run_supervised", fake_supervised)
    prepare_mintpy_launch(root, report, network_report_path=report_path,
        template_path=template, launch_receipt=receipt, work_directory=work,
        reference_lalo=(52.1, 4.8), executable=sys.executable,
        engine_build_digest=ENGINE_BUILD)
    record = execute_mintpy(template, work, stack_root=root, network_report=report,
        network_report_path=report_path, reference_lalo=(52.1, 4.8),
        launch_receipt=receipt, executable=sys.executable,
        engine_build_digest=ENGINE_BUILD)
    assert record["status"] == "SUCCEEDED"
    assert record["scientific_acceptance"] is False
    assert json.loads((work / "mintpy-execution-record.json").read_text())["outputs"]["artifact_count"] == 6


def test_mintpy_launch_receipt_rejects_edited_template(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_ENGINE_BUILD_DIGEST", ENGINE_BUILD)
    root = _stack(tmp_path / "stack")
    report = _network(root)
    report_path = tmp_path / "network.json"
    report_path.write_text(json.dumps(report))
    template = tmp_path / "mintpy.cfg"
    receipt = tmp_path / "mintpy-launch.json"
    work = tmp_path / "mintpy-work"

    def fake_probe(argv, **kwargs):
        log_path = Path(kwargs["log_path"])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        output = b"Python test runtime\n"
        log_path.write_bytes(output)
        from insar_monitor.processing.supervisor import ProcessResult
        return ProcessResult(0, False, False, str(log_path), hashlib.sha256(output).hexdigest(),
                             len(output), len(output), False, True, 0.01)

    monkeypatch.setattr("insar_monitor.processing.launch_contract.run_supervised", fake_probe)
    prepare_mintpy_launch(root, report, network_report_path=report_path,
        template_path=template, launch_receipt=receipt, work_directory=work,
        reference_lalo=(52.1, 4.8), executable=sys.executable,
        engine_build_digest=ENGINE_BUILD)
    template.write_text(template.read_text() + "mintpy.plot = yes\n")
    with pytest.raises(MintPyAdapterError, match="LAUNCH_RECEIPT_INVALID.*MintPy_template"):
        execute_mintpy(template, work, stack_root=root, network_report=report,
            network_report_path=report_path, reference_lalo=(52.1, 4.8),
            launch_receipt=receipt, executable=sys.executable,
            engine_build_digest=ENGINE_BUILD)


def test_mintpy_launch_receipt_rejects_replaced_ifg_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("INSAR_ENGINE_BUILD_DIGEST", ENGINE_BUILD)
    root = _stack(tmp_path / "stack")
    report = _network(root)
    report_path = tmp_path / "network.json"
    report_path.write_text(json.dumps(report))
    template = tmp_path / "mintpy.cfg"
    receipt = tmp_path / "mintpy-launch.json"
    work = tmp_path / "mintpy-work"

    def fake_probe(argv, **kwargs):
        log_path = Path(kwargs["log_path"])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        output = b"Python test runtime\n"
        log_path.write_bytes(output)
        from insar_monitor.processing.supervisor import ProcessResult
        return ProcessResult(0, False, False, str(log_path), hashlib.sha256(output).hexdigest(),
                             len(output), len(output), False, True, 0.01)

    monkeypatch.setattr("insar_monitor.processing.launch_contract.run_supervised", fake_probe)
    prepare_mintpy_launch(root, report, network_report_path=report_path,
        template_path=template, launch_receipt=receipt, work_directory=work,
        reference_lalo=(52.1, 4.8), executable=sys.executable,
        engine_build_digest=ENGINE_BUILD)
    pair = root / "merged" / "interferograms" / "20200101_20200113"
    (pair / "filt_fine.unw").write_bytes(b"replacement at same path and dates")
    with pytest.raises(MintPyAdapterError, match="LAUNCH_RECEIPT_INVALID.*IFG_20200101_20200113"):
        execute_mintpy(template, work, stack_root=root, network_report=report,
            network_report_path=report_path, reference_lalo=(52.1, 4.8),
            launch_receipt=receipt, executable=sys.executable,
            engine_build_digest=ENGINE_BUILD)
