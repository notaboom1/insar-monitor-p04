"""Fetch one pinned diagnostic wheel, with two requests and a 2 MiB body cap."""
import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request,build_opener,HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):raise RuntimeError("Unexpected dependency redirect")


def main():
    root=Path(__file__).resolve().parents[1]/"work/snap-bridge-dependency-20261011"
    root.mkdir(exist_ok=False)
    deadline=time.monotonic()+60
    consumed=0
    opener=build_opener(NoRedirect())
    def fetch(url,host):
        nonlocal consumed
        if urlparse(url).scheme!="https" or urlparse(url).hostname!=host:
            raise ValueError("Unexpected dependency host")
        with opener.open(Request(url,headers={"User-Agent":"InSAR-local-diagnostic/1"}),timeout=15) as response:
            if response.status!=200:raise ValueError("Unexpected response status")
            data=[];size=0
            while True:
                if time.monotonic()>deadline:raise TimeoutError("Dependency deadline")
                chunk=response.read(min(65536,2*1024**2-consumed+1))
                if not chunk:break
                consumed+=len(chunk);size+=len(chunk)
                if consumed>2*1024**2 or size>1024**2:raise ValueError("Dependency response size cap")
                data.append(chunk)
            return b"".join(data)
    metadata=fetch("https://pypi.org/pypi/JPype1/1.6.0/json","pypi.org")
    files=json.loads(metadata)["urls"]
    name="jpype1-1.6.0-cp312-cp312-win_amd64.whl"
    matches=[p for p in files if p["filename"]==name]
    if len(matches)!=1:raise ValueError("Expected one exact platform wheel")
    wheel=matches[0]
    data=fetch(wheel["url"],"files.pythonhosted.org")
    digest=hashlib.sha256(data).hexdigest()
    if len(data)!=wheel["size"] or digest!=wheel["digests"]["sha256"]:
        raise ValueError("Dependency digest or size mismatch")
    (root/name).write_bytes(data)
    report={"status":"PINNED_DIAGNOSTIC_WHEEL_FETCHED","requests":2,
        "response_body_bytes":consumed,"limits":{"requests":2,"bytes":2*1024**2,"seconds":60},
        "filename":name,"wheel_bytes":len(data),"wheel_sha256":digest,
        "metadata_sha256":hashlib.sha256(metadata).hexdigest(),"radar_downloads":0}
    (root/"result.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report))


if __name__=="__main__":main()
