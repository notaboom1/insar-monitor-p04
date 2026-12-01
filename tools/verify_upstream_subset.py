#!/usr/bin/env python3
"""Developer-only comparisons with pinned pristine ISCE2 numerical sources.

No code from the oracle is imported by the processor. A supplied checkout is
checked against Git objects, or the bundled offline snapshot is checked against
its pinned manifest, before actual C/C++ sources are compiled in a separate
build directory. Python reference functions are extracted without changing
their bodies. The driver does not fetch data, install dependencies or claim
whole-framework/scientific equivalence.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import redirect_stdout
import ctypes
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import textwrap
from types import MethodType, SimpleNamespace
import xml.etree.ElementTree as ET
import zipfile

import numpy as np

PIN = "b7702cfbd571681a133ebc5c3b23a10c78d52706"
PROJECT = Path(__file__).resolve().parents[1]
BUNDLED_REFERENCE = PROJECT/"third_party/isce2_reference"
BUNDLED_METADATA = PROJECT/"third_party/s1_reader_metadata"
SNAPSHOT_MANIFEST_SHA256 = "ad0154c6595d84a701875a41f0b347c88c64a8f6cb8cb8d8d61c4053bf25a447"
READER_PIN = "5a78c32608b493df32ae9c336d85af88b092aab5"
DATASET = {
    "safe_metadata": {
        "name": "S1A_IW_SLC__1SDV_20200511T135117_20200511T135144_032518_03C421_7768.zip",
        "path": "tests/data/S1A_IW_SLC__1SDV_20200511T135117_20200511T135144_032518_03C421_7768.zip",
        "sha256": "da3486fccddb5b9a0373febea85dbcfde897a244a9b10365af7fd303da8f4784",
        "git_blob": "becc3b56707799bb6977f820ca9441b397eeb664",
        "bytes": 2344330,
    },
    "precise_orbit": {
        "name": "S1A_OPER_AUX_POEORB_OPOD_20210318T120818_V20200510T225942_20200512T005942.EOF",
        "path": "tests/data/orbits/S1A_OPER_AUX_POEORB_OPOD_20210318T120818_V20200510T225942_20200512T005942.EOF",
        "sha256": "f8b31e92aa4c7b82be1f1197f69fcfd8db567a874edf16684617a586530c4cab",
        "git_blob": "f41b2f6fd359deb299bb83a8ce6ff4165ab5cd8b",
        "bytes": 4409894,
    },
}
ORBIT_C = "components/isceobj/Util/Library/orbit/src/orbit.c"
HERMITE_C = "components/isceobj/Util/Library/orbit/src/orbitHermite.c"
ORBIT_H = "components/isceobj/Util/Library/orbit/include/orbit.h"
GEOMETRY_H = "components/isceobj/Util/Library/geometry/include/geometry.h"
GPU_ROOT = "components/zerodop/GPUresampslc/"
CARRIER = "components/isceobj/Sensor/TOPS/TOPSSwathSLCProduct.py"
IFG = "contrib/stack/topsStack/generateIgram.py"
COHERENCE = "components/isceobj/TopsProc/runIon.py"
SOURCES = (ORBIT_C, HERMITE_C, ORBIT_H, GEOMETRY_H, CARRIER, IFG, COHERENCE,
    GPU_ROOT+"src/Interpolator.cpp", GPU_ROOT+"src/ResampMethods.cpp",
    GPU_ROOT+"include/Interpolator.h", GPU_ROOT+"include/ResampMethods.h", GPU_ROOT+"include/Constants.h")
SNAPSHOT_ORIGINALS = tuple(p for p in SOURCES if p not in (ORBIT_H,GEOMETRY_H)) + ("LICENSE","LICENSE-2.0.txt")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(command, *, cwd=None):
    result = subprocess.run([str(part) for part in command], cwd=cwd, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"Reference command failed ({result.returncode}): {command!r}\n{result.stdout}\n{result.stderr}")
    return result.stdout


def verified_sources(upstream):
    """Require exact working-tree bytes, not just an untrusted version string."""
    root = Path(upstream).resolve(strict=True)
    manifest_path=root/"PROVENANCE.json"
    if manifest_path.is_file():
        manifest_bytes=manifest_path.read_bytes()
        if hashlib.sha256(manifest_bytes).hexdigest()!=SNAPSHOT_MANIFEST_SHA256:
            raise ValueError("Offline reference snapshot provenance differs from the pinned manifest")
        manifest=json.loads(manifest_bytes)
        if (manifest.get("commit")!=PIN or manifest.get("kind")!="ISCE2_PINNED_APACHE_REFERENCE_SNAPSHOT"
                or set(manifest.get("files",{}))!=set(SNAPSHOT_ORIGINALS)):
            raise ValueError("Offline reference snapshot has an invalid identity or file set")
        result={}
        for relative,expected in manifest["files"].items():
            path=(root/relative).resolve(strict=True)
            if root not in path.parents:
                raise ValueError("Reference source escapes the supplied snapshot")
            data=path.read_bytes()
            actual={"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest(),
                    "git_blob":hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()}
            if actual!=expected:
                raise ValueError("Pristine upstream source was changed: "+relative)
            result[relative]=actual
        result["PROVENANCE.json"]={"sha256":SNAPSHOT_MANIFEST_SHA256,"bytes":len(manifest_bytes)}
        return root,result
    if _run(["git", "-C", root, "rev-parse", "HEAD"]).strip() != PIN:
        raise ValueError("Reference checkout HEAD must be the audited ISCE2 commit " + PIN)
    result = {}
    for relative in SOURCES:
        path = (root/relative).resolve(strict=True)
        if root not in path.parents:
            raise ValueError("Reference source escapes the supplied checkout")
        expected = _run(["git", "-C", root, "rev-parse", PIN+":"+relative]).strip()
        data = path.read_bytes()
        actual = hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
        if expected != actual:
            raise ValueError("Pristine upstream source was changed: " + relative)
        result[relative] = {"git_blob": actual, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return root, result


def extract_python(root, relative, names, namespace):
    """Execute only named unchanged functions; omit framework import wiring."""
    path = root/relative
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    records = {}
    for name in names:
        found = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]
        if len(found) != 1:
            raise ValueError("Reference extraction requires one exact function: " + name)
        node = found[0]
        body = textwrap.dedent(ast.get_source_segment(source, node))
        records[name] = {"file": relative, "first_line": node.lineno, "last_line": node.end_lineno,
                         "extracted_sha256": hashlib.sha256(body.encode()).hexdigest()}
        exec(compile(body, str(path)+"::"+name, "exec"), namespace)
    return records


ORBIT_WRAPPER = r'''
#include "orbit.h"
#ifdef _WIN32
#define EXPORTED __declspec(dllexport)
#else
#define EXPORTED __attribute__((visibility("default")))
#endif
EXPORTED int reference_orbit(int n, double *t, double *p, double *v,
                            int nq, double *q, double *outp, double *outv) {
    if (n < 4 || nq < 1) return -1;
    cOrbit orbit;
    orbit.nVectors = n; orbit.UTCtime = t; orbit.position = p;
    orbit.velocity = v; orbit.basis = WGS84_ORBIT; orbit.yyyymmdd[0] = '\0';
    for (int i=0; i<nq; ++i) {
        int status = interpolateWGS84Orbit(&orbit, q[i], outp+3*i, outv+3*i);
        if (status) return status;
    }
    return 0;
}
'''

SINC_WRAPPER = r'''
#include <cmath>
#include <complex>
#include <vector>
#include "ResampMethods.h"
#include "Constants.h"
#ifdef _WIN32
#define EXPORTED __declspec(dllexport)
#else
#define EXPORTED __attribute__((visibility("default")))
#endif
// Only the array/coordinate ABI adapter is new. Table preparation and complex
// convolution execute the complete pristine ResampMethods/Interpolator files.
extern "C" EXPORTED int reference_sinc(int h, int w, const float *input, int nq,
    const double *rows, const double *cols, const double *doppler, float *output) {
    if (h < 10 || w < 10 || nq < 1) return -1;
    ResampMethods reference;
    reference.prepareMethods(SINC_METHOD);
    std::vector<std::vector<std::complex<float>>> chip(9, std::vector<std::complex<float>>(9));
    for (int q=0; q<nq; ++q) {
        int y=std::floor(rows[q]), x=std::floor(cols[q]);
        if (y<4 || x<4 || y>=h-4 || x>=w-4) return -2;
        double dy=rows[q]-y, dx=cols[q]-x;
        for (int iy=0; iy<9; ++iy) {
            double phase=(iy-4.)*doppler[q];
            std::complex<float> remove(std::cos(phase), -std::sin(phase));
            for (int ix=0; ix<9; ++ix) {
                int k=2*((y+iy-4)*w+x+ix-4);
                chip[iy][ix]=std::complex<float>(input[k],input[k+1])*remove;
            }
        }
        std::complex<float> z=reference.interpolate_cx(chip,5,5,dy,dx,9,9,SINC_METHOD);
        double phase=doppler[q]*dy;
        z*=std::complex<float>(std::cos(phase),std::sin(phase));
        output[2*q]=z.real(); output[2*q+1]=z.imag();
    }
    return 0;
}
'''


def build_reference(upstream, build_directory):
    """Compile original source paths in a developer-only CMake target."""
    output = Path(build_directory).resolve()
    if output == upstream or output in upstream.parents:
        raise ValueError("Use a separate developer build directory, not the upstream checkout or its parent")
    existing=output/"CMakeLists.txt"
    if existing.exists() and "project(ISCE2_REFERENCE_ONLY " not in existing.read_text(encoding="utf-8"):
        raise ValueError("Build directory already belongs to another project")
    output.mkdir(parents=True, exist_ok=True)
    (output/"orbit_adapter.c").write_text(ORBIT_WRAPPER, encoding="utf-8")
    (output/"sinc_adapter.cpp").write_text(SINC_WRAPPER, encoding="utf-8")
    interface=output/"reference_abi/orbit.h"
    interface.parent.mkdir(exist_ok=True)
    interface.write_bytes((PROJECT/"tools/reference_orbit_api.h").read_bytes())
    def quote(path):
        # Bracket arguments preserve spaces, Windows separators and '$'.
        return "[==["+Path(path).as_posix()+"]==]"
    sources = [upstream/p for p in (ORBIT_C, HERMITE_C, GPU_ROOT+"src/Interpolator.cpp", GPU_ROOT+"src/ResampMethods.cpp")]
    includes = [interface.parent,upstream/(GPU_ROOT+"include")]
    cmake = """cmake_minimum_required(VERSION 3.18)
