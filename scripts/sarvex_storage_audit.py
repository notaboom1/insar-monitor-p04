"""Read-only SARVEX storage and SAFE extraction estimates."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import zipfile


def inventory(root):
    """Count logical bytes once per file identity, without following links."""
    total = files = skipped = 0
    seen = set()
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if entry.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                            skipped += 1
                        elif stat.S_ISDIR(info.st_mode):
                            pending.append(entry.path)
                        elif stat.S_ISREG(info.st_mode):
                            # Windows DirEntry.stat may omit file IDs. Fetch them explicitly.
                            if not info.st_ino:
                                info = os.stat(entry.path, follow_symlinks=False)
                            identity = (info.st_dev, info.st_ino) if info.st_ino else entry.path
                            if identity not in seen:
                                seen.add(identity)
                                total += info.st_size
                                files += 1
                    except OSError:
                        skipped += 1
        except OSError:
            skipped += 1
    return {"unique_logical_bytes": total, "unique_files": files, "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Existing storage directory to inspect")
    parser.add_argument("--safe-zip", type=Path, action="append", default=[],
                        help="Estimate unpacked bytes from this ZIP; repeat for each archive")
    args = parser.parse_args()
    root = args.directory.resolve(strict=True)
    if not root.is_dir():
        parser.error("directory must be a directory")
    usage = shutil.disk_usage(root)
    report = {"directory": str(root), "free_bytes": usage.free, **inventory(root)}
    if args.safe_zip:
        archives = []
        for path in args.safe_zip:
            with zipfile.ZipFile(path) as archive:
                unpacked = sum(item.file_size for item in archive.infolist() if not item.is_dir())
            archives.append({"path": str(path), "archive_bytes": path.stat().st_size,
                             "unpacked_bytes": unpacked})
        report["archives"] = archives
        report["additional_unpacked_bytes"] = sum(item["unpacked_bytes"] for item in archives)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
