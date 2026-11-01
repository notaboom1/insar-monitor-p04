"""One public precise orbit for the retained Jan-13 S1B control, <=4 MiB."""
import io
import json
import re
import sys
import time
from pathlib import Path
from zipfile import ZipFile

import httpx
from defusedxml import ElementTree as ET

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / "src"))
from insar_monitor.provenance import atomic_json
from insar_monitor.transfer import file_sha256

root = repo / "work/same-platform-control-20261011"
index = "https://step.esa.int/auxdata/orbits/Sentinel-1/POEORB/S1B/2021/01/"


def main():
    root.mkdir(exist_ok=False)
    started, used = time.monotonic(), 0
    def get(client, url):
        nonlocal used
        with client.stream("GET", url) as response:
            response.raise_for_status()
            chunks = []
            for block in response.iter_raw():
                used += len(block)
                if used > 4*1024**2 or time.monotonic()-started > 120:
                    raise ValueError("Public orbit body/deadline cap exceeded")
                chunks.append(block)
        return b"".join(chunks)
    with httpx.Client(follow_redirects=False, timeout=30, headers={"Accept-Encoding":"identity"}) as client:
        listing = get(client, index).decode("utf-8")
        candidates = []
        for name in re.findall(r'href="([^"/]+\.EOF\.zip)"', listing):
            match = re.fullmatch(r"S1B_OPER_AUX_POEORB_OPOD_(\d{8}T\d{6})_V(\d{8}T\d{6})_(\d{8}T\d{6})\.EOF\.zip", name)
            if match and match[2] <= "20210113T154519" <= match[3]:
                candidates.append(name)
        if not candidates:
            raise ValueError("Selected Jan-13 precise orbit unavailable")
        name = sorted(candidates)[-1]
        data = get(client, index+name)
    (root/name).write_bytes(data)
    with ZipFile(io.BytesIO(data)) as archive:
        files = [m for m in archive.infolist() if not m.is_dir()]
        if not 1 <= len(files) <= 2 or any(Path(m.filename).name != name.removesuffix(".zip") or m.file_size > 8*1024**2 for m in files):
            raise ValueError("Unexpected precise orbit archive")
        xml = archive.read(files[0])
        if any(archive.read(m) != xml for m in files[1:]):
            raise ValueError("Conflicting duplicate precise orbits")
    tree = ET.fromstring(xml)
    if tree.findtext("Earth_Explorer_Header/Fixed_Header/File_Type") != "AUX_POEORB":
        raise ValueError("Wrong orbit type")
    eof = root/name.removesuffix(".zip")
    eof.write_bytes(xml)
    atomic_json(root/"orbit-provenance.json", {"status":"PUBLIC_PRECISE_ORBIT_ACQUIRED_NOT_ACCURACY_VALIDATED", "scientific_readiness":"NOT_VALIDATED", "official_url":index+name, "eof_path":str(eof), "archive_sha256":file_sha256(root/name), "eof_sha256":file_sha256(eof), "body_bytes":used, "requests":2, "maximum_body_bytes":4*1024**2})
    print(json.dumps({"status":"PUBLIC_PRECISE_ORBIT_ACQUIRED_NOT_ACCURACY_VALIDATED", "body_bytes":used}))


if __name__ == "__main__":
    main()
