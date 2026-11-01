"""Bounded direct capture of installed SNAP metadata after native ESD execution."""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree as ET
import run_same_platform_snap_control as control
control.control=control.repo/"work"


def worker(root):
    sys.path.insert(0,str(control.repo/"work/jpype-runtime"))
    import jpype
    from insar_monitor.snap_diagnostics import inspect_snap_esd
    from insar_monitor.esd_block_diagnostics import summarize_esd_blocks
    snap=Path(r"C:\Program Files\esa-snap")
    jars=sorted(p for p in snap.rglob("*.jar") if ".install4j" not in p.parts and "esasnappy" not in p.parts)
    jpype.startJVM(str(snap/"jre/bin/server/jvm.dll"),"-Xmx2G","-XX:ActiveProcessorCount=2","-Djava.awt.headless=true","-Duser.language=en","-Duser.country=GB",
        "-Dsnap.home="+str(snap),"-Dhttp.proxyHost=127.0.0.1","-Dhttp.proxyPort=9","-Dhttps.proxyHost=127.0.0.1","-Dhttps.proxyPort=9",classpath=[str(p) for p in jars],convertStrings=True)
    GPF=jpype.JClass("org.esa.snap.core.gpf.GPF")
    registry=GPF.getDefaultInstance().getOperatorSpiRegistry()
    registry.loadOperatorSpis()
    JAI=jpype.JClass("javax.media.jai.JAI").getDefaultInstance()
    JAI.getTileCache().setMemoryCapacity(512*1024**2)
    JAI.getTileScheduler().setParallelism(2)
    HashMap=jpype.JClass("java.util.HashMap")
    File=jpype.JClass("java.io.File")
    ProductIO=jpype.JClass("org.esa.snap.core.dataio.ProductIO")
    Product=jpype.JClass("org.esa.snap.core.datamodel.Product")
    PM=jpype.JClass("com.bc.ceres.core.ProgressMonitor")
    graph=ET.parse(control.control/"ce314/esd.xml")
    products=[]
    for label in ("Reference","Secondary"):
        name=graph.findtext("node[@id='"+label+"']/parameters/file")
        product=ProductIO.readProduct(File(name))
        if product is None:raise ValueError("Native source not readable")
        products.append(product)
    print("Sources read; direct native operators ready",flush=True)
    def parameters(alias,values):
        spi=registry.getOperatorSpi(alias)
        types={d.getName():d.getDataType().getName() for d in spi.getOperatorDescriptor().getParameterDescriptors()}
        params=HashMap()
        for key,value in values.items():
            dtype=types[key]
            if dtype in ("boolean","java.lang.Boolean"):converted=jpype.JBoolean(value=="true")
            elif dtype in ("int","java.lang.Integer"):converted=jpype.JInt(int(value))
            elif dtype in ("double","java.lang.Double"):converted=jpype.JDouble(float(value))
            elif dtype=="java.io.File":converted=File(value)
            elif dtype=="java.lang.String":converted=jpype.JString(value)
            else:raise ValueError("Unsupported native diagnostic parameter type: "+dtype)
            params.put(key,converted)
        return params
    values={p.tag:p.text for p in graph.find("node[@id='Geometry']/parameters")}
    # GPF's array overload builds an unordered source map. Preserve the graph's
    # reference/secondary order explicitly, then verify the resulting band roles.
    ordered_sources=jpype.JClass("java.util.LinkedHashMap")()
    ordered_sources.put("sourceProduct",products[0])
    ordered_sources.put("sourceProduct.1",products[1])
    back_operator=registry.getOperatorSpi("Back-Geocoding").createOperator(parameters("Back-Geocoding",values),ordered_sources)
    back=back_operator.getTargetProduct()
    expected={"i_IW1_VV_mst_10Aug2019","q_IW1_VV_mst_10Aug2019",
        "i_IW1_VV_slv1_22Aug2019","q_IW1_VV_slv1_22Aug2019"}
    if not expected<=set(back.getBandNames()):
        raise ValueError("Native reference/secondary roles differ from retained graph")
    baseline=json.loads((control.control/"ce314/execution.json").read_text(encoding="utf-8"))
    def metadata_node(native):
        elem=ET.Element("MDElem",name=native.getName())
        for attr in native.getAttributes():
            attributes={"name":attr.getName()}
            if attr.getUnit() is not None:attributes["unit"]=attr.getUnit()
            ET.SubElement(elem,"MDATTR",attributes).text=attr.getData().getElemString()
        for child in native.getElements():elem.append(metadata_node(child))
        return elem
    summaries={}
    for estimator in ("Periodogram","Average"):
        attempt=root/estimator
        attempt.mkdir()
        values=dict(baseline["esd_parameters"])
        values.update(esdEstimator=estimator,doNotWriteTargetBands="true")
        sources=HashMap();sources.put("source",back)
        operator=registry.getOperatorSpi("Enhanced-Spectral-Diversity").createOperator(parameters("Enhanced-Spectral-Diversity",values),sources)
        target=operator.getTargetProduct()
        print("Executing native "+estimator,flush=True)
        started=time.time()
        operator.execute(PM.NULL)
        native=target.getMetadataRoot().getElement("Abstracted_Metadata").getElement("ESD Measurement")
        if native is None:raise ValueError("Native ESD metadata absent after execution")
        # Capture native fields after execution; this is a metadata envelope,
        # not a full DIMAP product, fabricated radar band, or processed scene.
        document=ET.Element("Dimap_Document")
        abstract=ET.SubElement(ET.SubElement(ET.SubElement(document,"Dataset_Sources"),"MDElem",name="metadata"),"MDElem",name="Abstracted_Metadata")
        abstract.append(metadata_node(native))
        metadata_path=attempt/"native-metadata.dim"
        ET.ElementTree(document).write(metadata_path,encoding="utf-8",xml_declaration=True)
        imported=inspect_snap_esd(metadata_path)
        identity="IW1_VV_mst_10Aug2019_IW1_VV_slv1_22Aug2019"
        if len(imported["pairs"])!=1 or imported["pairs"][0]["identity"]!=identity:
            raise ValueError("Unexpected ESD pair identity")
        for filename in ("IW1_azimuth_shifts.json","IW1_range_shifts.json",identity+"_azimuth_shift.txt"):
            shared=Path.home()/".snap/var/log"/filename
            if shared.stat().st_mtime<started-2 or shared.stat().st_size>1024**2:
                raise ValueError("Shared native output stale or oversized")
            with (attempt/filename).open("xb") as out:out.write(shared.read_bytes())
        sections=imported["pairs"][0]["sections"]
        blocks=sections["Azimuth_Shift_Per_Block"]["IW1"]
        if {(r["overlapIndex"],r["blockIndex"]) for r in blocks}!={(j,i) for j in range(2) for i in range(10)}:
            raise ValueError("Expected two overlaps and twenty block records")
        summary=summarize_esd_blocks(blocks)
        overall=sections["Overall_Range_Azimuth_Shift"]["IW1"]["azimuthShift"]
        shift=json.loads((attempt/"IW1_azimuth_shifts.json").read_text(encoding="utf-8"))[identity]
        summaries[estimator]={"native_parameters":values,"blocks":blocks,"summary":summary,"per_overlap_summaries":{str(j):summarize_esd_blocks([r for r in blocks if r["overlapIndex"]==j]) for j in range(2)},"native_sections":sections,
            "native_overall_azimuth_shift_pixels":overall,"native_json_shift_pixels":shift,
            "overall_plus_weighted_block_mean_pixels":None if summary["weighted_block_mean_pixels"] is None else overall+summary["weighted_block_mean_pixels"],
            "metadata_minus_native_json_pixels":overall-shift}
        control.atomic_json(attempt/"imported.json",imported)
        control.atomic_json(attempt/"block-stability.json",summaries[estimator])
        print("Captured "+estimator+" block weights and shifts",flush=True)
        operator.dispose()
    dependencies={str(snap/"microwavetbx/modules/eu-esa-microwavetbx-sar-op-sentinel1.jar"):control.file_sha256(snap/"microwavetbx/modules/eu-esa-microwavetbx-sar-op-sentinel1.jar")}
    control.atomic_json(root/"direct-block-diagnostics.json",{
        "status":"NATIVE_ESD_BLOCK_WEIGHTS_CAPTURED_AND_SENSITIVITY_MEASURED_NOT_ACCEPTED",
        "scientific_readiness":"NOT_VALIDATED","methods":summaries,
        "capture_mode":"Installed native operator executed explicitly before reading metadata; no radar output bands",
        "native_module_sha256":dependencies,"jvm_heap_limit_bytes":2*1024**3,"jai_cache_limit_bytes":512*1024**2,"active_processor_count":2,
        "evidence_sha256":{str(p):control.file_sha256(p) for p in root.rglob("*") if p.is_file() and p.name!="direct-native.log"},
        "limitations":["Native block weights and deletion sensitivity are not independent ESD precision or science acceptance.",
            "One pair, two overlaps; float32 metadata rounding retained; two estimators share inputs and processing chain."]})
    back.dispose()
    for p in products:p.dispose()
    jpype.shutdownJVM()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",action="store_true")
    args=parser.parse_args()
    root=control.control/"cd314"
    if args.worker:
        worker(root)
        return
    root.mkdir(exist_ok=False)
    prior=control.control/"ce314"
    baseline=json.loads((prior/"execution.json").read_text(encoding="utf-8"))
    if control.file_sha256(prior/"esd.xml")!=baseline["graph_sha256"]:
        raise ValueError("Retained source graph changed")
    for name,digest in baseline["input_sha256"].items():
        if control.file_sha256(Path(name))!=digest:raise ValueError("Retained source changed")
    result={"status":"FAILED","scientific_readiness":"NOT_VALIDATED","input_sha256":baseline["input_sha256"],
        "network_nodes":[],"limits":{"seconds":900,"output_bytes":16*1024**2,"minimum_free_disk_bytes":512*1024**2},
        "source_graph_sha256":control.file_sha256(prior/"esd.xml"),"script_sha256":control.file_sha256(Path(__file__))}
    with (root/"executed-script.py").open("xb") as snapshot:snapshot.write(Path(__file__).read_bytes())
    start=time.monotonic()
    with (root/"direct-native.log").open("xb") as output:
        process=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),"--worker"],cwd=control.repo,stdout=output,stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                if time.monotonic()-start>900 or control._tree_bytes(root)>16*1024**2 or shutil.disk_usage(root).free<512*1024**2:
                    raise RuntimeError("Direct native diagnostic deadline/output/disk bound reached")
                time.sleep(1)
            if process.returncode!=0:raise RuntimeError("Direct native worker failed; retained log")
            report=json.loads((root/"direct-block-diagnostics.json").read_text(encoding="utf-8"))
            if report["status"]!="NATIVE_ESD_BLOCK_WEIGHTS_CAPTURED_AND_SENSITIVITY_MEASURED_NOT_ACCEPTED":
                raise ValueError("Incomplete direct metadata evidence")
            for name,digest in baseline["input_sha256"].items():
                if control.file_sha256(Path(name))!=digest:raise ValueError("Retained source changed during execution")
            result["status"]="DIRECT_NATIVE_BLOCK_DIAGNOSTIC_COMPLETED_NOT_ACCEPTED"
            result["diagnostic_sha256"]=control.file_sha256(root/"direct-block-diagnostics.json")
        except Exception as error:
            result["error"]=str(error)
        finally:
            if process.poll() is None:
                process.terminate();process.wait(timeout=5)
    result.update(exit_code=process.returncode,elapsed_seconds=round(time.monotonic()-start,3))
    control.atomic_json(root/"execution.json",result)
    print(json.dumps(result))
    if result["status"]=="FAILED":raise SystemExit(1)


if __name__=="__main__":main()
