#!/usr/bin/env python3
"""Developer-only portable native build; end users receive the resulting DLL.

Requires a C/C++ compiler and CMake on the developer/CI machine. The runtime
does not execute this script, launch CMake or discover a compiler from PATH.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', type=Path)
    parser.add_argument('--config', default='Release', choices=['Release', 'Debug', 'RelWithDebInfo'])
    parser.add_argument('--generator', help='CMake generator; defaults to the platform default')
    parser.add_argument('--arch', default='x64', help='Visual Studio target architecture')
    parser.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument('--cmake', help='Explicit path to CMake; default discovers developer CMake')
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    root = Path(__file__).resolve().parents[1]
    build_dir = (args.build_dir or root/'build'/'native').resolve()
    cmake = args.cmake or shutil.which('cmake')
    if cmake is None:
        parser.error('CMake is missing. Install CMake on this build machine, then rerun.')
    configure = [cmake, '-S', str(root), '-B', str(build_dir), f'-DCMAKE_BUILD_TYPE={args.config}']
    if args.generator:
        configure.extend(['-G', args.generator])
    if sys.platform == 'win32' and (args.generator is None or 'Visual Studio' in args.generator):
        configure.extend(['-A', args.arch])
    for command in (configure,
                    [cmake, '--build', str(build_dir), '--config', args.config, '--parallel', str(args.jobs)],
                    [cmake, '--install', str(build_dir), '--config', args.config, '--prefix', str(root/'src')]):
        print('Running:', subprocess.list2cmdline(command), flush=True)
        subprocess.run(command, cwd=root, check=True)
    env = os.environ.copy()
    env['PYTHONPATH'] = str(root/'src')+os.pathsep+env.get('PYTHONPATH', '')
    verify = ('from isce2_s1._native import backend_info; '
              'info=backend_info(); print(info); '
              'assert info["available"] and info["backend"] == "native", '
              '"Native library did not load from package directory"')
    subprocess.run([sys.executable, '-c', verify], cwd=build_dir, env=env, check=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
