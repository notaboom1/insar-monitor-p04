"""TODO [P2.1]: Artifact registry.

Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A2, A3.
Scope: Незмінні inputs/outputs manifests та реєстрація перевірених artifacts; не дублювати наявний локальний RunStore.

The durable registry remains NOT IMPLEMENTED. Review 2A adds bounded output
protection and structural artifact checks only, with no network or SAR processing.
Implement only after the corresponding TODO.md gate is authorized and validated.
Keep current M0.2 module paths and runtime behavior unchanged until then.
"""

IMPLEMENTED = False
TODO_ID = "P2.1"


# Narrow review-2A contracts only; the durable artifact registry remains unimplemented.
import json
import os
import uuid
from pathlib import Path
from .transfer import file_sha256


def protect_output(output, inputs=(), *, new_file=True):
    """Reject aliases before work; directories in the read set are immutable trees."""
    output = Path(output)
    resolved = output.resolve()
    for raw in inputs:
        source = Path(raw).resolve()
        if resolved == source or (source.is_dir() and resolved.is_relative_to(source)):
            raise ValueError("Output aliases an immutable input")
        if output.exists() and source.is_file() and output.samefile(source):
            raise ValueError("Output is a hard-link alias of an input")
    if new_file and (output.exists() or output.is_symlink()):
        raise ValueError("Evidence output already exists; select a new path")


def new_json(path, value):
    """Publish complete evidence without clobbering a concurrent destination.

    Checkpoint updates continue to use provenance.atomic_json.
    """
    path = Path(path)
    protect_output(path)
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with staging.open("xb") as stream:
            stream.write(payload); stream.flush(); os.fsync(stream.fileno())
        os.link(staging, path)  # Atomic create-if-absent; never os.replace for evidence.
    finally:
        staging.unlink(missing_ok=True)


def validate_dimap(path, required_prefixes, *, started_ns, expected_shape=None):
    """Validate fresh DIMAP metadata and every referenced ENVI band, not science."""
    from defusedxml import ElementTree as ET
    from .sample_equality import _envi
    path = Path(path)
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise ValueError("Required DIMAP is missing or empty")
    if path.stat().st_mtime_ns < started_ns:
        raise ValueError("Stale DIMAP output")
    tree = ET.parse(path)
    if tree.getroot().tag != "Dimap_Document":
        raise ValueError("Unsupported DIMAP metadata")
    names = [n.text for n in tree.findall(".//Spectral_Band_Info/BAND_NAME")]
    if not names or len(set(names)) != len(names):
        raise ValueError("Missing or duplicate DIMAP bands")
    if any(not any(n.startswith(prefix) for n in names) for prefix in required_prefixes):
        raise ValueError("Required raster bands are absent")
    if tuple(required_prefixes) == ("i_", "q_"):
        for role in ("_mst_", "_slv"):
            i_names = {n[2:] for n in names if n.startswith("i_") and role in n}
            q_names = {n[2:] for n in names if n.startswith("q_") and role in n}
            if not i_names or i_names != q_names:
                raise ValueError("Missing paired master/secondary I/Q bands")
    files = [path]
    refs = tree.findall(".//Data_File/DATA_FILE_PATH")
    indexes = tree.findall(".//Data_File/BAND_INDEX")
    if len(refs) != len(names) or len(indexes) != len(names):
        raise ValueError("Incomplete DIMAP band references")
    if {int(n.text) for n in indexes} != set(range(len(names))):
        raise ValueError("Invalid DIMAP band indexes")
    width = int(tree.findtext(".//Raster_Dimensions/NCOLS", "0"))
    height = int(tree.findtext(".//Raster_Dimensions/NROWS", "0"))
    if expected_shape is not None and (height, width) != tuple(expected_shape):
        raise ValueError("Raster dimensions disagree with requested stage")
    if int(tree.findtext(".//Raster_Dimensions/NBANDS", "0")) != len(names):
        raise ValueError("DIMAP band count disagrees")
    for node, index in zip(refs, indexes):
        band = (path.parent / node.attrib["href"]).resolve()
        if not band.is_relative_to(path.with_suffix(".data").resolve()):
            raise ValueError("Raster reference escapes owned product")
        if band.stem != names[int(index.text)]:
            raise ValueError("Raster reference disagrees with band name")
        array, header = _envi(band, allow_float32=True)
        try:
            if array.shape != (height, width):
                raise ValueError("DIMAP/ENVI dimensions disagree")
        finally:
            array._mmap.close()
        files.extend([band, header])
    if len(set(files)) != len(files):
        raise ValueError("Duplicate raster references")
    hashes = {}
    for file in files:
        stat = file.stat()
        if stat.st_mtime_ns < started_ns or stat.st_size == 0:
            raise ValueError("Stale or empty raster artifact")
        hashes[str(file.resolve())] = file_sha256(file)
        if (stat.st_size, stat.st_mtime_ns) != (file.stat().st_size, file.stat().st_mtime_ns):
            raise ValueError("Artifact changed during verification")
    return hashes


def stage_key(graph, inputs):
    """Bind the output receipt to the exact graph and immutable input hashes."""
    import hashlib
    return hashlib.sha256(json.dumps({"contract": "dimap-review-2a-v1", "graph": file_sha256(Path(graph)),
                                      "inputs": inputs}, sort_keys=True).encode()).hexdigest()
