"""Opt-in actual Windows bundle execution, real-data worker and HTTP acceptance.

Run with any Windows Python, including the bundle's python/python.exe. The
driver uses only stdlib; all application imports and numerical verification
execute in the private bundled Python with a restricted environment. This does
not install software, test NSIS, or claim physical/scientific validation.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import importlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CROP_SHA256 = "41faf356e2dd741f4d200b1df733679416606934e31c4f288dbbc590dd62763a"
EXPECTED_SHA256 = "99537dfdc22460abbb37b0fd4e65724133c16dbbb07c2de64e40997b101397db"
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            value.update(block)
    return value.hexdigest()


def read_json(path, limit=8*1024**2):
    path = Path(path)
    if path.stat().st_size > limit:
        raise ValueError("JSON input exceeds the acceptance limit")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def probe_private_runtime(bundle):
    """Called only in the child bundled interpreter, never in the driver."""
    bundle = Path(bundle).resolve(strict=True)
    modules = {}
    for name in ("numpy", "scipy", "h5py", "fastapi", "uvicorn", "defusedxml",
                 "shapely", "pyproj", "tifffile", "insar_monitor.desktop", "isce2_s1._native", "psinsar.native"):
        module = importlib.import_module(name)
        path = Path(module.__file__).resolve(strict=True)
        if not path.is_relative_to(bundle):
            raise ValueError(f"Module {name} escaped the private bundle")
        modules[name] = str(path.relative_to(bundle))
    if sys.platform != "win32" or struct.calcsize("P") != 8 or not sys.flags.isolated:
        raise ValueError("Private runtime must be isolated Windows x86-64")
    if Path(sys.executable).resolve() != (bundle/"python/python.exe").resolve():
        raise ValueError("Unexpected executable identity")
    from isce2_s1._native import backend_info
    from psinsar.native import native_status
    s1, ps = backend_info(), native_status()
    if s1.get("available") is not True or ps.get("available") is not True:
        raise ValueError("Both actual native libraries must load; fallback is not acceptance")
    if not Path(ps["path"]).resolve().is_relative_to(bundle):
        raise ValueError("PS native library escaped the private bundle")
    tide_spec = importlib.util.find_spec("pyTMD")
    tide = {"available": tide_spec is not None, "version": None, "module_path": None}
    if tide_spec is not None:
        module = importlib.import_module("pyTMD")
        tide_path = Path(module.__file__).resolve(strict=True)
        if not tide_path.is_relative_to(bundle):
            raise ValueError("Optional pyTMD module escaped the private bundle")
        tide["version"] = importlib.metadata.version("pyTMD")
        tide["module_path"] = str(tide_path.relative_to(bundle))
    return {"status":"PRIVATE_RUNTIME_OBSERVED", "python":platform.python_version(),
        "executable":str(Path(sys.executable).resolve()), "module_paths":modules,
        "sentinel1_native":s1, "ps_native":ps, "optional_tides":tide,
        "isolated":True, "scientific_acceptance":False}


def verify_real_job(directory, expected):
    """Run receipt validation and frozen-array comparison inside the bundle."""
    import h5py
    import numpy as np
    from insar_monitor.processing.native_sbas_workflow import verify_native_sbas_output
    directory = Path(directory).resolve(strict=True)
    result = read_json(directory/"job.json")
    if (result.get("state") != "COMPLETED" or result.get("scientific_acceptance") is not False
            or result.get("scientific_readiness") != "NOT_VALIDATED"):
        raise ValueError("Integrated job receipt violated the declared acceptance scope")
    products = result.get("products")
    if not isinstance(products,list) or len(products) != 1 or products[0].get("kind") != "sbas":
        raise ValueError("Expected one real SBAS product")
    product = (directory/products[0]["directory"]).resolve(strict=True)
    if not product.is_relative_to(directory):
        raise ValueError("Product escaped its job directory")
    verified = verify_native_sbas_output(product)
    if digest(expected) != EXPECTED_SHA256:
        raise ValueError("Frozen upstream comparison array identity differs")
    with np.load(expected,allow_pickle=False) as frozen,h5py.File(product/"native_sbas.h5") as actual:
        values, wanted = actual["timeseries"][:], frozen["timeseries_m"]
        if values.shape != (36,32,32) or not np.isfinite(values).all():
            raise ValueError("Real product shape or validity differs")
        np.testing.assert_allclose(values,wanted,atol=1e-7,rtol=1e-6)
        maximum = float(np.max(np.abs(values-wanted)))
        counts = verified["run"]["pixel_counts"]
        if counts.get("SOLVED") != 1023 or counts.get("REFERENCE_ANCHOR") != 1:
            raise ValueError("Actual real-data inversion did not solve the declared support")
    return {"status":"REAL_DATA_NUMERICAL_REGRESSION_PASSED", "maximum_absolute_difference_m":maximum,
        "absolute_tolerance_m":1e-7,"relative_tolerance":1e-6,"pixel_counts":counts,
        "product_sha256":verified["run"]["product"]["sha256"],"scientific_acceptance":False}


def verify_payload(bundle):
    manifest = read_json(bundle/"payload-manifest.json",limit=32*1024**2)
    if manifest.get("schema_version") != "insar-monitor-windows-payload/1" or manifest.get("platform") != "windows-x86_64":
        raise ValueError("Unsupported Windows payload manifest")
    records = manifest.get("files",[])
    if not records or len(records)>100000 or sum(item["bytes"] for item in records)>8*1024**3:
        raise ValueError("Payload inventory exceeds the bounded acceptance scope")
    seen = set()
    for item in records:
        name = item["path"]
        path = PurePosixPath(name)
        if (path.is_absolute() or "\\" in name or ":" in name or ".." in path.parts
                or name.casefold() in seen):
            raise ValueError("Unsafe or repeated payload inventory path")
        seen.add(name.casefold())
        actual = bundle.joinpath(*path.parts)
        if (actual.is_symlink() or not actual.is_file() or not actual.resolve().is_relative_to(bundle)
                or actual.stat().st_size != item["bytes"] or digest(actual) != item["sha256"]):
            raise ValueError(f"Payload inventory mismatch: {name}")
    if not {"python/python.exe","insarmonitor.exe"} <= seen:
        raise ValueError("Private Python or native launcher is absent from the inventory")
    return manifest


def restricted_environment():
    environment = os.environ.copy()
    for name in list(environment):
        if name.startswith(("PYTHON", "CONDA")) or name in ("VIRTUAL_ENV","PSINSAR_NATIVE_LIBRARY"):
            environment.pop(name,None)
    system = Path(os.environ["SystemRoot"])
    environment.update(PATH=str(system/"System32"), OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1", PSINSAR_NATIVE="require")
    return environment


def run_command(command, output, label, environment, timeout):
    stdout,stderr = output/f"{label}.stdout.log",output/f"{label}.stderr.log"
    with stdout.open("xb") as out,stderr.open("xb") as err:
        result = subprocess.run([str(x) for x in command],cwd=output,env=environment,
            stdin=subprocess.DEVNULL,stdout=out,stderr=err,shell=False,timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{label} exited {result.returncode}; inspect retained logs")
    return stdout


def last_json(path):
    if Path(path).stat().st_size > 1024**2:
        raise ValueError("Child response exceeded its bounded JSON limit")
    return json.loads(Path(path).read_text(encoding="utf-8").splitlines()[-1])


class LocalRedirectOnly(urllib.request.HTTPRedirectHandler):
    def __init__(self,origin):
        self.origin=origin

    def redirect_request(self,request,fp,code,msg,headers,newurl):
        if not newurl.startswith(self.origin+"/"):
            raise RuntimeError("Local acceptance refused a nonlocal redirect")
        return super().redirect_request(request,fp,code,msg,headers,newurl)


def http(opener,origin,path,body=None):
    payload = None if body is None else json.dumps(body).encode("utf-8")
    headers={"Origin":origin,"X-Insar-Request":"1"}
    if payload is not None:
        headers["Content-Type"]="application/json"
    with opener.open(urllib.request.Request(origin+path,data=payload,headers=headers),timeout=15) as response:
        content=response.read(2*1024**2+1)
        if len(content)>2*1024**2:
            raise ValueError("HTTP acceptance response exceeded its byte limit")
        return json.loads(content) if "application/json" in response.headers.get("Content-Type","") else content


def accept(args,report,output):
    bundle=args.bundle_dir.resolve(strict=True)
    manifest=verify_payload(bundle)
    report["payload"]={"manifest_sha256":digest(bundle/"payload-manifest.json"),
        "files_checked":len(manifest["files"]),"product_version":manifest["product_version"]}
    private=bundle/"python/python.exe"
    prefix=[private,"-I","-B","-u","-X","utf8"]
    script=Path(__file__).resolve()
    environment=restricted_environment()
    probe=run_command(prefix+[script,"--internal-probe","--bundle-dir",bundle],output,"runtime-probe",environment,args.timeout_seconds)
    report["runtime"]=last_json(probe)
    if report["runtime"]["python"] != manifest["python_version"]:
        raise ValueError("Actual private Python version differs from the payload")
    report["inherited_python_configuration_removed"]=True
    report["external_native_library_override_removed"]=True
    example=bundle/"app/insar_monitor/desktop_examples/fernandina"
    reference=args.reference_dir.resolve(strict=True) if args.reference_dir else example
    if not (reference/"expected.npz").is_file():
        raise FileNotFoundError("The required Fernandina fixture is absent from the selected bundle/reference")
    expected=reference/"expected.npz"
    if digest(example/"crop.h5")!=CROP_SHA256 or digest(expected)!=EXPECTED_SHA256:
        raise ValueError("The real example or frozen numerical reference differs from its pinned identity")
    report["real_fixture"]={"crop_sha256":CROP_SHA256,"expected_sha256":EXPECTED_SHA256,
        "reference_source":"bundled" if reference==example else "explicit_or_repository_reference",
        "reference_pixel":[16,16],"reference_epoch":"2014-12-13"}
    unicode_dir=output/"дані з пробілами";unicode_dir.mkdir()
    copied=unicode_dir/"crop.h5";shutil.copyfile(example/"crop.h5",copied)
    parameters={"reference_pixel":[16,16],"reference_epoch":"2014-12-13",
        "uncertainty_mode":"residual_iid","coherence_min":.3}
    spec={"schema_version":"insar-native-job/1","kind":"sbas","input":str(copied),"parameters":parameters}
    spec_path=output/"real-job.json";write_json(spec_path,spec)
    run_command(prefix+["-m","insar_monitor.processing.native_sbas_cli","run-job",spec_path,
        "--output-dir",output/"direct-job"],output,"direct-job",environment,args.timeout_seconds)
    verification=run_command(prefix+[script,"--internal-verify",output/"direct-job","--expected",expected],
        output,"direct-verification",environment,args.timeout_seconds)
    report["direct_bundled_job"]=last_json(verification)
    if digest(copied)!=CROP_SHA256:
        raise ValueError("The job modified its source observations")
    connection=output/"private-connection.json"
    app_arguments=["--no-browser","--connection-file",connection,"--data-directory",output/"desktop-data"]
    uses_launcher=manifest.get("launcher_argument_passthrough") is True
    command=([bundle/"InSARMonitor.exe"] if uses_launcher else prefix+["-m","insar_monitor.desktop"])+app_arguments
    report["launcher_path_tested"]="native_executable_argument_passthrough" if uses_launcher else "private_python_only"
    process=None;opener=None;origin=None;log=None
    shutdown_requested=False
    try:
        log=(output/"desktop-process.log").open("xb")
        process=subprocess.Popen([str(x) for x in command],cwd=output,env=environment,
            stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,shell=False)
        report["native_launcher_automated_execution"]=uses_launcher
        deadline=time.monotonic()+min(60,args.timeout_seconds)
        while not connection.exists():
            if process.poll() is not None:raise RuntimeError("Desktop exited before reporting a local connection")
            if time.monotonic()>=deadline:raise TimeoutError("Desktop startup deadline exceeded")
            time.sleep(.1)
        details=read_json(connection,16384)
        origin=details["origin"];parsed=urllib.parse.urlsplit(origin)
        if (parsed.scheme!="http" or parsed.hostname!="127.0.0.1" or not parsed.port or parsed.path
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Desktop did not bind its documented loopback origin")
        if not details["bootstrap_url"].startswith(origin+"/bootstrap?token="):
            raise ValueError("Unexpected bootstrap location")
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),LocalRedirectOnly(origin))
        http(opener,origin,details["bootstrap_url"][len(origin):])
        capabilities=http(opener,origin,"/api/capabilities")
        if capabilities["queue_status"]["state"]!="RUNNING":raise ValueError("Actual desktop worker queue is not running")
        for kind in ("sentinel1","ps"):
            if capabilities["engines"][kind].get("available") is not True:
                raise ValueError("Desktop native capability differs from the private-runtime probe")
        tides = capabilities["correction_backends"]["solid_earth_tide"]
        observed_tides = report["runtime"]["optional_tides"]
        if tides.get("available") is True:
            if observed_tides.get("available") is not True or observed_tides.get("version") != tides.get("required_version"):
                raise ValueError("Desktop advertised tides without its required bundled pyTMD version")
        elif "solid_earth_tide" in capabilities.get("corrections", []):
            raise ValueError("Desktop advertised an optional tides correction without a capable backend")
        report["optional_tides_acceptance"] = {"advertised": tides.get("available") is True,
            "bundled": observed_tides.get("available") is True, "version": observed_tides.get("version")}
        offered=next(item for item in capabilities["examples"] if item["id"]=="fernandina")
        if Path(offered["input"]).resolve()!=(example/"crop.h5").resolve():
            raise ValueError("HTTP example is not the actual bundled real-data input")
        inspected=http(opener,origin,"/api/inspect",{"input":offered["input"]})
        if inspected["shape"]!=[102,32,32]:raise ValueError("Real example inspection has the wrong support")
        spec["input"]=offered["input"]
        job=http(opener,origin,"/api/jobs",{"specification":spec,"label":"Windows acceptance: real Fernandina"})
        job_id=job["id"];deadline=time.monotonic()+args.timeout_seconds
        while job["state"] not in TERMINAL:
            if process.poll() is not None:raise RuntimeError("Desktop exited while the actual child worker was running")
            if time.monotonic()>=deadline:raise TimeoutError("Real HTTP worker exceeded its deadline")
            time.sleep(.2);job=http(opener,origin,"/api/jobs/"+job_id)
        if job["state"]!="COMPLETED":raise RuntimeError("Actual HTTP worker did not complete; see retained desktop-data receipts")
        job_output=Path(job["output_directory"]).resolve(strict=True)
        if not job_output.is_relative_to((output/"desktop-data").resolve()):
            raise ValueError("Worker output escaped this acceptance run")
        verification=run_command(prefix+[script,"--internal-verify",job_output,"--expected",expected],
            output,"http-job-verification",environment,args.timeout_seconds)
        report["http_worker_job"]=last_json(verification)
        raster=http(opener,origin,f"/api/jobs/{job_id}/map")
        pixel=http(opener,origin,f"/api/jobs/{job_id}/pixel?row=15&column=15")
        if raster.get("kind")!="raster" or len(pixel.get("displacement_mm",[]))!=36:
            raise ValueError("Real product viewer did not expose the actual map and observed trajectory")
        report["http_viewer"]={"map_kind":raster["kind"],"observed_epoch_count":len(pixel["displacement_mm"])}
        if http(opener,origin,"/api/shutdown",{}).get("state")!="SHUTTING_DOWN":
            raise ValueError("Desktop did not acknowledge authenticated shutdown")
        shutdown_requested=True
        process.wait(timeout=30)
        if process.returncode!=0:raise RuntimeError("Desktop/native launcher did not exit cleanly")
        report["clean_http_shutdown"]=True
    finally:
        if process is not None and process.poll() is None:
            if opener is not None and origin and not shutdown_requested:
                try:http(opener,origin,"/api/shutdown",{})
                except Exception:pass
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                report["forced_process_tree_cleanup"]=True
                killer=Path(os.environ["SystemRoot"])/"System32/taskkill.exe"
                subprocess.run([str(killer),"/PID",str(process.pid),"/T","/F"],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,check=False)
                process.wait(timeout=10)
        if log is not None:log.close()
        connection.unlink(missing_ok=True)
    report["status"]="WINDOWS_BUNDLE_RUNTIME_ACCEPTANCE_PASSED"


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir",type=Path)
    parser.add_argument("--output-dir",type=Path)
    parser.add_argument("--reference-dir",type=Path,help="Optional directory containing pinned expected.npz")
    parser.add_argument("--timeout-seconds",type=int,default=300)
    parser.add_argument("--internal-probe",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--internal-verify",type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--expected",type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    if args.internal_probe or args.internal_verify:
        if sys.platform!="win32":raise SystemExit("Internal verification requires actual Windows")
        value=probe_private_runtime(args.bundle_dir) if args.internal_probe else verify_real_job(args.internal_verify,args.expected)
        print(json.dumps(value,ensure_ascii=False,allow_nan=False));return 0
    if args.bundle_dir is None or args.output_dir is None:
        parser.error("--bundle-dir and --output-dir are required")
    if not 1<=args.timeout_seconds<=1800:parser.error("timeout must be 1..1800 seconds")
    output=args.output_dir.absolute();output.mkdir(parents=True,exist_ok=False)
    report={"schema":"native-desktop-windows-acceptance/1","started_utc":datetime.now(timezone.utc).isoformat(),
        "platform":platform.platform(),"windows_execution_observed":sys.platform=="win32",
        "status":"NOT_RUN","scientific_acceptance":False,"scientific_readiness":"NOT_VALIDATED",
        "installer_install_uninstall_tested":False,"default_browser_gui_manual_tested":False,
        "clean_machine_image_verified":False,"native_launcher_automated_execution":False,
        "scope":"actual private runtime, real numerical job, loopback HTTP and child worker; no physical validation"}
    code=1
    try:
        if sys.platform!="win32":
            report.update(status="NOT_RUN",reason_code="ACTUAL_WINDOWS_REQUIRED")
            code=2
        else:
            accept(args,report,output);code=0
    except Exception as exc:
        report.update(status="FAILED",error_type=type(exc).__name__,message=str(exc))
    finally:
        report["finished_utc"]=datetime.now(timezone.utc).isoformat()
        write_json(output/"acceptance.json",report)
    print(json.dumps({"status":report["status"],"report":str(output/"acceptance.json"),
        "scientific_acceptance":False},ensure_ascii=False))
    return code


if __name__=="__main__":
    raise SystemExit(main())
