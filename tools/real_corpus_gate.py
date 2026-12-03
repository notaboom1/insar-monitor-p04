#!/usr/bin/env python3
"""Offline, fail-closed matrix runner for *real* Sentinel-1/ISCE2 comparisons.

All comparisons use tools/compare_reference.py's hashed-array checks. The
matrix verifies explicitly requested mission/workflow coverage, never accepts
synthetic fixtures, and never self-certifies an IPF-equivalent result.
"""
from __future__ import annotations

import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys

from compare_reference import compare, ComparisonError, _hash

_VALID = {'S1A','S1B','S1C','S1D'}
# Other ISCE capabilities are evaluated by acceptance.py's typed run policy;
# this matrix tool supports only workflows measured by compare_reference.py.
_WORKFLOWS = {'slc_pair','three_swath_scene','multidate_stack','raw_focusing'}


def _read_json(path):
    p = Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size > 2*1024*1024:
        raise ComparisonError('Matrix input must be a regular JSON file <=2 MiB')
    def pairs(items):
        result = {}
        for name,value in items:
            if name in result:
                raise ComparisonError('Duplicate JSON key in matrix')
            result[name] = value
        return result
    data=json.loads(p.read_text(encoding='utf-8'),object_pairs_hook=pairs)
    if not isinstance(data,dict):
        raise ComparisonError('Expected a matrix JSON object')
    return data


def _member(base,path):
    if not isinstance(path,str) or not path or Path(path).is_absolute() or '\\' in path or ':' in path:
        raise ComparisonError('Matrix comparison path must be an ordinary relative path')
    bits = Path(path).parts
    if not bits or any(x in {'.','..'} for x in bits):
        raise ComparisonError('Unsafe path in matrix')
    target=(base/path).resolve(strict=True)
    if base not in target.parents:
        raise ComparisonError('Matrix path escapes its directory')
    return target


def run_matrix(path):
    source=Path(path).resolve(strict=True)
    data=_read_json(source)
    if (set(data)!={'schema_version','kind','required_coverage','comparisons'}
            or data['schema_version']!='1.0' or data['kind']!='ISCE2_S1_REAL_REFERENCE_MATRIX'):
        raise ComparisonError('Unsupported matrix schema')
    coverage=data['required_coverage']
    entries=data['comparisons']
    if (not isinstance(coverage,list) or not coverage or len(coverage)>24
            or not isinstance(entries,list) or not entries or len(entries)>96):
        raise ComparisonError('Nonempty bounded coverage and comparisons are required')
    requested=set()
    for r in coverage:
        if not isinstance(r,dict) or set(r)!={'platform','workflow'} or r['platform'] not in _VALID or r['workflow'] not in _WORKFLOWS:
            raise ComparisonError('Invalid matrix coverage request')
        key=(r['platform'],r['workflow'])
        if key in requested:
            raise ComparisonError('Duplicate matrix coverage request')
        requested.add(key)
    results=[]
    covered=set()
    for row in entries:
        if (not isinstance(row,dict) or set(row)!={'platform','workflow','manifest','thresholds'}
                or row['platform'] not in _VALID or row['workflow'] not in _WORKFLOWS):
            raise ComparisonError('Invalid matrix entry')
        key=(row['platform'],row['workflow'])
        if key not in requested:
            raise ComparisonError('Unexpected matrix platform/workflow (undeclared coverage)')
        manifest=_member(source.parent,row['manifest'])
        limits=_member(source.parent,row['thresholds'])
        m=_read_json(manifest)
        if m.get('data_kind')!='real_scene':
            raise ComparisonError('Real parity corpus cannot contain synthetic fixtures')
        criteria=_read_json(limits)
        if not criteria:
            raise ComparisonError('Numerical limits must be explicitly predeclared')
        result=compare(manifest,criteria)
        scope=result.get('scope')
        if (not isinstance(scope,dict) or scope.get('platform')!=row['platform']
                or scope.get('workflow')!=row['workflow']):
            raise ComparisonError('Outer matrix coverage does not match the comparison manifest scope')
        if result['numerical_gate_passed'] is not True:
            raise ComparisonError('Independent reference comparison did not meet predeclared thresholds')
        results.append({'platform':row['platform'],'workflow':row['workflow'],
                        'comparison_manifest_sha256':_hash(manifest),
                        'thresholds_sha256':_hash(limits),
                        'scope':scope,'metrics':result['complex'],'geometry':result['geometry'],
                        'numerical_gate_passed':True})
        covered.add(key)
    if covered!=requested:
        raise ComparisonError('Missing real reference coverage: '+repr(sorted(requested-covered)))
    return {'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX_REPORT',
            'created_utc':datetime.now(timezone.utc).isoformat(),
            'matrix_sha256':_hash(source),'covered_platform_workflows':sorted([list(x) for x in covered]),
            'comparisons':results,'numerical_gate_passed':True,
            'scientific_acceptance':False,
            'limitations':['Not an independent proof of original reference authenticity',
                           'Not IPF equivalence or physics validation',
                           'Requires distinct pinned reference and actual native-Windows test evidence']}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args(argv)
    try:
        report=run_matrix(args.matrix)
        output=Path(args.output)
        output.parent.mkdir(parents=True,exist_ok=True)
        with output.open('x',encoding='utf-8') as stream:
            json.dump(report,stream,indent=2,sort_keys=True,allow_nan=False)
            stream.write('\n')
        print(json.dumps({'numerical_gate_passed':True,'scientific_acceptance':False,'output':str(output)}))
        return 0
    except (OSError,ComparisonError,ValueError,TypeError) as exc:
        print('REAL_PARITY_MATRIX_REJECTED: '+str(exc),file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
