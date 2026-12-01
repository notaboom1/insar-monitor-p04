#!/usr/bin/env python3
"""Compare ported ICU kernels with exact pinned ISCE3 sources on synthetic inputs.

Developer-only: builds two small local shared libraries using an existing C++17
compiler. The pristine reference gets only a forward declaration replacing the
unused GDAL Raster include, standard headers, and an in-memory test harness.
No network, upstream binary, external SAR processor, or real-data claim.
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent
HARNESS = r'''
#include <algorithm>
#include <cmath>
#include <memory>
#include <stdexcept>
#include <vector>
#ifndef M_PI
#define M_PI 3.141592653589793238462643383279502884
#endif
#include "ICU.h"
#if defined(_WIN32)
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif
#ifdef PORTED_ICU
using label_type = uint32_t;
#else
using label_type = uint8_t;
#endif
extern "C" EXPORT int icu_reference_run(int height, int width,
    const float *phase, const float *coherence, int trees, int branch, unsigned seed,
    float *output, uint32_t *labels, uint8_t *cuts, int8_t *residues) {
    try {
        const size_t n = size_t(height)*width;
        auto tree = std::make_unique<bool[]>(n);
        auto neut = std::make_unique<bool[]>(n);
        auto current = std::make_unique<bool[]>(n);
        std::vector<label_type> raw_labels(n);
        isce3::unwrap::icu::ICU icu;
        icu.numTrees(trees); icu.maxBranchLen(branch);
        icu.initCorrThr(.3f); icu.numBsLines(1); icu.minBsPts(1);
        icu.minCCAreaFrac(0.5f / float(n));
        icu.getResidues(reinterpret_cast<signed char *>(residues),phase,height,width);
        icu.growTrees(tree.get(),reinterpret_cast<const signed char *>(residues),neut.get(),height,width,seed);
        isce3::unwrap::icu::LabelMap map;
        icu.growGrass<false>(output,raw_labels.data(),current.get(),nullptr,nullptr,
                            map,phase,tree.get(),coherence,.3f,height,width);
        for (size_t i=0;i<n;++i) { labels[i]=raw_labels[i];cuts[i]=tree[i]; }
        return 0;
    } catch (...) { return 1; }
}
'''

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def build_library(compiler, source_dir, directory, ported):
    suffix = '.dll' if sys.platform == 'win32' else '.dylib' if sys.platform == 'darwin' else '.so'
    output = directory / ('ported' if ported else 'pristine')
    output = output.with_suffix(suffix)
    harness = directory / ('ported_harness.cpp' if ported else 'pristine_harness.cpp')
    harness.write_text(HARNESS)
    sources = [source_dir/name for name in ('Residue.cpp','Tree.cpp','Grass.cpp')]
    exe = Path(compiler[0]).name.lower()
    if exe in {'cl', 'cl.exe'}:
        command = [*compiler, '/nologo', '/LD', '/EHsc', '/std:c++17', '/O2',
                   '/I'+str(source_dir), *(['/DPORTED_ICU=1'] if ported else []),
                   str(harness), *map(str, sources), '/link', '/OUT:'+str(output)]
    else:
        command = [*compiler, '-std=c++17', '-O2', '-fno-fast-math', '-shared',
                   *([] if sys.platform == 'win32' else ['-fPIC','-fvisibility=hidden']),
                   '-I', str(source_dir), *(['-DPORTED_ICU=1'] if ported else []),
                   str(harness), *map(str, sources), '-o', str(output)]
    result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=180)
    (directory/('ported-build.log' if ported else 'pristine-build.log')).write_text(result.stdout+result.stderr)
    if result.returncode:
        raise RuntimeError(f'C++ build failed: {result.stderr[-4000:]}')
    library = ctypes.CDLL(str(output))
    function = library.icu_reference_run
    float_p = ctypes.POINTER(ctypes.c_float)
    function.argtypes = [ctypes.c_int,ctypes.c_int,float_p,float_p,ctypes.c_int,ctypes.c_int,
                         ctypes.c_uint,float_p,ctypes.POINTER(ctypes.c_uint32),
                         ctypes.POINTER(ctypes.c_uint8),ctypes.POINTER(ctypes.c_int8)]
    function.restype = ctypes.c_int
    return library, command

def run(library, phase, coherence, trees, branch, seed):
    phase = np.ascontiguousarray(phase, np.float32)
    coherence = np.ascontiguousarray(coherence, np.float32)
    output = np.zeros_like(phase)
    labels = np.zeros(phase.shape,np.uint32)
    cuts = np.zeros(phase.shape,np.uint8)
    residue = np.zeros(phase.shape,np.int8)
    f = ctypes.POINTER(ctypes.c_float)
    status = library.icu_reference_run(*phase.shape,phase.ctypes.data_as(f),coherence.ctypes.data_as(f),
        trees,branch,seed,output.ctypes.data_as(f),labels.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
        cuts.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),residue.ctypes.data_as(ctypes.POINTER(ctypes.c_int8)))
    if status:
        raise RuntimeError(f'Kernel test harness failed with status {status}')
    return {'phase':output,'components':labels,'branch_cuts':cuts,'residues':residue}

def fixtures():
    y,x = np.mgrid[:64,:96]
    ramp = np.angle(np.exp(1j*(.11*y+.17*x)))
    dipole = np.angle(np.exp(1j*(np.arctan2(y-21.5,x-35.5)-np.arctan2(y-42.5,x-60.5))))
    yield 'multifringe_ramp',ramp,np.full(ramp.shape,.9),7,32,0
    yield 'two_residue_dipole',dipole,np.full(ramp.shape,.9),5,32,11
    phase=np.arctan2(y-31.5,x-47.5)
    mask=(x-47.5)**2+(y-31.5)**2>64
    yield 'winding_masked_hole',np.where(mask,phase,0.),np.where(mask,.9,-1.),3,64,4
    rng=np.random.default_rng(20261130)
    noisy=np.angle(np.exp(1j*(.11*y+.17*x+rng.normal(0,.7,y.shape))))
    yield 'noisy_multiple_residues',noisy,np.full(ramp.shape,.9),7,32,6
    phase=np.array([[0.,.3,.4,.1],[.8,.6,.7,.7]])*2*np.pi
    yield 'upstream_buckley_residue_example',phase,np.ones(phase.shape),1,16,0

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir',type=Path)
    parser.add_argument('--cxx',help='Existing compiler command, for example c++ or cl')
    args=parser.parse_args(argv)
    directory=(args.build_dir or ROOT.parents[1]/'build'/'icu-reference').resolve()
    directory.mkdir(parents=True,exist_ok=True)
    compiler=shlex.split(args.cxx or os.environ.get('CXX') or ('cl' if sys.platform=='win32' else 'c++'))
    if not compiler or shutil.which(compiler[0]) is None:
        parser.error('An existing C++17 compiler is required for this developer comparison')
    manifest=json.loads((ROOT/'upstream'/'manifest.json').read_text())
    pristine=directory/'pristine-src';pristine.mkdir(exist_ok=True)
    for item in manifest['files']:
        name=Path(item['path']).name
        if sha(ROOT/'upstream'/name)!=item['sha256']:
            raise RuntimeError('Pinned source hash mismatch: '+name)
        shutil.copyfile(ROOT/'upstream'/name,pristine/name)
    header=pristine/'ICU.h'
    text=header.read_text().replace('#include <isce3/io/Raster.h> // isce3::io::Raster',
        '#include <algorithm>\n#include <cmath>\n#include <stdexcept>\n'
        '#ifndef M_PI\n#define M_PI 3.141592653589793238462643383279502884\n#endif\n'
        'namespace isce3::io { class Raster; }')
    header.write_text(text)
    reference,reference_command=build_library(compiler,pristine,directory,False)
    ported,ported_command=build_library(compiler,ROOT/'src',directory,True)
    results=[]
    for name,phase,coherence,trees,branch,seed in fixtures():
        expected=run(reference,phase,coherence,trees,branch,seed)
        actual=run(ported,phase,coherence,trees,branch,seed)
        fields={key:bool(np.array_equal(expected[key],actual[key])) for key in expected}
        if not all(fields.values()):
            raise AssertionError(f'Ported kernel differs from pristine source in {name}: {fields}')
        results.append({'name':name,'shape':list(phase.shape),'exact_equal':fields,
                        'residues':int(np.count_nonzero(expected['residues'])),
                        'branch_cut_pixels':int(np.count_nonzero(expected['branch_cuts']))})
    report={'kind':'SYNTHETIC_PINNED_ICU_KERNEL_COMPARISON','created_utc':datetime.now(timezone.utc).isoformat(),
            'upstream_commit':manifest['commit'],'source_hashes_verified':True,
            'reference_adaptations':['unused GDAL include replaced by forward declaration','standard C++ portability headers','in-memory test harness'],
            'scope':'Raw residue/tree/grass kernels; adapter mask/gauge/grounding extensions tested separately',
            'commands':[reference_command,ported_command],'cases':results,
            'real_sentinel1_validation':False,'scientific_acceptance':False}
    path=directory/'icu-upstream-comparison.json'
    path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'passed':len(results),'report':str(path),'scientific_acceptance':False}))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
