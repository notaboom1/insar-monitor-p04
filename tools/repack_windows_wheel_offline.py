#!/usr/bin/env python3
"""Developer-only reproducible refresh of a Windows wheel with pure-Python edits.

For a source-only change on the same native ABI, reuse the inspected DLL of a
pinned existing Windows wheel. This NEVER compiles a DLL or proves Windows
execution. A native-source change requires a fresh native Windows build.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
from pathlib import Path
import re
import zipfile


def _sha(data):
    return 'sha256='+base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode('ascii').rstrip('=')


def assemble(baseline, root, output, *, version):
    baseline=Path(baseline).resolve(strict=True)
    root=Path(root).resolve(strict=True)
    output=Path(output)
    if not re.fullmatch(r'\d+\.\d+\.\d+',version):
        raise ValueError('Expected a numeric semver release')
    if output.exists():
        raise ValueError('Wheel output already exists')
    if not output.name.endswith(f'{version}-py3-none-win_amd64.whl'):
        raise ValueError('Wheel filename disagrees with version/platform')
    with zipfile.ZipFile(baseline) as archive:
        members={member.filename:archive.read(member) for member in archive.infolist()}
    native_name='isce2_s1/lib/isce2_s1_native.dll'
    if native_name not in members or members[native_name][:2] != b'MZ':
        raise ValueError('Baseline lacks inspected native PE DLL')
    info=[p for p in members if p.endswith('.dist-info/METADATA')]
    if len(info)!=1:
        raise ValueError('Baseline has invalid dist-info')
    old_dist=info[0].split('/')[0]
    expected=f'isce2_s1-{version}.dist-info'
    code={}
    for source in (root/'src'/'isce2_s1').rglob('*.py'):
        if '__pycache__' in source.parts:
            continue
        relative=source.relative_to(root/'src').as_posix()
        code[relative]=source.read_bytes()
    prev_py={x for x in members if x.startswith('isce2_s1/') and x.endswith('.py')}
    if not prev_py <= set(code):
        raise ValueError('Baseline contains Python modules removed from the source')
    updated={}
    for name,raw in members.items():
        if name.startswith(old_dist+'/'):
            name=expected+name[len(old_dist):]
        if name.endswith('/RECORD'):
            continue
        if name.endswith('/METADATA'):
            # Preserve dependency pins, entry point metadata, and license
            # references; replace only source version & README long desc.
            heading,_,body=raw.partition(b'\n\n')
            heading=re.sub(rb'(?m)^Version: [^\n]+$',f'Version: {version}'.encode(),heading)
            raw=heading+b'\n\n'+(root/'README.md').read_bytes()
        updated[name]=raw
    updated.update(code)
    if any(x.endswith(('.so','.dylib')) for x in updated):
        raise ValueError('Mixed native platforms in wheel')
    if not any(x.endswith('.dist-info/WHEEL') for x in updated):
        raise ValueError('Wheel metadata missing')
    rows=[[name,_sha(data),str(len(data))] for name,data in sorted(updated.items())]
    record=expected+'/RECORD'
    rows.append([record,'',''])
    output.parent.mkdir(parents=True,exist_ok=True)
    buf=io.StringIO(newline='')
    csv.writer(buf,lineterminator='\n').writerows(rows)
    updated[record]=buf.getvalue().encode('utf-8')
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name,data in sorted(updated.items()):
            archive.writestr(name,data)
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        assert all(archive.read(n)==raw for n,raw in code.items())
        assert archive.read(native_name)==members[native_name]
    return {'wheel':str(output),'file_count':len(updated),'python_modules':len(code),
            'reused_native_dll_sha256':hashlib.sha256(members[native_name]).hexdigest(),
            'recompiled_native_on_windows':False,'executed_on_windows':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',required=True)
    parser.add_argument('--root',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--version',required=True)
    args=parser.parse_args()
    import json
    print(json.dumps(assemble(args.baseline,args.root,args.output,version=args.version),indent=2))


if __name__=='__main__':
    main()
