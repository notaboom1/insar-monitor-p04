"""Explicit offline replay of an integrity-checked previous run. No network fallback."""
from __future__ import annotations
import json
from pathlib import Path
import httpx
from .catalogue import AsfCatalogue
from .config import Settings
from .http_source import AsfHttpSource
from .models import SearchRequest
from .provenance import verify_run, code_hash


class RecordedTransport(httpx.BaseTransport):
    def __init__(self, path: Path, entries: list):
        self.path, self.entries, self.index = path, entries, 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.index>=len(self.entries):
            raise ValueError("Replay requested unrecorded metadata; no network fallback")
        entry=self.entries[self.index]
        expected={k:str(v) for k,v in entry["params"].items()}
        if dict(request.url.params)!=expected:
            raise ValueError("Replay parameters differ from original recording")
        self.index+=1
        return httpx.Response(entry["status"],content=(self.path/entry["file"]).read_bytes(),request=request)


def replay_run(path: Path) -> dict:
    manifest=verify_run(path)
    if not manifest["responses"]: raise ValueError("No recorded HTTP responses")
    original=json.loads((path/"result.json").read_text())
    request=json.loads((path/"request.json").read_text())
    cfg_data=manifest.get("settings",{})
    # Storage root is irrelevant in replay; no new run files are written implicitly.
    cfg=Settings.model_validate(cfg_data)
    transport=RecordedTransport(path,manifest["responses"])
    with httpx.Client(transport=transport) as client:
        provider=AsfCatalogue(settings=cfg,http_source=AsfHttpSource(cfg,client),persist=False)
        result=provider.search(SearchRequest.model_validate(request["query"]),bursts=request["bursts"],
                               relative_orbit=request.get("relative_orbit")).model_dump(mode="json")
    expected={k:v for k,v in original.items() if k!="provenance"}
    actual={k:v for k,v in result.items() if k!="provenance"}
    result["provenance"]={"mode":"OFFLINE_REPLAY", "original_run_id":manifest["run_id"],
                          "code_matches":code_hash()==manifest["code_sha256"],
                          "result_matches":expected==actual,
                          "all_responses_consumed":transport.index==len(manifest["responses"])}
    if not result["provenance"]["result_matches"] or not result["provenance"]["all_responses_consumed"]:
        raise ValueError("Replay does not match the recorded result; inspect code/environment versions")
    return result
