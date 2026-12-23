"""Bounded storage reuse for immutable, checksum-verified processing artifacts."""
from pathlib import Path
import os
import stat
import uuid

from .errors import ProcessingError
from .runtime import check_cancelled, sha256_file

MIN_LINK_BYTES = 8 * 1024**2


def _regular(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400)


def import_verified(source, destination, expected, *, cancelled=None):
    """Reuse an immutable preparation array on the same volume when possible.

    The application treats imported arrays as read-only. Other files and
    cross-volume imports are copied. Every destination is checksum verified.
    """
    source, destination = Path(source), Path(destination)
    linked = created = False
    try:
        if source.suffix == ".npy" and expected["bytes"] >= MIN_LINK_BYTES:
            try:
                os.link(source, destination)
                linked = created = True
            except FileExistsError:
                raise
            except OSError:
                pass  # Unsupported filesystem, different volume, or permissions.
        if not linked:
            with source.open("rb") as reader, destination.open("xb") as writer:
                created = True
                while block := reader.read(4 * 1024**2):
                    check_cancelled(cancelled)
                    writer.write(block)
        if destination.stat().st_size != expected["bytes"] or sha256_file(
            destination, cancelled=cancelled
        ) != expected["sha256"]:
            raise ProcessingError("COREG_SOURCE_CHANGED", f"Checksum mismatch for {source.name}")
        return "hardlink" if linked else "copy"
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def deduplicate_artifacts(root, artifacts, *, cancelled=None, min_bytes=MIN_LINK_BYTES):
    """Share byte-identical finished NPY files inside one owned output tree.

    Only replace files after processing has finished and their recorded hashes
    have been rechecked. Unsupported links or locked files leave originals intact.
    """
    root = Path(root).resolve()
    canonical = {}
    verified = set()
    count = saved = 0
    for name, entry in sorted(artifacts.items()):
        check_cancelled(cancelled)
        rel = Path(name)
        if rel.is_absolute() or rel.drive or ".." in rel.parts or rel.suffix != ".npy":
            continue
        path = root / rel
        try:
            if not path.resolve().is_relative_to(root) or not _regular(path):
                continue
            info = path.stat()
            if info.st_size < min_bytes or info.st_nlink != 1 or info.st_size != entry["bytes"]:
                continue
            key = (entry["bytes"], entry["sha256"])
            original = canonical.setdefault(key, path)
            if original == path:
                continue
            for candidate in (original, path):
                if candidate not in verified:
                    if sha256_file(candidate, cancelled=cancelled) != key[1]:
                        raise ProcessingError("OUTPUT_CHANGED", "Artifact changed during storage deduplication")
                    verified.add(candidate)
            temporary = path.with_name(path.name + ".link-" + uuid.uuid4().hex)
            created = False
            try:
                os.link(original, temporary)
                created = True
                os.replace(temporary, path)
            finally:
                if created:
                    temporary.unlink(missing_ok=True)
            count += 1
            saved += info.st_size
        except OSError:
            continue
    return {"linked_files": count, "logical_bytes_shared": saved}
