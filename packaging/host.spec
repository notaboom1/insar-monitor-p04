"""One-folder Windows host bundle. The separate PS worker is installed beside it."""
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

datas, binaries, hiddenimports = [], [], []
for package in ("fastapi", "pydantic", "numpy", "scipy", "h5py", "shapely", "pyproj", "psinsar"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
    distribution = {"psinsar": "psinsar-engine"}.get(package, package)
    datas += copy_metadata(distribution, recursive=True)
datas += collect_data_files("insar_monitor", includes=["web/*"])

a = Analysis(["packaging/host_entry.py"], pathex=["src"], binaries=binaries, datas=datas,
    hiddenimports=sorted(set(hiddenimports)), hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="InSAR-Monitor",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True)
collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="InSAR-Monitor")
