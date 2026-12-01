# Build-time example for the application's existing Python entrypoint.
# Set ISCE2_HOST_ENTRY and optionally ISCE2_HOST_NAME before invoking PyInstaller.
# Merge these collections into an established host spec rather than adding a GUI.
from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, copy_metadata

entry_value = os.environ.get("ISCE2_HOST_ENTRY")
if not entry_value:
    raise RuntimeError("Set ISCE2_HOST_ENTRY to your host application's main.py")
entry = Path(entry_value).resolve(strict=True)
name = os.environ.get("ISCE2_HOST_NAME", "InSAR-Monitor")
datas, binaries, hiddenimports = [], [], []
for package in ("isce2_s1", "numpy", "scipy", "tifffile", "h5py", "bpack", "bitstruct", "erfa"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
    # Distribution metadata carries the original dependency license files.
    distribution = {'isce2_s1':'isce2-s1','erfa':'pyerfa'}.get(package,package)
    datas += copy_metadata(distribution,recursive=True)
# ctypes resolves this file at isce2_s1/lib, relative to the frozen package.
binaries += collect_dynamic_libs("isce2_s1")

analysis = Analysis(
    [str(entry)], pathex=[str(entry.parent)], binaries=binaries, datas=datas,
    hiddenimports=sorted(set(hiddenimports)), hookspath=[], hooksconfig={},
    runtime_hooks=[], excludes=[], noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name,
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=True, disable_windowed_traceback=False)
collection = COLLECT(exe, analysis.binaries, analysis.datas, strip=False,
                     upx=False, name=name)
