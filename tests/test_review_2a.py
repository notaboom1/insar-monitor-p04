"""Synthetic offline regression cases for review D01-D03; no SAR engine."""
import importlib.util
import json
import sys
from pathlib import Path
import pytest
from insar_monitor import cli
from insar_monitor.provenance import atomic_json
from m02_helpers import write_safe


def script(name, monkeypatch):
    root = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(root))
    spec = importlib.util.spec_from_file_location("review_" + name, root / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("target", ["manifest.safe", "new-report.json", "../SYNTHETIC_TEST_ONLY.SAFE/manifest.safe"])
def test_safe_output_cannot_write_inside_input(tmp_path, monkeypatch, target):
    safe = write_safe(tmp_path / "input.safe")
    before = {str(p): p.read_bytes() for p in safe.rglob("*") if p.is_file()}
    output = safe / target
    monkeypatch.setattr(sys, "argv", ["cli", "validate-safe", str(safe), "--output", str(output)])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code != 0
    assert before == {str(p): p.read_bytes() for p in safe.rglob("*") if p.is_file()}


def test_existing_report_preserved(tmp_path, monkeypatch):
    safe = write_safe(tmp_path / "safe")
    report = tmp_path / "report.json"
    report.write_bytes(b"retained evidence")
    monkeypatch.setattr(sys, "argv", ["cli", "validate-safe", str(safe), "--output", str(report)])
    with pytest.raises(SystemExit):
        cli.main()
    assert report.read_bytes() == b"retained evidence"


def test_checkpoint_updates_still_supported(tmp_path):
    p = tmp_path / "checkpoint.json"
    atomic_json(p, {"stage": 1})
    atomic_json(p, {"stage": 2})
    assert json.loads(p.read_text()) == {"stage": 2}


def geometric(tmp_path, monkeypatch):
    runner = script("run_same_platform_geometric_phase", monkeypatch)
    c = runner.control
    monkeypatch.setattr(c, "control", tmp_path)
    monkeypatch.setattr(c, "root", tmp_path)
    prior = tmp_path / "snap-v4"
    prior.mkdir()
    inputs = {}
    for name in ("reference", "secondary", "dem"):
        p = tmp_path / (name + ".bin")
        p.write_bytes(b"SYNTHETIC_TEST_ONLY")
        inputs[name] = str(p)
    (prior / "aoi-patch-diagnostics.json").write_text(json.dumps({"evidence_sha256": {p: c.file_sha256(Path(p)) for p in inputs.values()}}))
    c.graph(prior / "back-geocoding-aoi.xml", [
        ("Reference", "Read", [], {"file": inputs["reference"]}),
        ("Secondary", "Read", [], {"file": inputs["secondary"]}),
        ("BackGeocoding", "Back-Geocoding", ["Reference", "Secondary"], {"externalDEMFile": inputs["dem"]})])
    monkeypatch.setattr(sys, "argv", ["runner"])
    return runner


def test_zero_exit_missing_outputs_fails(tmp_path, monkeypatch):
    runner = geometric(tmp_path, monkeypatch)
    monkeypatch.setattr(runner.control, "run", lambda *a: {"exit_code": 0})
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 1
    result = json.loads((tmp_path / "snap-v5-geometric-phase/execution.json").read_text())
    assert result["status"] == "FAILED"
    assert result["scientific_readiness"] == "NOT_VALIDATED"


@pytest.mark.parametrize("mismatches,compared,expected,code", [(0,10,10,0),(1,10,10,1),(0,5,10,2),(0,0,0,2)])
def test_parent_verification_exit(tmp_path, monkeypatch, mismatches, compared, expected, code):
    m = script("compare_parent_slc_bursts", monkeypatch)
    result = {"status": "EXACT_PARENT_SLC_BURST_SAMPLES_MATCH" if not mismatches else "PARENT_SLC_BURST_SAMPLE_MISMATCH",
              "complex_samples_compared": compared, "expected_complex_samples": expected,
              "mismatching_complex_samples": mismatches, "measurement_bytes_read": 0,
              "measurement_transfer_bytes_upper_bound": 1024}
    monkeypatch.setattr(m, "run", lambda args: result)
    assert m.main(["--output", str(tmp_path / "report.json")]) == code


def dimap(path, prefixes, shape=(2,3)):
    """Tiny synthetic ENVI/DIMAP fixture, not a scientific product."""
    from xml.etree import ElementTree as ET
    data = path.with_suffix(".data"); data.mkdir()
    root = ET.Element("Dimap_Document")
    dims = ET.SubElement(root, "Raster_Dimensions")
    for key, value in {"NCOLS":shape[1],"NROWS":shape[0],"NBANDS":len(prefixes)}.items():
        ET.SubElement(dims,key).text=str(value)
    for index, name in enumerate(prefixes):
        ET.SubElement(ET.SubElement(root,"Spectral_Band_Info"),"BAND_NAME").text=name
        file = ET.SubElement(root,"Data_File")
        ET.SubElement(file,"BAND_INDEX").text=str(index)
        ET.SubElement(file,"DATA_FILE_PATH",href=data.name+"/"+name+".img")
        (data/(name+".img")).write_bytes(b"\0"*(shape[0]*shape[1]*4))
        (data/(name+".hdr")).write_text("ENVI\nsamples = %d\nlines = %d\nbands = 1\ndata type = 4\nbyte order = 0\ninterleave = bsq\nheader offset = 0\n" % (shape[1],shape[0]))
    ET.ElementTree(root).write(path)


STACK = ["i_IW2_VV_mst_TEST", "q_IW2_VV_mst_TEST", "i_IW2_VV_slv1_TEST", "q_IW2_VV_slv1_TEST"]
PHASE = ["i_ifg_TEST", "q_ifg_TEST", "fep_TEST", "topo_TEST"]


@pytest.mark.parametrize("damage", ["missing", "empty", "partial", "stale", "wrong_bands", "wrong_shape", "bad_reference"])
def test_dimap_rejects_incomplete_products(tmp_path, damage):
    import os, time
    from insar_monitor.artifact_helpers import validate_dimap
    start = time.time_ns()
    path = tmp_path/"product.dim"
    if damage != "missing":
        dimap(path, STACK if damage != "wrong_bands" else ["intensity"])
        if damage == "empty": path.write_bytes(b"")
        if damage == "partial": (path.with_suffix(".data")/(STACK[0]+".img")).write_bytes(b"x")
        if damage == "stale": os.utime(path, ns=(1,1))
        if damage == "bad_reference": path.write_text(path.read_text().replace("product.data/", "../"))
    with pytest.raises((ValueError, RuntimeError, OSError)):
        validate_dimap(path,("i_","q_"),started_ns=start, expected_shape=(3,3) if damage=="wrong_shape" else (2,3))


@pytest.mark.parametrize("late_failure", [False, True])
def test_bounded_engine_artifacts_and_late_failure(tmp_path, monkeypatch, late_failure):
    runner = geometric(tmp_path, monkeypatch)
    def engine(*args):
        root = runner.control.root
        dimap(root/"reramped-aoi.dim", STACK, (210,600))
        dimap(root/"corrected-ifg-aoi.dim", PHASE, (210,600))
        return {"exit_code":0}
    monkeypatch.setattr(runner.control,"run",engine)
    if late_failure:
        monkeypatch.setattr(runner,"stage_key", lambda *a: (_ for _ in ()).throw(OSError("test receipt failure")))
        with pytest.raises(SystemExit): runner.main()
    else:
        runner.main()
    result = json.loads((tmp_path/"snap-v5-geometric-phase/execution.json").read_text())
    assert (result["status"] == "FAILED") == late_failure
    assert result["scientific_readiness"] == "NOT_VALIDATED"
    if not late_failure:
        assert len(result["artifact_sha256"]) == 18
        assert set(result["output_sha256"]) == {"reramped-aoi.dim", "corrected-ifg-aoi.dim"}
        assert len(result["stage_key"]) == 64
    # A publish-before-receipt crash must not cause automatic reuse of this owned directory.
    with pytest.raises(FileExistsError): runner.main()


def test_input_json_alias_and_hardlink(tmp_path, monkeypatch):
    import os
    source=tmp_path/"plan.json";source.write_text("{}")
    for output in (source, tmp_path/"alias.json"):
        if output != source: os.link(source,output)
        monkeypatch.setattr(sys,"argv",["cli","prepare-multiburst",str(source),"--output-dir",str(tmp_path/"target"),"--output",str(output)])
        with pytest.raises(SystemExit): cli.main()
        assert source.read_text()=="{}"


def test_no_clobber_concurrent_report(tmp_path, monkeypatch):
    import os
    from insar_monitor.artifact_helpers import new_json
    output=tmp_path/"report.json"
    original=os.link
    def race(src,dst):
        Path(dst).write_bytes(b"concurrent evidence")
        original(src,dst)
    monkeypatch.setattr(os,"link",race)
    with pytest.raises(FileExistsError): new_json(output,{"new":True})
    assert output.read_bytes()==b"concurrent evidence"


@pytest.mark.parametrize("failure", ["unsupported", "incomplete"])
def test_parent_failure_is_nonzero(tmp_path,monkeypatch,failure):
    m=script("compare_parent_slc_bursts",monkeypatch)
    def run(args): raise m.CompareError(failure)
    monkeypatch.setattr(m,"run",run)
    assert m.main(["--output",str(tmp_path/"report.json")])==2


def test_existing_main_cli_mismatch_is_nonzero(tmp_path,monkeypatch):
    from insar_monitor import sample_equality
    source=tmp_path/"a.tiff"; source.write_bytes(b"test only")
    monkeypatch.setattr(sample_equality,"compare_parent_slc_samples",lambda *a:{"mismatching_complex_samples":1})
    monkeypatch.setattr(sys,"argv",["cli","compare-parent-slc-samples",str(source),str(source),"--output",str(tmp_path/"report.json")])
    with pytest.raises(SystemExit) as exc: cli.main()
    assert exc.value.code==1


def test_new_report_is_written(tmp_path, monkeypatch):
    safe=write_safe(tmp_path/"safe")
    target=tmp_path/"new.json"
    monkeypatch.setattr(sys,"argv",["cli","validate-safe",str(safe),"--output",str(target)])
    cli.main()
    assert json.loads(target.read_text())["status"]=="SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED"


def test_windows_case_alias(tmp_path,monkeypatch):
    import os
    if os.name != "nt": pytest.skip("Windows case semantics only")
    safe=write_safe(tmp_path/"safe")
    manifest=safe/"manifest.safe"; before=manifest.read_bytes()
    monkeypatch.setattr(sys,"argv",["cli","validate-safe",str(safe),"--output",str(manifest).upper()])
    with pytest.raises(SystemExit):cli.main()
    assert manifest.read_bytes()==before


def test_continuation_zero_exit_missing_output(tmp_path,monkeypatch):
    m=script("continue_same_platform_snap_control",monkeypatch);c=m.control
    old=tmp_path/"old";old.mkdir()
    secondary=old/"secondary-eof.dim";secondary.write_bytes(b"TEST_ONLY")
    (old/"source-equality.json").write_text(json.dumps({"mismatching_complex_samples":0,"input_sha256":{}}))
    (old/"execution.json").write_text(json.dumps({"orbit_metadata_copy":{"new_dimap_sha256":c.file_sha256(secondary)},"terrain_sha256":{}}))
    c.graph(old/"back-geocoding-aoi.xml",[("BackGeocoding","Back-Geocoding",[],{"externalDEMApplyEGM":"true"}),("Write","Write",["BackGeocoding"],{"file":"unused"})])
    monkeypatch.setattr(c,"root",old);monkeypatch.setattr(c,"control",tmp_path)
    monkeypatch.setattr(c,"run",lambda *a:{"exit_code":0})
    with pytest.raises(SystemExit):m.main()
    assert json.loads((tmp_path/"snap-v4/execution.json").read_text())["status"]=="FAILED"


def test_cli_symlink_input_alias(tmp_path,monkeypatch):
    import os
    safe=write_safe(tmp_path/"safe");alias=tmp_path/"alias"
    try: os.symlink(safe,alias,target_is_directory=True)
    except OSError: pytest.skip("Creating a directory symlink requires local Windows privilege")
    before=(safe/"manifest.safe").read_bytes()
    monkeypatch.setattr(sys,"argv",["cli","validate-safe",str(safe),"--output",str(alias/"new.json")])
    with pytest.raises(SystemExit):cli.main()
    assert (safe/"manifest.safe").read_bytes()==before
    assert not (safe/"new.json").exists()
