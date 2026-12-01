#!/usr/bin/env python3
"""Explicit developer download of 6.75 MB of hash-pinned real S1 metadata.

This is not part of the offline processor runtime. The primary test SAFE has
empty measurement TIFFs by design; this tool never labels it processable SLC.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import urllib.request

from verify_upstream_subset import DATASET, READER_PIN, sha256


def fetch(directory):
    root=Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    result=[]
    for role,info in DATASET.items():
        target=root/info["name"]
        if target.exists():
            if target.stat().st_size!=info["bytes"] or sha256(target)!=info["sha256"]:
                raise ValueError("Existing file does not match pinned metadata; choose another directory: "+str(target))
        else:
            url=f"https://raw.githubusercontent.com/isce-framework/s1-reader/{READER_PIN}/{info['path']}"
            with urllib.request.urlopen(url,timeout=30) as stream:
                data=stream.read(info["bytes"]+1)
            blob=hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
            if len(data)!=info["bytes"] or hashlib.sha256(data).hexdigest()!=info["sha256"] or blob!=info["git_blob"]:
                raise ValueError("Downloaded metadata failed exact size/SHA-256/Git-blob checks")
            with tempfile.NamedTemporaryFile(prefix=".metadata-",dir=root,delete=False) as stream:
                partial=Path(stream.name);stream.write(data)
            try:
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        result.append({"role":role,"path":str(target),"bytes":info["bytes"],"sha256":info["sha256"]})
    return {"kind":"REAL_SENTINEL1_METADATA_ONLY","repository":"isce-framework/s1-reader","commit":READER_PIN,
            "contains_slc_measurement_samples":False,"files":result}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    args=parser.parse_args()
    print(json.dumps(fetch(args.directory),indent=2))


if __name__ == "__main__":main()
