"""Prepare source provenance and notices for the declared bundled runtime.

This inventory covers the project's active runtime requirements and the
PyInstaller bootloader. It excludes unrelated packages in the build environment.
The frozen binary inventory remains a separate build artifact.
"""
from __future__ import annotations

from importlib import metadata
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import sysconfig
import tomllib

from packaging.requirements import Requirement


def _name(value):
    normalized = re.sub(r"[-_.]+", "-", value).lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", normalized):
        raise ValueError(f"Unsafe distribution name: {value!r}")
    return normalized


def _runtime_distributions(requirements):
    """Resolve active requirements without selecting test/doc extra groups."""
    found = {}
    pending = list(requirements)
    while pending:
        requirement = Requirement(pending.pop())
        if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
            continue
        name = _name(requirement.name)
        distribution = metadata.distribution(requirement.name)
        if requirement.specifier and distribution.version not in requirement.specifier:
            raise RuntimeError(f"Installed {name} {distribution.version} does not satisfy {requirement}")
        if name in found:
            continue
        found[name] = distribution
        pending.extend(distribution.requires or [])
    return found


def _license_path(file):
    path = PurePosixPath(str(file).replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        return None
    lowered = tuple(part.lower() for part in path.parts)
    inside_license_tree = any(
        part.endswith(".dist-info") and i + 1 < len(lowered) and lowered[i + 1] == "licenses"
        for i, part in enumerate(lowered)
    )
    filename = path.name.lower()
    is_notice = filename.startswith(("license", "copying", "notice", "copyright"))
    is_text = path.suffix.lower() in ("", ".txt", ".md", ".rst", ".rtf", ".html", ".pdf")
    return path if inside_license_tree or (is_notice and is_text) else None


def _copy_notices(distribution, destination):
    copied = []
    for file in distribution.files or []:
        relative = _license_path(file)
        if relative is None:
            continue
        source = Path(distribution.locate_file(file))
        if not source.is_file():
            continue
        # Preserve full paths: h5py has several different nested LICENSE.txt files.
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        copied.append({"path": str(relative), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    return copied


def prepare(root):
    root = Path(root).resolve()
    package = root / "src" / "psinsar"
    digest = hashlib.sha256()
    for path in sorted(package.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    (package / "source.sha256").write_text(digest.hexdigest() + "\n", encoding="ascii")
    with (root / "pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)["project"]
    distributions = _runtime_distributions(project["dependencies"])
    runtime_names = set(distributions)
    distributions["pyinstaller"] = metadata.distribution("pyinstaller")
    build = root / "build"
    build.mkdir(exist_ok=True)
    out = build / "licenses"
    staging = build / "licenses.preparing"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    inventory = []
    for name, distribution in sorted(distributions.items()):
        notices = _copy_notices(distribution, staging / name)
        if not notices:
            raise RuntimeError(f"No license/notice files found for bundled component {name}")
        inventory.append({
            "name": distribution.metadata.get("Name", name),
            "version": distribution.version,
            "role": "runtime_requirement" if name in runtime_names else "freezer_bootloader",
            "license_expression": distribution.metadata.get("License-Expression"),
            "notice_files": notices,
        })
    interpreter_candidates = [
        Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE",
        Path(sysconfig.get_path("stdlib")) / "LICENSE.txt",
        Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt",
    ]
    interpreter_license = next((p for p in interpreter_candidates if p.is_file()), None)
    if interpreter_license is not None:
        shutil.copyfile(interpreter_license, staging / "PYTHON-LICENSE.txt")
    elif sys.platform == "win32":
        raise RuntimeError("Python interpreter license was not found; include it before distribution")
    shutil.copyfile(root / "LICENSE", staging / "PSINSAR-LICENSE.txt")
    bundle = {
        "scope": "declared runtime dependency closure plus freezer bootloader; not a binary SBOM",
        "python": {"version": sys.version, "license_found": interpreter_license is not None},
        "components": inventory,
    }
    (staging / "BUNDLE_DEPENDENCIES.json").write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    build_tools = []
    for name in ("pyinstaller", "pyinstaller-hooks-contrib", "setuptools", "wheel", "packaging", "pytest"):
        try:
            build_tools.append({"name": name, "version": metadata.version(name)})
        except metadata.PackageNotFoundError:
            continue
    (build / "BUILD_TOOLS.json").write_text(json.dumps(build_tools, indent=2), encoding="utf-8")
    if out.exists():
        shutil.rmtree(out)
    staging.replace(out)
    return {"source_sha256": digest.hexdigest(), "license_directory": str(out),
            "component_count": len(inventory), "python_license_found": interpreter_license is not None}


if __name__ == "__main__":
    print(json.dumps(prepare(Path(__file__).resolve().parents[1])))
