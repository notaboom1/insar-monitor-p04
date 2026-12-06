"""Opt-in actual Windows bundle, worker, observation, and comparison-route acceptance.

Run with any Windows Python, including the bundle's python/python.exe. The
driver uses only stdlib; all application imports and numerical verification
execute in the private bundled Python with a restricted environment. Its MintPy
fixture is candidate-derived and is not an independent reference. This does not
install software, test NSIS, or claim scientific validation.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import runpy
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


def probe_private_runtime(bundle, *, include_asf_integration=True):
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
    asf_runtime = probe_asf_runtime(bundle)
    if asf_runtime.get("available") and include_asf_integration:
        worker_spec = importlib.util.find_spec("insar_monitor.asf_local_worker")
        if worker_spec is None or worker_spec.origin is None:
            raise ValueError("Bundled ASF worker module is missing")
        integration_script = Path(__file__).with_name("asf_burst2stack_runtime_integration.py").resolve(strict=True)
        run_integration = runpy.run_path(str(integration_script))["run"]
        asf_runtime["burst2stack_real_integration"] = run_integration(
            bundle / "asf_runtime" / "python.exe", Path(worker_spec.origin), timeout=180.0)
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
        "asf_stack_runtime":asf_runtime,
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


def prepare_synthetic_exact_time_input(source_path, output_path):
    """Copy the pinned example arrays into an explicitly synthetic, contracted adapter-smoke input."""
    import h5py
    import numpy as np
    from insar_monitor.processing.native_sbas_io import StackReader, create_native_stack

    source_path = Path(source_path).resolve(strict=True)
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=False)
    geometry_path = output_path.parent / "geometryRadar.h5"
    with StackReader(source_path) as source:
        if source.time_basis != "UTC_DATE":
            raise ValueError("The bundled route fixture must remain the pinned UTC_DATE Fernandina input")
        dates = [str(value) for value in source.dates]
        instants = [f"{value}T00:00:00.000000Z" for value in dates]
        shape = [source.shape[1], source.shape[2]]
        # Observation exports dereference the geometry asset and require real
        # lat/lon datasets. These values exercise that contract only; they are
        # not geographic observations and never qualify as science evidence.
        with h5py.File(geometry_path, "w") as geometry:
            geometry.attrs["acceptance_fixture"] = "synthetic coordinates; no geolocation claim"
            geometry.create_dataset("latitude", data=np.zeros(shape, dtype=np.float64))
            geometry.create_dataset("longitude", data=np.zeros(shape, dtype=np.float64))
        geometry_hash = digest(geometry_path)
        grid = {"kind": "radar_grid_row_column", "product_shape": shape,
            "description": "synthetic route-smoke grid; coordinate values are placeholders"}
        time_contract = {"date_labels": dates, "axis_time_basis": "UTC_INSTANT",
            "acquisition_time_basis": "SYNTHETIC_UTC_MIDNIGHT_FROM_DATE_LABELS",
            "acquisition_instants_utc": instants}
        identity = json.dumps({"grid": grid, "geometry_sha256": geometry_hash,
            "dates": dates, "acquisition_instants_utc": instants},
            sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False)
        contract = {"schema_version": "insar-geometry-time-contract/1",
            "grid_id": hashlib.sha256(identity.encode("utf-8")).hexdigest(), "grid": grid,
            "geometry_asset": {"name": geometry_path.name, "sha256": geometry_hash,
                "bytes": geometry_path.stat().st_size},
            "time": time_contract, "los": {"positive": "toward_satellite"},
            "units": {"displacement": "m", "velocity": "m/year"},
            "mask_semantics": {"component_datum": "synthetic acceptance fixture support"}}
        arrays = source.read_tile(0, source.shape[1])
        create_native_stack(output_path, instants, source.pairs, arrays["displacement_m"], arrays["valid"],
            time_basis="UTC_INSTANT", wavelength_m=source.wavelength_m, keep=source.keep,
            components=arrays.get("components"), coherence=arrays.get("coherence"),
            metadata={"geometry_time_contract": contract,
                "acceptance_fixture": "date labels were promoted to synthetic UTC midnight for route smoke"})
    return {"status": "SYNTHETIC_EXACT_TIME_INPUT_CREATED", "path": str(output_path),
        "input_sha256": digest(output_path), "source_sha256": digest(source_path),
        "geometry_sha256": geometry_hash, "grid_id": contract["grid_id"],
        "date_labels": dates, "acquisition_time_basis": time_contract["acquisition_time_basis"],
        "independent_reference": False, "scientific_acceptance": False}


def prepare_synthetic_mintpy_reference(queue_root, job_id, output_directory, reference_pixel, reference_date):
    """Create a candidate-derived MintPy-shaped adapter fixture; never independent evidence."""
    import h5py
    import numpy as np
    from insar_monitor.desktop_comparison import completed_product_descriptor

    queue_root = Path(queue_root).resolve(strict=True)
    descriptor = completed_product_descriptor(queue_root, job_id, 0)
    if descriptor.get("product_kind") != "sbas" or not descriptor.get("validation_protocol"):
        raise ValueError("The synthetic adapter fixture requires a preregistered completed SBAS candidate")
    job_directory = Path(descriptor["job_directory"])
    completed_result = read_json(job_directory / "result.json")
    product_name = completed_result["products"][0]["directory"]
    native_directory = job_directory / "output" / product_name
    product_directory = Path(output_directory).resolve()
    product_directory.mkdir(parents=True, exist_ok=False)
    with h5py.File(native_directory / "native_sbas.h5", "r") as source:
        series = np.asarray(source["timeseries"], dtype=np.float64)
        velocity = np.asarray(source["velocity"], dtype=np.float64)
        status = np.asarray(source["status"], dtype=np.uint8)
        dates = [value.decode("ascii")[:10] if isinstance(value, bytes) else str(value)[:10]
                 for value in source["dates"]]
    row, column = reference_pixel
    if (not 0 <= row < series.shape[1] or not 0 <= column < series.shape[2]
            or reference_date not in dates):
        raise ValueError("The frozen comparison reference is outside the final SBAS product")
    epoch = dates.index(reference_date)
    rebased_series = (series - series[epoch:epoch+1]
        - series[:, row, column][:, None, None] + series[epoch, row, column])
    rebased_velocity = velocity - velocity[row, column]
    contract = read_json(native_directory / "geometry_time_contract.json")
    contract["spatial_reference"] = {"pixel_row_column": [row, column], "epoch_index": epoch,
        "epoch": reference_date, "physically_stable": "NOT_ESTABLISHED"}
    write_json(product_directory / "geometry_time_contract.json", contract)

    timeseries_path = product_directory / "timeseries.h5"
    with h5py.File(timeseries_path, "w") as handle:
        handle.attrs["UNIT"] = "m"
        handle.attrs["REF_X"] = column
        handle.attrs["REF_Y"] = row
        handle.create_dataset("date", data=np.asarray([value.replace("-", "") for value in dates], dtype="S8"))
        handle.create_dataset("timeseries", data=rebased_series)
    velocity_path = product_directory / "velocity.h5"
    with h5py.File(velocity_path, "w") as handle:
        handle.attrs["UNIT"] = "m/year"
        handle.create_dataset("velocity", data=rebased_velocity)
    mask_path = product_directory / "maskTempCoh.h5"
    with h5py.File(mask_path, "w") as handle:
        handle.create_dataset("mask", data=np.where(status > 0, 1, 0).astype(np.uint8))
    artifact = product_directory / "mintpy-source.py"
    artifact.write_bytes(b"synthetic candidate-derived MintPy adapter fixture; not independent\n")

    contract_path = product_directory / "geometry_time_contract.json"
    file_hashes = {"timeseries": digest(timeseries_path), "velocity": digest(velocity_path),
        "mask": digest(mask_path)}
    engine = {"name": "MintPy", "version": "1.6.2", "repository": "https://github.com/insarlab/MintPy",
        "commit": "1" * 40, "artifact_path": str(artifact), "artifact_sha256": digest(artifact)}
    spatial = contract["spatial_reference"]
    source_hash = hashlib.sha256(b"synthetic acceptance fixture source; not independent").hexdigest()
    configuration_hash = hashlib.sha256(b"synthetic acceptance fixture config; not independent").hexdigest()
    receipt = {"schema_version": "insar-mintpy-sbas-reference-receipt/1", "reference_id": "windows-acceptance-synthetic",
        "source_input_sha256": source_hash, "configuration_sha256": configuration_hash,
        "timeseries_sha256": file_hashes["timeseries"], "velocity_sha256": file_hashes["velocity"],
        "mask_sha256": file_hashes["mask"], "geometry_time_contract_sha256": digest(contract_path),
        "spatial_reference": spatial,
        "engine": {"name": engine["name"], "version": engine["version"],
            "repository": engine["repository"], "commit": engine["commit"],
            "artifact_sha256": engine["artifact_sha256"]}}
    receipt_path = product_directory / "reference_receipt.json"
    write_json(receipt_path, receipt)
    return {"source_kind": "external_sbas_reference", "schema_version": "insar-mintpy-sbas-reference/1",
        "reference_id": receipt["reference_id"], "product_directory": str(product_directory),
        "timeseries_file": timeseries_path.name, "timeseries_sha256": file_hashes["timeseries"],
        "velocity_file": velocity_path.name, "velocity_sha256": file_hashes["velocity"],
        "mask_file": mask_path.name, "mask_sha256": file_hashes["mask"],
        "receipt_file": receipt_path.name, "receipt_sha256": digest(receipt_path),
        "geometry_time_contract_file": contract_path.name,
        "geometry_time_contract_sha256": digest(contract_path),
        "geometry_assets": descriptor["geometry_assets"], "source_input_sha256": source_hash,
        "configuration_sha256": configuration_hash, "spatial_reference": spatial, "engine": engine}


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
    asf_included = manifest.get("asf_stack_runtime_included") is True
    has_asf_runtime = {"asf_runtime/python.exe", "asf_runtime/asf-runtime-manifest.json"} <= seen
    if not asf_included:
        raise ValueError("Windows release payload lacks the required private ASF stack runtime")
    if asf_included != has_asf_runtime:
        raise ValueError("ASF runtime flag and payload inventory disagree")
    if asf_included:
        asf_manifest_path = bundle / "asf_runtime" / "asf-runtime-manifest.json"
        asf_manifest = read_json(asf_manifest_path, limit=16*1024**2)
        descriptor = manifest.get("asf_runtime")
        if (not isinstance(descriptor, dict)
                or digest(asf_manifest_path) != descriptor.get("manifest_sha256")
                or asf_manifest.get("schema_version") != "insar-monitor-asf-runtime/1"
                or asf_manifest.get("upstream_version") != "2.0.3"
                or asf_manifest.get("upstream_commit") != "b5436cea79885bf95bc49114060b906392741917"
                or asf_manifest.get("upstream_source_sha256") != descriptor.get("upstream_source_sha256")
                or asf_manifest.get("license_file_git_blobs") != descriptor.get("license_file_git_blobs")):
            raise ValueError("Bundled ASF runtime identity or manifest hash is invalid")
    elif any(path.startswith("asf_runtime/") for path in seen):
        raise ValueError("Unclaimed ASF runtime files exist in the payload")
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


def probe_asf_runtime(bundle):
    """Smoke-test the separate pinned ASF/GDAL/PROJ interpreter if packaged."""
    bundle = Path(bundle).resolve(strict=True)
    manifest = read_json(bundle/"payload-manifest.json", limit=32*1024**2)
    if manifest.get("asf_stack_runtime_included") is not True:
        return {"available":False,"status":"ASF_PRIVATE_RUNTIME_NOT_BUNDLED",
                "scientific_acceptance":False}
    runtime = bundle/"asf_runtime"
    descriptor = manifest["asf_runtime"]
    environment = restricted_environment()
    library_bin = runtime/"Library"/"bin"
    if not library_bin.is_dir() or not library_bin.resolve().is_relative_to(bundle):
        raise ValueError("Bundled ASF native library directory is missing or escapes the package")
    environment["PATH"] = str(library_bin)+os.pathsep+environment["PATH"]
    environment["GDAL_DATA"] = str(runtime/"Library"/"share"/"gdal")
    environment["PROJ_DATA"] = str(runtime/"Library"/"share"/"proj")
    script = ("import importlib.metadata,json,platform; from osgeo import gdal,osr; "
        "from burst2safe.local2safe import local2safe; from burst2safe.burst2stack import burst2stack; "
        "print(json.dumps({'python_version':platform.python_version(),'burst2safe_version':"
        "importlib.metadata.version('burst2safe'),'gdal_version':gdal.VersionInfo('RELEASE_NAME'),"
        "'proj_version':'.'.join(map(str,(osr.GetPROJVersionMajor(),osr.GetPROJVersionMinor(),"
        "osr.GetPROJVersionMicro()))),'local2safe_callable':callable(local2safe),"
        "'burst2stack_callable':callable(burst2stack)}))")
    completed = subprocess.run([runtime/"python.exe","-I","-B","-c",script],
        env=environment,cwd=bundle,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace",timeout=90,shell=False)
    if completed.returncode:
        raise RuntimeError("Bundled ASF runtime import/GDAL/PROJ smoke test failed")
    try:
        observed = json.loads(completed.stdout.splitlines()[-1])
    except (IndexError,json.JSONDecodeError):
        raise ValueError("Bundled ASF runtime returned no smoke-test record") from None
    expected = {"python_version":descriptor["python_version"],
        "burst2safe_version":descriptor["upstream_version"],
        "gdal_version":descriptor["gdal_version"],"proj_version":descriptor["proj_version"]}
    if (any(observed.get(key)!=value for key,value in expected.items())
            or observed.get("local2safe_callable") is not True
            or observed.get("burst2stack_callable") is not True):
        raise ValueError("Bundled ASF runtime versions differ from its pinned manifest")
    return {"available":True,"status":"ASF_PRIVATE_RUNTIME_IMPORTS_PASSED",
        "upstream_version":observed["burst2safe_version"],"python_version":observed["python_version"],
        "gdal_version":observed["gdal_version"],"proj_version":observed["proj_version"],
        "network_started":False,"scientific_acceptance":False}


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
    try:
        response = opener.open(urllib.request.Request(origin+path,data=payload,headers=headers),timeout=15)
    except urllib.error.HTTPError as exc:
        detail = exc.read(4096).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"HTTP {exc.code} for {path}: {detail or exc.reason}") from exc
    with response:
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
    contracted_input_directory=output/"synthetic-exact-time-input"
    contracted_input_path=contracted_input_directory/"contracted-crop.h5"
    contracted=run_command(prefix+[script,"--internal-contract-input","--bundle-dir",bundle,
        "--source-input",example/"crop.h5","--output-file",contracted_input_path],
        output,"synthetic-exact-time-input",environment,args.timeout_seconds)
    comparison_input=last_json(contracted)
    if comparison_input.get("independent_reference") is not False:
        raise ValueError("The adapter route input was incorrectly represented as independent evidence")
    report["comparison_input_fixture"]={"path":comparison_input["path"],
        "sha256":comparison_input["input_sha256"],"grid_id":comparison_input["grid_id"],
        "source_sha256":comparison_input["source_sha256"],
        "acquisition_time_basis":comparison_input["acquisition_time_basis"],
        "geometry_sha256":comparison_input["geometry_sha256"],
        "derived_from_bundled_example":True,"scientific_acceptance":False}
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
            urllib.request.HTTPCookieProcessor(CookieJar()),LocalRedirectOnly(origin))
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
        contracted_inspection=http(opener,origin,"/api/inspect",{"input":comparison_input["path"]})
        if contracted_inspection["shape"]!=[102,32,32]:
            raise ValueError("Synthetic route input changed the pinned example observation dimensions")
        spec["input"]=comparison_input["path"]
        geometry_contract=contracted_inspection.get("metadata",{}).get("geometry_time_contract")
        if not isinstance(geometry_contract,dict) or not isinstance(geometry_contract.get("grid_id"),str):
            raise ValueError("Bundled Fernandina example has no geometry/time grid identity for comparison preregistration")
        dates=contracted_inspection.get("dates")
        if not isinstance(dates,list) or len(dates)<3:
            raise ValueError("Bundled Fernandina example has too few exact dates for comparison preregistration")
        reference_date=str(dates[0])
        if len(reference_date)==8 and reference_date.isdigit():
            reference_date=f"{reference_date[:4]}-{reference_date[4:6]}-{reference_date[6:8]}"
        elif len(reference_date)>=10:
            reference_date=reference_date[:10]
        if len(reference_date)!=10 or reference_date[4:5]!="-" or reference_date[7:8]!="-":
            raise ValueError("Bundled Fernandina example dates do not provide a canonical YYYY-MM-DD label")
        spec["parameters"]["reference_epoch"]=str(dates[0])
        reference_pixel=[16,16]
        pixels=[[15,15],[15,16],[16,15],reference_pixel]
        policy={"schema_version":"insar-numerical-policy/1","velocity_tolerance_mm_year":.5,
            "displacement_tolerance_mm":1.,"min_common_points":4,
            "frozen_at_utc":((datetime.now(timezone.utc)-timedelta(seconds=60))
                .replace(microsecond=0).isoformat().replace("+00:00","Z"))}
        plan={"schema_version":"insar-sbas-observation-plan/1","plan_id":"windows-acceptance-prepared-sbas",
            "grid_id":geometry_contract["grid_id"],"pixels":pixels,
            "reference_pixel":reference_pixel,"reference_date":reference_date}
        bound=http(opener,origin,"/api/validation-protocol/bind",{
            "specification":spec,"protocol_id":"windows-acceptance-prepared-sbas-v1",
            "policy":policy,"plan":plan})
        spec=bound["normalized_specification"]
        protocol=bound["validation_protocol"]
        # Submit the exact canonical values retained by the immutable protocol.
        policy=protocol["policy"]
        plan=protocol["plan"]
        if spec.get("validation_protocol",{}).get("protocol_sha256")!=protocol.get("protocol_sha256"):
            raise ValueError("The bundled pre-run protocol did not bind to the normalized candidate")
        job=http(opener,origin,"/api/jobs",{"specification":spec,"label":"Windows acceptance: real Fernandina"})
        if job.get("validation_protocol_sha256")!=protocol.get("protocol_sha256"):
            raise ValueError("The actual queue record did not retain the preregistered protocol identity")
        job_id=job["id"];deadline=time.monotonic()+args.timeout_seconds
        while job["state"] not in TERMINAL:
            if process.poll() is not None:raise RuntimeError("Desktop exited while the actual child worker was running")
            if time.monotonic()>=deadline:raise TimeoutError("Real HTTP worker exceeded its deadline")
            time.sleep(.2);job=http(opener,origin,"/api/jobs/"+job_id)
        if job["state"]!="COMPLETED":raise RuntimeError("Actual HTTP worker did not complete; see retained desktop-data receipts")
        job_output=Path(job["output_directory"]).resolve(strict=True)
        if not job_output.is_relative_to((output/"desktop-data").resolve()):
            raise ValueError("Worker output escaped this acceptance run")
        report["validation_protocol"]={"schema_version":protocol["schema_version"],
            "protocol_id":protocol["protocol_id"],"protocol_sha256":protocol["protocol_sha256"],
            "candidate_specification_sha256":protocol["candidate_specification_sha256"],
            "preflight_inventory_sha256":protocol["preflight_inventory_sha256"],
            "bound_before_candidate_submission":True}
        verification=run_command(prefix+[script,"--internal-verify",job_output,"--expected",expected],
            output,"http-job-verification",environment,args.timeout_seconds)
        report["http_worker_job"]=last_json(verification)
        observation_query="?row=16&column=16"
        observation_bundle=http(opener,origin,f"/api/jobs/{job_id}/observations.bundle.json"+observation_query)
        observation_hdf5=http(opener,origin,f"/api/jobs/{job_id}/observations.bundle.h5"+observation_query)
        observation_csv=http(opener,origin,f"/api/jobs/{job_id}/observations.csv"+observation_query)
        if (not isinstance(observation_bundle,dict)
                or observation_bundle.get("schema_version")!="insar-observation-bundle/1"
                or len(observation_bundle.get("epochs",[]))!=36
                or not isinstance(observation_hdf5,bytes) or not observation_hdf5.startswith(b"\x89HDF\r\n\x1a\n")
                or not isinstance(observation_csv,bytes) or b"acquisition_time_utc" not in observation_csv
                or observation_csv.count(b"\n")<36):
            raise ValueError("JSON/HDF5/CSV observation exports did not retain the verified final product")
        report["observation_exports"]={"schema_version":observation_bundle["schema_version"],
            "epochs":len(observation_bundle["epochs"]),
            "json_sha256":hashlib.sha256(json.dumps(observation_bundle,sort_keys=True,
                separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest(),
            "hdf5_sha256":hashlib.sha256(observation_hdf5).hexdigest(),
            "csv_sha256":hashlib.sha256(observation_csv).hexdigest(),
            "final_product_sha256":observation_bundle["product"]["data_artifact"]["sha256"]}
        mintpy_directory=output/"synthetic-mintpy-reference"
        mintpy=run_command(prefix+[script,"--internal-mintpy-fixture","--bundle-dir",bundle,
            "--queue-root",output/"desktop-data/jobs","--job-id",job_id,
            "--output-dir",mintpy_directory,"--reference-row",reference_pixel[0],
            "--reference-column",reference_pixel[1],"--reference-date",reference_date],
            output,"synthetic-mintpy-fixture",environment,args.timeout_seconds)
        mintpy_fixture=last_json(mintpy)
        if mintpy_fixture.get("independent_reference") is not False:
            raise ValueError("Package adapter smoke fixture was incorrectly represented as independent")
        reference=read_json(mintpy_directory/"reference.json")
        comparison=http(opener,origin,"/api/comparisons",{
            "candidate":{"job_id":job_id,"product_index":0},"reference":reference,
            "policy":policy,"plan":plan})
        comparison_id=comparison["id"];deadline=time.monotonic()+args.timeout_seconds
        while comparison.get("state") not in TERMINAL:
            if process.poll() is not None:raise RuntimeError("Desktop exited while the actual comparison worker was running")
            if time.monotonic()>=deadline:raise TimeoutError("External SBAS adapter comparison exceeded its deadline")
            time.sleep(.2);comparison=http(opener,origin,"/api/jobs/"+comparison_id)
        if comparison.get("state")!="COMPLETED":
            raise RuntimeError("The bundled external SBAS comparison worker did not complete")
        comparison_report=http(opener,origin,f"/api/comparisons/{comparison_id}/report")
        if (comparison_report.get("decision")!="NUMERICAL_PASS"
                or comparison_report.get("validation_protocol",{}).get("protocol_sha256")!=protocol["protocol_sha256"]
                or comparison_report.get("reference",{}).get("source_kind")!="external_sbas_reference"):
            raise ValueError("Bundled final-product comparison report did not retain the protocol and MintPy adapter identity")
        report["external_sbas_comparison"]={"status":"SYNTHETIC_ADAPTER_ROUTE_PASSED",
            "job_id":comparison_id,"decision":comparison_report["decision"],
            "report_sha256":comparison_report["report_sha256"],
            "validation_protocol_sha256":comparison_report["validation_protocol"]["protocol_sha256"],
            "reference_id":comparison_report["reference"]["reference_id"],
            "fixture_source":"derived from candidate final product; adapter and queue smoke only",
            "independent_reference":False,"scientific_acceptance":False}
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
    parser.add_argument("--internal-contract-input",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--internal-mintpy-fixture",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--source-input",type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--output-file",type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--queue-root",type=Path,help=argparse.SUPPRESS)
    parser.add_argument("--job-id",help=argparse.SUPPRESS)
    parser.add_argument("--reference-row",type=int,help=argparse.SUPPRESS)
    parser.add_argument("--reference-column",type=int,help=argparse.SUPPRESS)
    parser.add_argument("--reference-date",help=argparse.SUPPRESS)
    parser.add_argument("--expected",type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args(argv)
    if args.internal_probe or args.internal_verify or args.internal_contract_input or args.internal_mintpy_fixture:
        if sys.platform!="win32":raise SystemExit("Internal verification requires actual Windows")
        if args.internal_probe:
            value=probe_private_runtime(args.bundle_dir)
        elif args.internal_verify:
            value=verify_real_job(args.internal_verify,args.expected)
        elif args.internal_contract_input:
            if args.source_input is None or args.output_file is None:
                raise SystemExit("Contracted input verification arguments are incomplete")
            runtime=probe_private_runtime(args.bundle_dir, include_asf_integration=False)
            prepared=prepare_synthetic_exact_time_input(args.source_input,args.output_file)
            value={**prepared,"private_runtime_status":runtime["status"]}
        else:
            if (args.queue_root is None or not args.job_id or args.reference_row is None
                    or args.reference_column is None or not args.reference_date or args.output_dir is None):
                raise SystemExit("MintPy fixture verification arguments are incomplete")
            runtime=probe_private_runtime(args.bundle_dir, include_asf_integration=False)
            reference=prepare_synthetic_mintpy_reference(args.queue_root,args.job_id,args.output_dir,
                (args.reference_row,args.reference_column),args.reference_date)
            descriptor_path=args.output_dir/"reference.json"
            write_json(descriptor_path,reference)
            value={"status":"SYNTHETIC_MINTPY_ADAPTER_FIXTURE_CREATED",
                "private_runtime_status":runtime["status"],"descriptor":str(descriptor_path),
                "descriptor_sha256":digest(descriptor_path),"source":"candidate-derived",
                "independent_reference":False,"scientific_acceptance":False}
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
        "scope":"private runtime, pinned Fernandina regression, preregistered SBAS observations, synthetic MintPy adapter queue/report, and loopback child worker; no physical validation"}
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
