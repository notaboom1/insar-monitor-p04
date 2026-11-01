"""Run upstream local2safe in its SAR Python with network access refused."""
import json
import subprocess
import sys
from pathlib import Path


def refuse_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind"}:
        raise RuntimeError("Local SAFE assembly cannot access the network")


sys.addaudithook(refuse_network)
from burst2safe.local2safe import local2safe
from safe_manifest_paths import normalize_generated_manifest
from burst2safe import safe as safe_module

# WSL's /mnt/c can copy bytes but may reject copystat/chmod. These SAFE
# support assets are copied byte-for-byte; their source permissions are not
# needed by the SAFE product, so use content-only copy operations.
_copytree = safe_module.shutil.copytree


def _portable_copytree(source, destination, **kwargs):
    kwargs.setdefault("copy_function", safe_module.shutil.copyfile)
    return _copytree(source, destination, **kwargs)


safe_module.shutil.copytree = _portable_copytree
safe_module.shutil.copy = safe_module.shutil.copyfile
safe_module.shutil.copystat = lambda *args, **kwargs: None

tree = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
# The bounded downloader may run on Windows while local2safe runs in WSL.
# Translate only local asset paths before handing the manifest to Linux code.
for parent in tree.values():
    for swath in parent.values():
        for polarization in swath.values():
            for burst in polarization.values():
                for key in ("DATA", "METADATA"):
                    value = burst.get(key)
                    if isinstance(value, str) and len(value) >= 3 and value[1:3] in (":\\", ":/"):
                        burst[key] = subprocess.run(
                            ["wslpath", "-a", value], check=True, capture_output=True,
                            text=True, encoding="utf-8",
                        ).stdout.strip()
try:
    safe = local2safe(tree, keep_files=True, work_dir=Path(sys.argv[2]))
except Exception as exc:
    if isinstance(exc, OSError) and exc.__class__.__name__ == "Error":
        for detail in getattr(exc, "args", ()):
            print(f"local2safe filesystem detail: {detail!r}", file=sys.stderr)
    raise
safe_name = "STWK-" + Path(sys.argv[2]).name.upper() + ".SAFE"
if safe.name != safe_name:
    renamed = safe.with_name(safe_name)
    safe.rename(renamed)
    safe = renamed
normalize_generated_manifest(safe)
