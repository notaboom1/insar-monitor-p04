#!/usr/bin/env python3
"""Cross-compile and inspect the x64 Windows C ABI DLL using Zig.

Developer prerequisite: python -m pip install ziglang==0.15.2
This helper builds on the host and inspects the resulting PE file. It does NOT
execute Windows code, install an application, or claim Windows test results.
The ordinary Windows/MSVC build remains tools/build_native.py.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import time


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inspect_pe(path):
    """Read the PE32+ header, import names and exported C API without execution."""
    raw = Path(path).read_bytes()
    if raw[:2] != b'MZ' or len(raw) < 64:
        raise ValueError('Output is not a DOS/PE image')
    pe = struct.unpack_from('<I', raw, 0x3c)[0]
    if raw[pe:pe+4] != b'PE\0\0':
        raise ValueError('Output lacks the PE signature')
    machine, sections, timestamp, _, _, size_optional, characteristics = struct.unpack_from('<HHIIIHH', raw, pe+4)
    optional = pe+24
    if machine != 0x8664 or struct.unpack_from('<H', raw, optional)[0] != 0x20b:
        raise ValueError('Expected an AMD64 PE32+ image')
    if not characteristics & 0x2000:
        raise ValueError('PE image is not marked as a DLL')
    sec = optional+size_optional
    mapping = []
    for i in range(sections):
        virtual_size, rva, raw_size, pointer = struct.unpack_from('<IIII', raw, sec+40*i+8)
        mapping.append((rva, max(virtual_size, raw_size), pointer, raw_size))
    def address(rva):
        for base, length, offset, size in mapping:
            if base <= rva < base+length and rva-base < size:
                return offset+rva-base
        raise ValueError(f'Invalid PE RVA 0x{rva:x}')
    def cstring(offset):
        end = raw.index(b'\0', offset)
        return raw[offset:end].decode('ascii')
    directory_count = struct.unpack_from('<I', raw, optional+108)[0]
    if directory_count < 2:
        raise ValueError('PE image does not have expected data directories')
    export_rva, _ = struct.unpack_from('<II', raw, optional+112)
    import_rva, _ = struct.unpack_from('<II', raw, optional+120)
    imports = []
    if import_rva:
        cursor = address(import_rva)
        for _ in range(1024):
            entry = struct.unpack_from('<IIIII', raw, cursor)
            if not any(entry):
                break
            imports.append(cstring(address(entry[3])))
            cursor += 20
        else:
            raise ValueError('Unterminated PE import directory')
    exports = []
    if export_rva:
        table = address(export_rva)
        count = struct.unpack_from('<I', raw, table+24)[0]
        names = address(struct.unpack_from('<I', raw, table+32)[0])
        for i in range(count):
            exports.append(cstring(address(struct.unpack_from('<I', raw, names+4*i)[0])))
    required = {'s1_native_version', 's1_orbit_interpolate', 's1_resample_complex',
                's1_icu_version', 's1_icu_unwrap', 's1_huffman_decode', 's1_backproject',
                's1_backproject_calibrated'}
    if not required.issubset(exports):
        raise ValueError('DLL is missing one or more required exported ABI functions')
    system = {'kernel32.dll', 'msvcrt.dll', 'ucrtbase.dll', 'ntdll.dll', 'advapi32.dll',
              'user32.dll', 'shell32.dll', 'ole32.dll', 'ws2_32.dll'}
    additional = [name for name in imports if name.lower() not in system and
                  not name.lower().startswith(('api-ms-win-', 'ext-ms-win-'))]
    if additional:
        raise ValueError('Unexpected non-system dynamic imports: '+', '.join(additional))
    return {'format':'PE32+', 'machine':'AMD64', 'machine_hex':'0x8664',
            'is_dll':True, 'coff_timestamp':timestamp,
            'imported_dlls':sorted(imports), 'exported_symbols':sorted(exports),
            'non_system_runtime_dlls':additional}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--build-dir', type=Path)
    parser.add_argument('--timeout', type=float, default=300.)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive seconds')
    root = Path(__file__).resolve().parents[1]
    output = (args.output_dir or root/'prebuilt'/'windows-x86_64').resolve()
    build = (args.build_dir or root/'build'/'windows-cross').resolve()
    output.mkdir(parents=True, exist_ok=True)
    build.mkdir(parents=True, exist_ok=True)
    compiler = [sys.executable, '-m', 'ziglang']
    version = subprocess.check_output(compiler+['version'], text=True, timeout=30).strip()
    if version != '0.15.2':
        parser.error(f'This build recipe pins Zig 0.15.2; found {version}')
    target = 'x86_64-windows-gnu'
    binary = output/'isce2_s1_native.dll'
    flags = ['-target',target,'-O3','-DNDEBUG','-fno-fast-math']
    c_sources=['native/orbitHermite.c','native/raw/huffman.c','native/raw/raw_bridge.c']
    cpp_sources=['native/isce2_s1_native.cpp','native/raw/backproject.cpp',
                 'native/icu/isce2_s1_icu.cpp',
                 *['native/icu/src/'+name+'.cpp' for name in ('Grass','Neutron','PhaseGrad','Residue','Tree')]]
    objects=[build/(Path(source).stem+'.o') for source in c_sources]
    commands=[compiler+['cc',*flags,'-DISCE2_S1_BUILD=1','-c',str(root/source),'-o',str(obj)]
              for source,obj in zip(c_sources,objects)]
    # ICU contains internal C++ exceptions, caught and converted at the C ABI.
    # The linked C++ runtime stays inside this DLL, never a user installation.
    commands.append(compiler+['c++',*flags,'-std=c++17','-fno-rtti','-shared',
                 '-DISCE2_S1_BUILD=1',*[str(root/p) for p in cpp_sources],
                 *[str(p) for p in objects],'-o',str(binary)])
    started = time.monotonic()
    log = output/'cross-build.log'
    with log.open('w', encoding='utf-8') as stream:
        for command in commands:
            print('Running:',subprocess.list2cmdline(command), flush=True)
            stream.write(subprocess.list2cmdline(command)+'\n');stream.flush()
            subprocess.run(command, cwd=root, stdout=stream, stderr=subprocess.STDOUT,
                           check=True, timeout=args.timeout)
    inspection = inspect_pe(binary)
    import ziglang
    zig_root = Path(ziglang.__file__).resolve().parent
    notices = output/'toolchain-notices'
    notices.mkdir(exist_ok=True)
    for source, name in [(zig_root/'LICENSE','ZIG-LICENSE.txt'),
                         (zig_root/'lib'/'libc'/'mingw'/'COPYING','MINGW-COPYING.txt'),
                         (zig_root/'lib'/'libcxx'/'LICENSE.TXT','LIBCXX-LICENSE.txt'),
                         (zig_root/'lib'/'libcxxabi'/'LICENSE.TXT','LIBCXXABI-LICENSE.txt'),
                         (zig_root/'lib'/'libunwind'/'LICENSE.TXT','LIBUNWIND-LICENSE.txt')]:
        if source.is_file():
            shutil.copyfile(source, notices/name)
    source_paths = sorted({*c_sources,*cpp_sources,'native/isce2_s1_native.h',
        *[str(p.relative_to(root)) for p in (root/'native/icu').rglob('*.h')],
        *[str(p.relative_to(root)) for p in (root/'native/icu').rglob('*.icc')],
        'native/raw/huffman.h'})
    report = {'kind':'CROSS_COMPILED_WINDOWS_BINARY_NOT_EXECUTED_ON_WINDOWS',
        'created_utc':datetime.now(timezone.utc).isoformat(),
        'host':platform.platform(), 'compiler':{'name':'ziglang','version':version,'target':target},
        'commands':commands, 'source_sha256':{p:sha256(root/p) for p in source_paths},
        'output':{'filename':binary.name,'bytes':binary.stat().st_size,'sha256':sha256(binary)},
        'inspection':inspection, 'elapsed_seconds':time.monotonic()-started,
        'windows_execution_tested':False, 'windows_python_load_tested':False,
        'scientific_acceptance':False,
        'validation_boundary':'Cross-compiled on host; PE header, imports and exports inspected. Windows load, execution and scientific parity remain untested.'}
    (output/'build-report.json').write_text(json.dumps(report, indent=2, sort_keys=True)+'\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