project(ISCE2_REFERENCE_ONLY LANGUAGES C CXX)
set(CMAKE_C_STANDARD 99)
set(CMAKE_CXX_STANDARD 17)
add_library(isce2_reference SHARED orbit_adapter.c sinc_adapter.cpp
""" + "\n".join(quote(p) for p in sources) + ")\n" + "target_include_directories(isce2_reference PRIVATE\n" + "\n".join(quote(p) for p in includes) + ")\n" + "target_compile_definitions(isce2_reference PRIVATE _USE_MATH_DEFINES)\n"
    (output/"CMakeLists.txt").write_text(cmake, encoding="utf-8")
    commands = [["cmake", "-S", output, "-B", output/"build", "-DCMAKE_BUILD_TYPE=Release"],
                ["cmake", "--build", output/"build", "--config", "Release", "--parallel", "2"]]
    logs = []
    for command in commands:
        logs.append(_run(command))
    (output/"build.log").write_text("\n".join(logs), encoding="utf-8")
    filename = "isce2_reference.dll" if sys.platform == "win32" else "libisce2_reference.dylib" if sys.platform == "darwin" else "libisce2_reference.so"
    matches = list((output/"build").rglob(filename))
    if len(matches) != 1:
        raise RuntimeError("Reference build did not produce exactly one shared library")
    return NativeReference(matches[0]), {"commands": [[str(x) for x in c] for c in commands],
        "cmake_version": _run(["cmake", "--version"]).splitlines()[0],
        "binary_sha256": sha256(matches[0]), "build_log_sha256": sha256(output/"build.log"),
        "header_strategy":"New minimal C interface; legacy orbit.h and geometry.h are not copied or compiled",
        "adapter_sha256": {name: sha256(output/name) for name in ("orbit_adapter.c", "sinc_adapter.cpp", "reference_abi/orbit.h")}}


class NativeReference:
    def __init__(self, library):
        self.library = ctypes.CDLL(str(library))
        dp, fp = ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_float)
        self.library.reference_orbit.argtypes = [ctypes.c_int, dp, dp, dp, ctypes.c_int, dp, dp, dp]
        self.library.reference_orbit.restype = ctypes.c_int
        self.library.reference_sinc.argtypes = [ctypes.c_int, ctypes.c_int, fp, ctypes.c_int, dp, dp, dp, fp]
        self.library.reference_sinc.restype = ctypes.c_int

    def orbit(self, times, positions, velocities, query):
        arrays = [np.ascontiguousarray(a, dtype=np.float64) for a in (times, positions, velocities, query)]
        t, p, v, q = arrays
        outp, outv = np.empty((q.size, 3)), np.empty((q.size, 3))
        ptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_double))
        status = self.library.reference_orbit(len(t),ptr(t),ptr(p),ptr(v),q.size,ptr(q),ptr(outp),ptr(outv))
        if status:
            raise ValueError("Pristine orbit reference rejected input, status="+str(status))
        return outp, outv

    def sinc(self, data, rows, cols, doppler=0.):
        data = np.ascontiguousarray(data, np.complex64)
        rows, cols, doppler = [np.ascontiguousarray(x, np.float64).reshape(-1) for x in np.broadcast_arrays(rows,cols,doppler)]
        result = np.empty(rows.size, np.complex64)
        dp = lambda a:a.ctypes.data_as(ctypes.POINTER(ctypes.c_double))
        fp = lambda a:a.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        status = self.library.reference_sinc(*data.shape,fp(data),rows.size,dp(rows),dp(cols),dp(doppler),fp(result))
        if status:
            raise ValueError("Pristine sinc reference rejected input, status="+str(status))
        return result


def complex_metrics(reference, candidate):
    ref, cand = np.asarray(reference, np.complex128), np.asarray(candidate, np.complex128)
    if ref.shape != cand.shape or not np.isfinite(ref).all() or not np.isfinite(cand).all():
        raise ValueError("Comparison arrays must match and be finite")
    difference = np.abs(cand-ref)
    supported = (np.abs(ref)>1e-10) & (np.abs(cand)>1e-10)
    if not supported.any():
        raise ValueError("Complex comparison has no nonzero common phase support")
    phase = np.angle(cand[supported]*np.conj(ref[supported]))
    relative = (np.abs(cand[supported])-np.abs(ref[supported]))/np.abs(ref[supported])
    return {"samples": int(ref.size), "phase_samples": int(supported.sum()),
        "max_complex_error": float(difference.max()), "complex_rmse": float(np.sqrt(np.mean(difference**2))),
        "phase_rmse_rad": float(np.sqrt(np.mean(phase**2))), "max_phase_error_rad": float(np.max(np.abs(phase))),
        "relative_amplitude_rmse": float(np.sqrt(np.mean(relative**2)))}


def _array_hash(array):
    array=np.ascontiguousarray(array)
    return hashlib.sha256(str(array.dtype).encode()+repr(array.shape).encode()+array.tobytes()).hexdigest()


def compare_case(name, algorithm, reference, candidate, limits, *, data_kind="synthetic_signal", relation="matching_operations", detail=None):
    if np.shape(reference) != np.shape(candidate):
        raise ValueError("Reference and candidate arrays must have exactly matching shapes")
    if np.iscomplexobj(reference):
        metrics=complex_metrics(reference,candidate)
    else:
        delta=np.asarray(candidate,np.float64)-np.asarray(reference,np.float64)
        if delta.shape != np.shape(reference) or not np.isfinite(delta).all():
            raise ValueError("Scalar comparison must have matching finite arrays")
        metrics={"samples":int(delta.size),"max_error":float(np.max(np.abs(delta))),"rmse":float(np.sqrt(np.mean(delta**2)))}
    checks={key: bool(metrics[key] <= limit) for key,limit in limits.items()}
    return {"id":name,"algorithm":algorithm,"data_kind":data_kind,"relationship":relation,
        "reference_array_sha256":_array_hash(reference),"candidate_array_sha256":_array_hash(candidate),
        "metrics":metrics,"engineering_limits":limits,"engineering_checks":checks,
        "status":"MEASURED_DIFFERENCE" if not limits else "PASS" if all(checks.values()) else "FAIL",
        "detail":detail or "This is a bounded numerical comparison, not scientific qualification."}


def synthetic_orbit_cases(reference, backend):
    from isce2_s1.orbit import Orbit
    cases=[]
    for name, base in (("nonuniform_local",0.),("nonuniform_posix",1_589_200_000.)):
        t=np.array([-39.,-21.25,-6.5,5.75,23.,48.,76.5,105.])
        p=np.column_stack((7e6*np.cos(t*.001),7e6*np.sin(t*.001),900e3+100*t-.03*t*t))
        v=np.column_stack((-7000*np.sin(t*.001),7000*np.cos(t*.001),100-.06*t))
        query=np.unique(np.r_[t,np.linspace(t[0],t[-1],131),np.nextafter(t[1:-1],-np.inf),np.nextafter(t[1:-1],np.inf)])+base
        times=t+base
        rp,rv=reference.orbit(times,p,v,query)
        for selected in sorted({backend,"python"}):
            cp,cv=Orbit(times,p,v,backend=selected).interpolate(query)
            cases.append(compare_case("orbit_"+name+"_"+selected+"_position","orbit_hermite",rp,cp,{"max_error":2e-7}))
            cases.append(compare_case("orbit_"+name+"_"+selected+"_velocity","orbit_hermite",rv,cv,{"max_error":2e-8}))
    return cases


def _burst(lines=63,samples=79):
    from isce2_s1.models import Burst,RangePolynomial,C
    r0=800e3
    return Burst(0,Path("SYNTHETIC_NO_MEASUREMENT"),0,lines,samples,1_589_200_000.,.002055,
        r0,2.329,299792458/5.405e9,.025,
        RangePolynomial(2*r0/C,(-2310.,380000.,-2.1e7)),
        RangePolynomial(2*r0/C,(84.,-90000.,1.7e6)),np.zeros(lines,np.int32),np.full(lines,samples-1,np.int32))


def _upstream_burst(burst,speed):
    return SimpleNamespace(orbit=SimpleNamespace(interpolateOrbit=lambda *a,**k:SimpleNamespace(getVelocity=lambda:np.array([0.,speed,0.]))),
        sensingMid=burst.sensing_mid,azimuthSteeringRate=burst.steering_rate,radarWavelength=burst.wavelength,
        numberOfSamples=burst.samples,numberOfLines=burst.lines,rangePixelSize=burst.range_pixel_spacing,
        startingRange=burst.starting_range,azimuthTimeInterval=burst.azimuth_interval,
        doppler=burst.doppler,azimuthFMRate=burst.fm_rate)


def carrier_cases(functions,burst,speed,name,*,kind="synthetic_parameters"):
    from isce2_s1.phase import carrier_phase,deramp
    obj=SimpleNamespace()
    obj.computeAzimuthCarrier=MethodType(functions["computeAzimuthCarrier"],obj)
    obj.computeRamp=MethodType(functions["computeRamp"],obj)
    metadata=_upstream_burst(burst,speed)
    rng=np.random.default_rng(8291)
    rows=rng.uniform(0,burst.lines-1,151);cols=rng.uniform(0,burst.samples-1,151)
    cases=[]
    for offset in (0.,-.375,.61):
        expected=obj.computeAzimuthCarrier(metadata,offset=offset,position=(rows,cols))
        actual=carrier_phase(burst,speed,rows+offset,cols)
        cases.append(compare_case(name+"_carrier_offset_"+str(offset),"tops_carrier",expected,actual,
            {"max_error":2e-9},data_kind=kind))
    # A small full-range synthetic signal tile drives the genuine deramp API.
    if burst.samples <= 128:
        data=(rng.normal(size=(13,burst.samples))+1j*rng.normal(size=(13,burst.samples))).astype(np.complex64)
        y=np.arange(13)[:,None]+7.;x=np.arange(burst.samples)[None,:]
        expected=(data*obj.computeRamp(metadata,position=(y,x))).astype(np.complex64)
        cases.append(compare_case(name+"_deramp_tile","tops_deramp",expected,deramp(data,burst,speed,row_offset=7),
            {"max_complex_error":2e-6,"max_phase_error_rad":2e-6}))
        expected=obj.computeAzimuthCarrier(metadata)
        y=np.arange(burst.lines)[:,None];x=np.arange(burst.samples)[None,:]
        cases.append(compare_case(name+"_full_grid","tops_carrier",expected,carrier_phase(burst,speed,y,x),
            {"max_error":2e-9},data_kind=kind))
    return cases


def interferogram_cases(function,root):
    from isce2_s1.phase import interferogram,geometric_phase
    rng=np.random.default_rng(4718);shape=(37,53)
    ref=(rng.normal(size=shape)+1j*rng.normal(size=shape)).astype(np.complex64)
    sec=(rng.normal(size=shape)+1j*rng.normal(size=shape)).astype(np.complex64)
    r1=rng.uniform(-.3,.3,shape).astype(np.float32);r2=rng.uniform(-.3,.3,shape).astype(np.float32)
    # Actual original IO routine, with metadata/GDAL array providers only.
    class Image:
        def load(self,path):pass
        def getWidth(self):return shape[1]
        def getLength(self):return shape[0]
        def setFilename(self,value):pass
        def setWidth(self,value):pass
        def setLength(self,value):pass
        def setAccessMode(self,value):pass
        def renderHdr(self):pass
        def renderVRT(self):pass
    arrays={str(root/"ref.vrt"):ref,str(root/"sec.vrt"):sec}
    function.__globals__.update(isceobj=SimpleNamespace(createSlcImage=Image,createIntImage=Image),
        gdal=SimpleNamespace(GA_ReadOnly=0,Open=lambda name,mode:SimpleNamespace(GetRasterBand=lambda band:SimpleNamespace(ReadAsArray=lambda:arrays[name]))))
    r1.tofile(root/"range1.bin");r2.tofile(root/"range2.bin")
    frame=SimpleNamespace(firstValidSample=3,numValidSamples=45,firstValidLine=2,numValidLines=31)
    mask=np.zeros(shape,bool);mask[2:33,3:48]=True
    spacing=2.329;wavelength=299792458/5.405e9;factor=4*np.pi*spacing/wavelength
    cases=[]
    for flatten in (False,True):
        path=root/("ifg_"+str(flatten)+".bin")
        with redirect_stdout(io.StringIO()):
            function(str(root/"ref"),str(root/"sec"),str(path),str(root/"range1.bin"),str(root/"range2.bin"),factor,frame,flatten=flatten)
        expected=np.fromfile(path,np.complex64).reshape(shape)
        phase=geometric_phase(800e3,np.float64(800e3)+(r2-r1).astype(float)*spacing,wavelength) if flatten else None
        actual,valid=interferogram(ref,sec,valid=mask,flatten_phase=phase)
        if not np.array_equal(valid,mask) or np.any(actual[~mask]!=0) or np.any(expected[~mask]!=0):
            raise AssertionError("Interferogram support convention changed")
        cases.append(compare_case("interferogram_flatten_"+str(flatten),"interferogram_and_flatten_sign",expected[mask],actual[mask],
            {"max_phase_error_rad":4e-5,"relative_amplitude_rmse":4e-7},
            detail="Unmodified topsStack multiply executes ref*conj(sec) and its negative range-offset phase. Equal Sentinel-1 wavelengths; legacy complex64 phase arithmetic limits agreement."))
    return cases


def coherence_cases(function):
    from isce2_s1.filtering import coherence
    rng=np.random.default_rng(991);shape=(47,61)
    phase=.4*rng.normal(size=shape)+np.linspace(-1.2,1.8,shape[1])[None,:]
    ref=np.exp(1j*phase).astype(np.complex64);sec=np.ones(shape,np.complex64)
    mask=np.ones(shape,bool);mask[11:17,25:32]=False
    expected=function(np.where(mask,ref,0),win=5,edge=4)
    actual,valid=coherence(ref,sec,valid=mask,window=(5,5),min_samples=1)
    cases=[compare_case("coherence_unit_amplitude_with_holes","phase_only_coherence_common_domain",expected[valid],actual[valid],
        {"max_error":2e-7},detail="Unmodified runIon.cal_coherence edge=4; unit-amplitude domain only. Upstream zero-invalid versus candidate NaN-invalid is deliberately separate.")]
    ref*=np.exp(rng.normal(size=shape)).astype(np.float32)
    sec*=np.exp(rng.normal(size=shape)).astype(np.float32)
    expected=function(ref*np.conj(sec),win=5,edge=4)
    actual,valid=coherence(ref,sec,window=(5,5),min_samples=1)
    cases.append(compare_case("coherence_variable_amplitude_not_equivalent","weighted_coherence",expected[valid],actual[valid],{},
        relation="different_estimators",detail="Candidate uses complex cross-power normalization; original runIon helper normalizes every input phasor first. This comparison is diagnostic, not an equivalence gate."))
    return cases


def sinc_cases(reference,backend):
    from isce2_s1._native import resample_complex
    shape=(48,64);y,x=np.mgrid[:shape[0],:shape[1]]
    rng=np.random.default_rng(613)
    rows=rng.uniform(6,shape[0]-7,211);cols=rng.uniform(6,shape[1]-7,211)
    cases=[]
    signals=[("constant",np.ones(shape,np.complex64),0.),
             ("slow_phase",np.exp(1j*(.12*y+.08*x)).astype(np.complex64),0.),
             ("high_doppler",np.exp(1j*(2.67*y+.13*x)).astype(np.complex64),2.67),
             ("chirped",np.exp(1j*(.025*y*y+.021*x*x)).astype(np.complex64),0.),
             ("speckle",(rng.normal(size=shape)+1j*rng.normal(size=shape)).astype(np.complex64),0.)]
    for name,signal,doppler in signals:
        for integer in ((True,False) if name in {"slow_phase","speckle"} else (False,)):
            ry,cx=(np.floor(rows),np.floor(cols)) if integer else (rows,cols)
            expected=reference.sinc(signal,ry,cx,doppler)
            actual,valid=resample_complex(signal,ry,cx,doppler=doppler,half_width=4,backend=backend)
            if not valid.all():raise AssertionError("Interior sinc samples unexpectedly lack support")
            limits={"max_complex_error":2e-6,"max_phase_error_rad":2e-6} if integer else {}
            cases.append(compare_case("sinc_"+name+("_integer" if integer else "_fractional"),"complex_sinc",expected,actual,limits,
                relation="integer_sample_identity" if integer else "different_window_table_and_normalization",
                detail="Pristine ISCE2 GPUresampslc CPU C++ sinc primitive: 8 taps, 8192 table phases, cosine window. Candidate: normalized analytic Lanczos. This does not execute CPU Fortran resamp_slc or a CUDA kernel."))
    return cases


def compatibility_cases(reference,functions):
    from isce2_s1.isce2_compat import resample_complex_isce2,phase_only_coherence
    rng=np.random.default_rng(5829);shape=(49,67);y,x=np.mgrid[:shape[0],:shape[1]]
    rows=rng.uniform(4,shape[0]-4.01,377);cols=rng.uniform(4,shape[1]-4.01,377)
    signals=[("constant",np.ones(shape,np.complex64),np.zeros(377)),
        ("chirped",np.exp(1j*(.031*y*y+.012*x*x)).astype(np.complex64),rng.uniform(-2.9,2.9,377)),
        ("speckle",(rng.normal(size=shape)+1j*rng.normal(size=shape)).astype(np.complex64),rng.uniform(-3.,3.,377))]
    cases=[]
    for name,signal,doppler in signals:
        expected=reference.sinc(signal,rows,cols,doppler)
        actual,valid=resample_complex_isce2(signal,rows,cols,doppler=doppler)
        if not valid.all():raise AssertionError("Compatibility sinc lost valid interior support")
        cases.append(compare_case("isce2_compat_sinc_"+name,"isce2_table_sinc_compat",expected,actual,
            {"max_complex_error":5e-6,"max_phase_error_rad":5e-6},
            detail="Optional portable compatibility primitive; same original C++ table, float32 accumulation and explicit Doppler. Bounds/masks are checked separately."))
    signal=(np.exp(rng.normal(size=shape))*np.exp(1j*rng.normal(size=shape))).astype(np.complex64)
    mask=np.ones(shape,bool);mask[15:19,11:20]=False
    for edge in range(5):
        expected=functions["cal_coherence"](np.where(mask,signal,0),win=5,edge=edge)
        actual,valid=phase_only_coherence(signal,valid=mask,window=5,edge=edge)
        cases.append(compare_case("isce2_compat_phase_coherence_edge_"+str(edge),"isce2_phase_only_coherence_compat",
            np.clip(expected[valid],0.,1.),actual[valid],{"max_error":1.2e-7},
            detail="Optional original phase-only estimator and original edge mode; caller masks extend zero-invalid input semantics. Float32 output, NaN invalid, physical-range roundoff clipping."))
    return cases


def _utc(text):
    return datetime.fromisoformat(text.removeprefix("UTC=").replace("Z","+00:00")).replace(tzinfo=timezone.utc).timestamp()


def real_metadata_cases(directory,reference,functions,backend):
    """Use genuine metadata only; the official tiny ZIP has empty TIFFs."""
    from isce2_s1.safe import parse_eof
    from isce2_s1.models import Burst,RangePolynomial,C
    folder=Path(directory).resolve(strict=True)
    provenance={"repository":"https://github.com/isce-framework/s1-reader","commit":READER_PIN,
        "data_kind":"real_metadata_only","contains_slc_samples":False,"files":{}}
    for role,info in DATASET.items():
        path=folder/info["name"]
        if path.stat().st_size!=info["bytes"] or sha256(path)!=info["sha256"]:
            raise ValueError("Real metadata fixture does not match the pinned primary source: "+path.name)
        provenance["files"][role]={**info,"source_url":f"https://github.com/isce-framework/s1-reader/blob/{READER_PIN}/{info['path']}"}
    orbit=parse_eof(folder/DATASET["precise_orbit"]["name"])
    orbit.backend=backend
    # Independent XML extraction checks the actual EOF parser before comparison.
    xml=ET.parse(folder/DATASET["precise_orbit"]["name"]).getroot()
    states=xml.findall(".//OSV")
    times=np.array([_utc(node.findtext("UTC")) for node in states])
    positions=np.array([[float(node.findtext(key)) for key in ("X","Y","Z")] for node in states])
    velocities=np.array([[float(node.findtext(key)) for key in ("VX","VY","VZ")] for node in states])
    if not all(np.array_equal(a,b) for a,b in ((times,orbit.times),(positions,orbit.positions),(velocities,orbit.velocities))):
        raise AssertionError("Production EOF parsing differs from independent XML extraction")
    query=np.linspace(times[0],times[-1],257)
    rp,rv=reference.orbit(times,positions,velocities,query);cp,cv=orbit.interpolate(query)
    cases=[compare_case("actual_S1A_POEORB_position","orbit_hermite",rp,cp,{"max_error":2e-7},data_kind="real_metadata_only"),
           compare_case("actual_S1A_POEORB_velocity","orbit_hermite",rv,cv,{"max_error":2e-8},data_kind="real_metadata_only")]
    with zipfile.ZipFile(folder/DATASET["safe_metadata"]["name"]) as archive:
        tiffs=[entry for entry in archive.infolist() if "/measurement/" in entry.filename and entry.filename.endswith(".tiff")]
        if not tiffs or any(entry.file_size for entry in tiffs):
            raise ValueError("Expected the explicitly metadata-only upstream fixture")
        for entry in sorted(archive.namelist()):
            if "/annotation/" not in entry or "/calibration/" in entry or "-vv-" not in entry or not entry.endswith(".xml"):
                continue
            annotation=ET.fromstring(archive.read(entry))
            swath=annotation.findtext("adsHeader/swath")
            info=annotation.find("imageAnnotation/imageInformation")
            product=annotation.find("generalAnnotation/productInformation")
            timing=annotation.find("swathTiming")
            lines=int(timing.findtext("linesPerBurst"));samples=int(timing.findtext("samplesPerBurst"))
            wavelength=C/float(product.findtext("radarFrequency"))
            fm_nodes=annotation.findall("generalAnnotation/azimuthFmRateList/azimuthFmRate")
            dc_nodes=annotation.findall("dopplerCentroid/dcEstimateList/dcEstimate")
            def polynomial(nodes,when,tag):
                chosen=min(nodes,key=lambda node:abs(_utc(node.findtext("azimuthTime"))-when))
                text=chosen.findtext(tag)
                coefficients=tuple(float(value) for value in text.split()) if text else tuple(float(chosen.findtext("c"+str(i))) for i in range(3))
                return RangePolynomial(float(chosen.findtext("t0")),coefficients)
            bursts=timing.findall("burstList/burst")
            for index in (0,len(bursts)//2,len(bursts)-1):
                start=_utc(bursts[index].findtext("azimuthTime"));dt=float(info.findtext("azimuthTimeInterval"));mid=start+(lines-1)*dt/2
                burst=Burst(index,Path("EMPTY_UPSTREAM_TIFF_NO_SIGNAL"),index*lines,lines,samples,start,dt,
                    C*float(info.findtext("slantRangeTime"))/2,float(info.findtext("rangePixelSpacing")),wavelength,
                    np.deg2rad(float(product.findtext("azimuthSteeringRate"))),polynomial(fm_nodes,mid,"azimuthFmRatePolynomial"),
                    polynomial(dc_nodes,mid,"dataDcPolynomial"),np.array([],np.int32),np.array([],np.int32))
                _,v=reference.orbit(times,positions,velocities,np.array([mid]))
                cases.extend(carrier_cases(functions,burst,float(np.linalg.norm(v[0])),f"actual_S1A_{swath}_burst_{index}",kind="real_metadata_only"))
            provenance.setdefault("annotations",[]).append({"path":entry,"sha256":hashlib.sha256(archive.read(entry)).hexdigest(),
                "swath":swath,"burst_count":len(bursts),"compared_bursts":[0,len(bursts)//2,len(bursts)-1]})
    return cases,provenance


def run_comparison(upstream,build_directory,*,backend="native",s1_reader_data=None):
    from isce2_s1 import _native
    from isce2_s1.acceptance import engine_fingerprint
    root,sources=verified_sources(upstream)
    candidate_lib=_native.select_backend(backend)
    package=Path(_native.__file__).resolve().parent
    candidate_paths=[package/name for name in ("_native.py","orbit.py","models.py","phase.py","filtering.py","isce2_compat.py","safe.py")]
    if candidate_lib is not None:candidate_paths.append(Path(candidate_lib._name).resolve())
    candidate_files={path.name:sha256(path) for path in candidate_paths}
    engine_before=engine_fingerprint()
    native,build=build_reference(root,build_directory)
    namespace={"np":np,"os":os}
    extracted={}
    extracted.update(extract_python(root,CARRIER,["computeAzimuthCarrier","computeRamp"],namespace))
    extracted.update(extract_python(root,IFG,["multiply"],namespace))
    extracted.update(extract_python(root,COHERENCE,["cal_coherence"],namespace))
    cases=synthetic_orbit_cases(native,backend)
    for lines in (63,64):
        cases.extend(carrier_cases(namespace,_burst(lines=lines),7530.,"synthetic_"+str(lines)+"_lines"))
    cases.extend(interferogram_cases(namespace["multiply"],Path(build_directory).resolve()))
    cases.extend(coherence_cases(namespace["cal_coherence"]))
    cases.extend(sinc_cases(native,backend))
    cases.extend(compatibility_cases(native,namespace))
    dataset=None
    if s1_reader_data is not None:
        extra,dataset=real_metadata_cases(s1_reader_data,native,namespace,backend);cases.extend(extra)
    # Guard source races as well as the checkout's initial commit.
    _,after=verified_sources(root)
    if after != sources:raise ValueError("Upstream sources changed during the reference comparison")
    if any(sha256(path)!=candidate_files[path.name] for path in candidate_paths):
        raise ValueError("A compared candidate source/native file changed during reference execution")
    engine_after=engine_fingerprint()
    failed=[case["id"] for case in cases if case["status"]=="FAIL"]
    groups={name:[case["id"] for case in cases if case["algorithm"]==name] for name in sorted({case["algorithm"] for case in cases})}
    report={"schema_version":"1.0","kind":"ISCE2_PRISTINE_SUBSET_REFERENCE_COMPARISON",
        "created_utc":datetime.now(timezone.utc).isoformat(),"upstream_repository":"https://github.com/isce-framework/isce2",
        "upstream_commit":PIN,"execution":{"system":platform.system(),"machine":platform.machine(),"python":platform.python_version(),"candidate_backend":backend},
        "reference_source_mode":"pinned_offline_snapshot" if (root/"PROVENANCE.json").is_file() else "pinned_git_checkout",
        "engine_fingerprint":engine_before,"engine_fingerprint_after":engine_after,
        "engine_changed_during_reference_run":engine_before["sha256"]!=engine_after["sha256"],
        "candidate_compared_files":candidate_files,"harness_sha256":sha256(Path(__file__)),
        "sources":sources,"extracted_python":extracted,"build":build,
        "cases":cases,"engineering_checks_passed":not failed,"failed_cases":failed,"primary_metadata_dataset":dataset,
        "coverage":{"compared_algorithm_groups":groups,
            "different_algorithms":["default fractional Lanczos versus ISCE2 cosine-window table sinc; optional original-table compatibility primitive is compared separately","default complex weighted coherence versus runIon phase-only coherence; optional phase-only compatibility primitive is compared separately","Goldstein filter implementation","tiled ICU driver"],
            "not_compared":["full CPU Fortran resamp_slc","GPU CUDA execution","GDAL/ISCE2 raster IO","TOPS coregistration and ESD on real SLCs","range-Doppler geometry against full topo/geo2rdr","Goldstein/ICU phsig coherence","full scene mosaicking against ISCE2","RAW focusing against ESA IPF","displacement against geodetic observations"],
            "limitations":["Synthetic signal cases remain synthetic; real metadata contains no SLC samples.","Known algorithm differences are reported without pass thresholds.","Tolerance passes apply only to these inputs and mathematical operations."]},
        "scientific_acceptance":False,"full_isce2_equivalence":False,"real_slc_interferometric_validation":False,
        "native_windows_execution_evidence":False}
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream",type=Path,default=BUNDLED_REFERENCE,help="Pinned checkout or the included offline source snapshot (default)")
    parser.add_argument("--build-dir",type=Path,required=True,help="Developer-only build directory; never include it in a runtime bundle")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--backend",choices=("native","python"),default="native")
    parser.add_argument("--s1-reader-data",type=Path,default=BUNDLED_METADATA if BUNDLED_METADATA.is_dir() else None,
                        help="Hash-pinned real metadata fixtures; defaults to the included metadata-only dataset")
    parser.add_argument("--synthetic-only",action="store_true",help="Explicitly omit the optional real-metadata cases")
    args=parser.parse_args(argv)
    report=run_comparison(args.upstream,args.build_dir,backend=args.backend,
                          s1_reader_data=None if args.synthetic_only else args.s1_reader_data)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"report":str(args.output),"cases":len(report["cases"]),"engineering_checks_passed":report["engineering_checks_passed"],
        "measured_differences":sum(case["status"]=="MEASURED_DIFFERENCE" for case in report["cases"]),
        "scientific_acceptance":False,"full_isce2_equivalence":False},indent=2))
    return 0 if report["engineering_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
