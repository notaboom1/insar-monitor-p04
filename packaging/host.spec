"""One-folder Windows host bundle. The separate PS worker is installed beside it."""
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

root = Path.cwd()
sys.path.insert(0, str(root / "src"))
sys.path.insert(0, str(root / "third_party" / "psinsar-engine-0.2.0" / "src"))

datas, binaries = [], []
for package in ("fastapi", "pydantic", "numpy", "scipy", "h5py", "shapely", "pyproj",
                "tifffile", "defusedxml", "bpack", "bitstruct", "erfa"):
    datas += copy_metadata({"erfa": "pyerfa"}.get(package, package), recursive=True)
for package in ("numpy", "scipy", "h5py", "shapely", "pyproj", "erfa"):
    binaries += collect_dynamic_libs(package)
hiddenimports = collect_submodules("psinsar")
hiddenimports += collect_submodules("sarvex_viewer") + collect_submodules("sarvex_ps_dem")
for package in ("scipy.optimize", "scipy.spatial", "scipy.sparse.csgraph",
                "scipy.sparse.linalg", "scipy.io"):
    hiddenimports += collect_submodules(package, filter=lambda name: ".tests" not in name and "._test" not in name)
datas += collect_data_files("insar_monitor", includes=["web/*"])
datas += collect_data_files("insar_monitor", includes=["desktop_web/*"])
datas += collect_data_files("sarvex_viewer", includes=["web/*"])

a = Analysis([str(root / "packaging" / "host_entry.py")],
    pathex=[str(root / "src"), str(root / "third_party" / "psinsar-engine-0.2.0" / "src")],
    binaries=binaries, datas=datas,
    hiddenimports=sorted(set(hiddenimports)), hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="InSAR-Monitor",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True)
collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="InSAR-Monitor")
