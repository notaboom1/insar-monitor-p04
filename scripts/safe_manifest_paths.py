"""Normalize locally generated Windows SAFE references; never relax validation."""
import hashlib
import json
import os
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit


def normalize_generated_manifest(safe):
    from lxml import etree
    manifest = safe / "manifest.safe"
    original = manifest.read_bytes()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    tree = etree.fromstring(original, parser)
    if tree.getroottree().docinfo.doctype:
        raise RuntimeError("DTD in generated manifest is refused")
    changes = []
    for location in tree.findall(".//fileLocation"):
        old = location.get("href", "")
        parts = urlsplit(old)
        if parts.scheme or parts.netloc or parts.query or parts.fragment:
            raise RuntimeError("Generated manifest has an external reference")
        new = unquote(old).replace("\\", "/")
        while new.startswith("./"):
            new = new[2:]
        relative = PurePosixPath(new)
        if (relative.is_absolute() or not new or any(p in {"", ".", ".."} for p in new.split("/"))
                or any(ord(c) < 32 or c in ':<>"|?*' for c in new)):
            raise RuntimeError("Unsafe generated manifest reference")
        target = safe / new
        is_junction = getattr(target, "is_junction", lambda: False)
        if target.is_symlink() or is_junction() or not target.is_file() or not target.resolve().is_relative_to(safe.resolve()):
            raise RuntimeError("Generated manifest target escapes SAFE or is missing")
        if "./" + new != old:
            location.set("href", "./" + new)
            changes.append({"before": old, "after": "./" + new})
    if changes:
        preserved = safe.parent / (safe.name + "-manifest-original.xml")
        with preserved.open("xb") as stream:
            stream.write(original)
        normalized = etree.tostring(tree, xml_declaration=True, encoding="utf-8", pretty_print=True)
        temporary = safe / "manifest.normalizing"
        with temporary.open("xb") as stream:
            stream.write(normalized)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, manifest)
        receipt = {"original_sha256": hashlib.sha256(original).hexdigest(),
                   "normalized_sha256": hashlib.sha256(normalized).hexdigest(), "changes": changes,
                   "scope": "LOCAL_GENERATED_MANIFEST_REFERENCES_ONLY_RADAR_UNCHANGED"}
        with (safe.parent / (safe.name + "-manifest-normalization.json")).open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2)
