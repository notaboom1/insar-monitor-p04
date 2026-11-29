"""Bounded native ESD diagnostic on two offline-assembled same-provider burst pairs."""
from pathlib import Path
import sys,json,subprocess,time,shutil
from xml.etree import ElementTree as ET
import numpy as np
import tifffile
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
sys.path.insert(0,str(REPO/"scripts"))
import run_same_platform_snap_control as c
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import _envi
from insar_monitor.artifact_helpers import validate_dimap, stage_key
from insar_monitor.provenance import atomic_json
OUT=REPO/"work/ce314"
# Every attempt owns its writable SNAP home and sidecar namespace.  Shared
# auxiliary inputs are copied in explicitly and remain read-only evidence.
HOME=OUT/"snap-home"
def run(xml,log,deadline):
    with log.open("xb") as f:
        proc=subprocess.Popen([str(m.GPT),"-J-Xmx2G","-J-Dhttp.proxyHost=127.0.0.1","-J-Dhttp.proxyPort=9","-J-Dhttps.proxyHost=127.0.0.1","-J-Dhttps.proxyPort=9","-J-Duser.home="+str(HOME),"-J-Dsnap.userdir="+str(HOME/".snap"),str(xml),"-c","256M","-q","2"],cwd=OUT,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                used=sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
                if time.monotonic()>deadline or used>2147483648 or shutil.disk_usage(OUT).free<1073741824:raise RuntimeError("Geometry processing bound reached")
                time.sleep(1)
            if proc.returncode:raise RuntimeError("SNAP failed; retained local log "+log.name)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    OUT.mkdir(exist_ok=False); deadline=time.monotonic()+900
    report=dict(status="FAILED",scientific_readiness="NOT_VALIDATED",scope="THREE_BURSTS_PER_DATE_MIXED_PROVIDER_NATIVE_ESD_DIAGNOSTIC_NOT_ACCEPTANCE",steps=[],limits=dict(seconds=900,output_bytes=2147483648),network_nodes=[],input_sha256={})
    try:
        terrain=json.loads((m.ROOT/"terrain-20261014-approved/receipt.json").read_text());dem=Path(terrain["tiff_path"])
        assert m.digest(dem)==terrain["tiff_sha256"]
        report["input_sha256"][str(dem)]=m.digest(dem)
        geoid=Path.home()/".snap/auxdata/dem/egm96/ww15mgh_b.zip"
        geoid_copy=HOME/".snap/auxdata/dem/egm96/ww15mgh_b.zip"; geoid_copy.parent.mkdir(parents=True,exist_ok=True)
        if not geoid_copy.exists():shutil.copyfile(geoid,geoid_copy)
        assert m.digest(geoid)==m.digest(geoid_copy);report["geoid_sha256"]=m.digest(geoid)
        orbits=json.loads((m.ROOT/"orbits/result.json").read_text())
        assembly=json.loads((REPO/"work/cb314/execution.json").read_text())
        equality=json.loads((REPO/"work/cb314/sample-equality.json").read_text())
        assert len(equality)==2 and all(e["mismatching_complex_samples"]==0 for e in equality)
        report["assembly_sample_equality_sha256"]=m.digest(REPO/"work/cb314/sample-equality.json")
        dates=("2019-08-10","2019-08-22");inputs=[]
        for i,date in enumerate(dates):
            safe=Path(assembly["epochs"][i]["safe"]);manifest=safe/"manifest.safe"
            source=OUT/f"s{i}.dim";xml=OUT/f"read{i}.xml"
            report["input_sha256"][str(manifest)]=m.digest(manifest)
            c.graph(xml,[("Read","Read",[],{"file":str(manifest)}),("Write","Write",["Read"],{"file":str(source),"formatName":"BEAM-DIMAP"})]);run(xml,OUT/f"read{i}.log",deadline)
            tiff=next((safe/"measurement").glob("*.tiff"))
            with tifffile.TiffFile(tiff) as tif:raw=tif.pages[0].asarray()
            data=source.with_suffix(".data");a,_=_envi(data/"i_IW1_VV.img",allow_float32=True);b,_=_envi(data/"q_IW1_VV.img",allow_float32=True)
            assert a.shape==b.shape==raw.shape
            mismatch=int(np.count_nonzero((a!=raw.real)|(b!=raw.imag)))
            if mismatch:raise ValueError("SNAP source I/Q mismatch")
            compared=int(raw.size);del raw,a,b
            orbit=next(o for o in orbits["products"] if o["date"]==date)
            eof=m.ROOT/"orbits"/orbit["archive_name"].removesuffix(".zip")
            assert m.digest(eof)==orbit["eof_sha256"]
            target=OUT/f"s{i}-eof.dim";injected=c.inject_original_eof(source,target,eof)
            report["steps"].append(dict(date=date,exact_source_samples_compared=compared,mismatching_samples=mismatch,orbit=injected))
            inputs.append(target);print("Read/equality/EOF complete",date,flush=True)
        params={"demName":"External DEM","externalDEMFile":str(dem),"externalDEMNoDataValue":-32768,"maskOutAreaWithoutElevation":"true","resamplingType":"BISINC_5_POINT_INTERPOLATION","outputRangeAzimuthOffset":"true","outputDerampDemodPhase":"true","disableReramp":"false"}
        esd={"fineWinWidthStr":"128","fineWinHeightStr":"128","fineWinAccAzimuth":"8","fineWinAccRange":"8","fineWinOversampling":"32","xCorrThreshold":"0.1","cohThreshold":"0.3","numBlocksPerOverlap":"10","esdEstimator":"Periodogram","weightFunc":"Inv Quadratic","temporalBaselineType":"Number of images","maxTemporalBaseline":"4","integrationMethod":"L1 and L2","doNotWriteTargetBands":"false","useSuppliedRangeShift":"false","useSuppliedAzimuthShift":"false"}
        xml=OUT/"esd.xml";target=OUT/"esd-stack.dim"
        report["esd_parameters"]=esd
        report["limitations"]=["Estimator settings are diagnostic controls, not independently accepted scientific thresholds.","Three-burst pair with mixed provider second epoch; processing success is not independent phase accuracy.","Native ESD success is not independent phase truth or Kyiv P1.1 acceptance."]
        c.graph(xml,[("Reference","Read",[],{"file":str(inputs[0])}),("Secondary","Read",[],{"file":str(inputs[1])}),("Geometry","Back-Geocoding",["Reference","Secondary"],params),("ESD","Enhanced-Spectral-Diversity",["Geometry"],esd),("Crop","Subset",["ESD"],{"region":"11600,0,800,4494","copyMetadata":"true"}),("Write","Write",["Crop"],{"file":str(target),"formatName":"BEAM-DIMAP"})])
        graph=ET.parse(xml);graph.find("node[@id='ESD']/sources/sourceProduct").tag="source";graph.write(xml,encoding="utf-8",xml_declaration=True)
        report["graph_sha256"]=m.digest(xml);started_ns=time.time_ns();run(xml,OUT/"esd.log",deadline)
        report["artifact_sha256"]=validate_dimap(target,("i_","q_"),started_ns=started_ns,expected_shape=(4494,800))
        report.update(output_dimap_sha256=m.digest(target),parameters=params)
        report["native_shift_files"]={}
        for axis in ("range","azimuth"):
            src=HOME/".snap/var/log"/f"IW1_{axis}_shifts.json";dst=OUT/src.name
            if not src.is_file() or src.stat().st_mtime_ns < started_ns:
                raise ValueError("Fresh run-bound ESD shift sidecar is missing")
            data=json.loads(src.read_text());assert set(data)=={"IW1_VV_mst_10Aug2019_IW1_VV_slv1_22Aug2019"}
            shutil.copyfile(src,dst);report["native_shift_files"][axis]=dict(value_pixels=next(iter(data.values())),sha256=m.digest(dst),graph_sha256=report["graph_sha256"],run_started_ns=started_ns)
        report["stage_key"]=stage_key(xml,report["input_sha256"])
        report["status"]="NATIVE_CALERN_THREE_BURST_ESD_CONTROL_COMPLETED_NOT_SCIENTIFICALLY_ACCEPTED"
    except Exception as exc:report.update(status="FAILED",error_type=type(exc).__name__,error=str(exc))
    atomic_json(OUT/"execution.json",report)
    print(json.dumps({"status":report["status"],"error":report.get("error")}))
    return 1 if report["status"]=="FAILED" else 0
if __name__=="__main__":raise SystemExit(main())
