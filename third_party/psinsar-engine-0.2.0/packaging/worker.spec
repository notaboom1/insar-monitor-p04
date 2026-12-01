# Run on the target OS after packaging/prepare_bundle.py.
from importlib.util import find_spec
from pathlib import Path
import os
import sys

from PyInstaller.utils.hooks import collect_dynamic_libs

root = Path(SPECPATH).parent
native_dir = root / 'src' / 'psinsar' / '_native'
mode = os.environ.get('PSINSAR_NATIVE', 'auto').strip().lower()
if mode not in {'auto', 'require', 'off'}:
    raise RuntimeError('Build PSINSAR_NATIVE must be auto, require, or off')
filename = 'pskernels.dll' if sys.platform == 'win32' else ('libpskernels.dylib' if sys.platform == 'darwin' else 'libpskernels.so')
kernel = native_dir / filename
binaries = []
if mode != 'off' and kernel.is_file():
    binaries.append((str(kernel), 'psinsar/_native'))
elif mode == 'require':
    raise RuntimeError(f'Native kernel required for this bundle but not found: {kernel}')

# Normal PyInstaller hooks discover extension modules and their dependencies.
# Also collect wheel-owned shared-library directories explicitly, preserving
# the relative location expected by NumPy/SciPy/h5py DLL loader code.
for package_name in ('numpy', 'scipy', 'h5py'):
    binaries.extend(collect_dynamic_libs(package_name))
    package_path = Path(find_spec(package_name).origin).parent
    adjacent = package_path.parent / (package_name + '.libs')
    if adjacent.is_dir():
        for library in adjacent.rglob('*'):
            if library.is_file() and (library.suffix.lower() in ('.dll', '.dylib') or '.so' in library.name):
                destination = Path(adjacent.name) / library.relative_to(adjacent).parent
                binaries.append((str(library), str(destination)))
binaries = sorted(set(binaries))
marker = root / 'src' / 'psinsar' / 'source.sha256'
licenses = root / 'build' / 'licenses'
if not marker.is_file() or not (licenses / 'BUNDLE_DEPENDENCIES.json').is_file():
    raise RuntimeError('Run packaging/prepare_bundle.py before freezing the worker')
datas = [(str(marker), 'psinsar'), (str(licenses), 'licenses')]
a = Analysis([str(root / 'packaging' / 'worker_entry.py')],
    pathex=[str(root / 'src')], binaries=binaries, datas=datas,
    hiddenimports=['psinsar.stamps', 'psinsar.validation', 'psinsar.tiling',
                   'psinsar.temporal_unwrap', 'psinsar.temporal_consensus', 'psinsar.runtime_check',
                   'psinsar.filtering', 'psinsar.stack_cache', 'numpy', 'h5py', 'scipy.optimize',
                   'scipy.spatial', 'scipy.sparse.csgraph', 'scipy.sparse.linalg', 'scipy.io'],
    hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=['tkinter', 'matplotlib', 'pytest'],
    noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='psinsar-worker',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='psinsar-worker')
