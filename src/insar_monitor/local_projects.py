"""Versioned project manifests for the single-user native desktop profile.

This is deliberately a filesystem-backed local workspace over the existing
desktop job queue. It is not the planned PostgreSQL/Celery projects service.
Secrets are rejected from project state and remain owned by the local user.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from .desktop_jobs import atomic_json, read_json, utc_now


PROJECT_SCHEMA = "sarvex-local-project/1"
PROJECT_FILENAME = "sarvex-project.json"
REGISTRY_SCHEMA = "sarvex-local-project-index/1"
MAX_PROJECT_BYTES = 32 * 1024**2
_ID = re.compile(r"^[0-9a-f]{32}$")
_SECRET_KEYS = {
    "token", "earthdata_token", "password", "secret", "authorization",
    "api_key", "apikey", "basemap_key", "client_secret",
}
_EDITABLE = {
    "aoi", "aoi_label", "search_request", "discovery", "selected_products",
    "selected_stack", "method", "configuration", "display_mode",
    "active_stage", "map_view", "map_markers", "map_marker_identity", "selected_burst_ids", "asf_cart",
}
_STAGES = {"data", "method", "processing", "results"}
_MODES = {"user", "advanced"}
_METHODS = {None, "sbas", "ps"}


class ProjectConflict(ValueError):
    """The project changed since the UI loaded its previous revision."""


def _is_junction(path: Path) -> bool:
    check = getattr(path, "is_junction", None)
    return bool(check and check())


def _reject_link(path: Path, label: str) -> None:
    if path.is_symlink() or _is_junction(path):
        raise ValueError(f"{label} cannot be a symbolic link or junction")


def _clone_json(value: Any, *, limit: int = MAX_PROJECT_BYTES) -> Any:
    try:
        # Match atomic_json's on-disk encoding, including Windows CRLF.
        raw = json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True)
        if len(raw.encode("utf-8")) + 2 > limit:
            raise ValueError("Project data exceeds its storage limit")
        clone = json.loads(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, ValueError) and str(exc) == "Project data exceeds its storage limit":
            raise
        raise ValueError("Project data must be finite JSON") from None

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                if str(key).casefold() in _SECRET_KEYS:
                    raise ValueError("Project files cannot contain credentials or secret fields")
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
        elif isinstance(item, str):
            if "\0" in item or re.search(r"(?i)\bbearer\s+[A-Za-z0-9._~-]{12,}", item):
                raise ValueError("Project files cannot contain credentials or secret text")

    visit(clone)
    return clone


def _project_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid project identifier")
    return value


def _validate_map_markers(value: Any) -> None:
    if (not isinstance(value, list) or len(value) > 100 or
            any(not isinstance(point, list) or len(point) != 2
                or any(type(n) not in (int, float) for n in point)
                or not -180 <= point[0] <= 180
                or not -85.05112878 <= point[1] <= 85.05112878
                for point in value)):
        raise ValueError("Map markers must be up to 100 WGS84 longitude/latitude pairs within the map")


def _validate_marker_identity(value: Any, count: int) -> None:
    if (not isinstance(value, dict) or set(value) != {"ids", "next_id"}
            or not isinstance(value["ids"], list) or len(value["ids"]) != count
            or any(type(n) is not int or not 1 <= n <= 2_147_483_646 for n in value["ids"])
            or len(set(value["ids"])) != count or type(value["next_id"]) is not int
            or not max(value["ids"], default=0) < value["next_id"] <= 2_147_483_647):
        raise ValueError("Map marker identifiers are invalid")


def _validate_asf_cart(value: Any) -> None:
    if (not isinstance(value, dict) or set(value) != {"entries", "selected"}
            or not isinstance(value["entries"], list) or len(value["entries"]) > 200
            or not isinstance(value["selected"], list) or len(value["selected"]) > 200):
        raise ValueError("Invalid ASF cart")
    identities = set()
    kinds = {"BURST", "SAFE", "PARENT_SAFE"}
    states = {"QUEUED", "RUNNING", "CANCELLING", "COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}
    fields = {"direction", "platform", "relative_orbit", "subswath", "polarization", "full_burst_id", "date", "bytes"}
    for entry in value["entries"]:
        if (not isinstance(entry, dict) or set(entry) - {"kind", "id", "meta", "resolved", "job_id", "job_state", "pause_requested"}
                or not isinstance(entry.get("kind"), str) or entry["kind"] not in kinds
                or not isinstance(entry.get("id"), str)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", entry["id"])):
            raise ValueError("Invalid ASF cart entry")
        identity = entry["kind"] + ":" + entry["id"]
        if identity in identities:
            raise ValueError("Duplicate ASF cart entry")
        identities.add(identity)
        if "job_id" in entry and (not isinstance(entry["job_id"], str) or not _ID.fullmatch(entry["job_id"])):
            raise ValueError("Invalid ASF cart job")
        if "job_state" in entry and (not isinstance(entry["job_state"], str) or entry["job_state"] not in states):
            raise ValueError("Invalid ASF cart job state")
        if "pause_requested" in entry and type(entry["pause_requested"]) is not bool:
            raise ValueError("Invalid ASF cart pause state")
        for key in ("meta", "resolved"):
            if key not in entry:
                continue
            meta = entry[key]
            allowed = fields | ({"id"} if key == "resolved" else set())
            if not isinstance(meta, dict) or set(meta) - allowed:
                raise ValueError("Invalid ASF cart metadata")
            for field, item in meta.items():
                if item is None:
                    continue
                if field in {"bytes", "relative_orbit"}:
                    if type(item) is not int or item < 0:
                        raise ValueError("Invalid ASF cart numeric metadata")
                elif not isinstance(item, str) or len(item) > 240:
                    raise ValueError("Invalid ASF cart text metadata")
    if (any(not isinstance(item, str) or item not in identities for item in value["selected"])
            or len(set(value["selected"])) != len(value["selected"])):
        raise ValueError("Invalid ASF cart selection")


def _safe_directory_name(name: str) -> str:
    value = unicodedata.normalize("NFKC", name).strip()
    value = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "-", value).strip(" .-")
    value = re.sub(r"\s+", "-", value)
    value = value[:72].rstrip(" .-") or "project"
    if value.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        value = "project-" + value
    return value


def _last_known_project_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Keep a small, non-secret fallback summary beside each recent project path."""
    period = summary.get("period") if isinstance(summary.get("period"), dict) else {}
    name = summary.get("name")
    aoi_label = summary.get("aoi_label")
    updated_utc = summary.get("updated_utc")
    method = summary.get("method")
    active_stage = summary.get("active_stage")
    return _clone_json({
        "name": name[:120] if isinstance(name, str) else "",
        "aoi_label": aoi_label[:240] if isinstance(aoi_label, str) else "",
        "period": {
            "start": period.get("start")[:32] if isinstance(period.get("start"), str) else None,
            "end": period.get("end")[:32] if isinstance(period.get("end"), str) else None,
        },
        "method": method if method is None or isinstance(method, str) and method in _METHODS else None,
        "active_stage": active_stage if isinstance(active_stage, str) and active_stage in _STAGES else "data",
        "updated_utc": updated_utc[:40] if isinstance(updated_utc, str) else None,
        "has_results": summary.get("has_results") is True,
    }, limit=16 * 1024)


def _new_manifest(name: str, project_id: str) -> dict[str, Any]:
    now = utc_now()
    return {
        "schema_version": PROJECT_SCHEMA,
        "id": project_id,
        "revision": 1,
        "name": name,
        "created_utc": now,
        "updated_utc": now,
        "aoi": None,
        "aoi_label": "",
        "search_request": None,
        "discovery": None,
        "selected_products": [],
        "selected_burst_ids": [],
        "asf_cart": {"entries": [], "selected": []},
        "selected_stack": None,
        "method": None,
        "configuration": {"mode": "user", "values": {}, "automatic_decisions": None},
        "display_mode": "user",
        "active_stage": "data",
        "map_view": {"basemap": "satellite", "center": [0.0, 20.0], "zoom": 2},
        "map_markers": [],
        "map_marker_identity": {"ids": [], "next_id": 1},
        "run_ids": [],
        "run_input_fingerprints": {},
        "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False,
    }


class LocalProjectStore:
    """Store project files at user-selected paths and keep a recent-path index."""

    def __init__(self, data_directory: Path | str):
        self.root = Path(data_directory).expanduser().absolute() / "project-index"
        self.index_path = self.root / "recent.json"
        self._lock = threading.RLock()

    def _read_index(self) -> dict[str, Any]:
        if not self.index_path.exists():
            return {"schema_version": REGISTRY_SCHEMA, "projects": []}
        _reject_link(self.index_path, "Project index")
        value = read_json(self.index_path, limit=1024**2)
        if value.get("schema_version") != REGISTRY_SCHEMA or not isinstance(value.get("projects"), list):
            raise ValueError("Local project index has an unsupported format")
        entries = []
        for item in value["projects"]:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                    or not _ID.fullmatch(item["id"]) or not isinstance(item.get("path"), str)):
                raise ValueError("Local project index contains an invalid entry")
            entry = {"id": item["id"], "path": item["path"],
                     "last_opened_utc": item.get("last_opened_utc")}
            if "last_known" in item:
                cached = _clone_json(item["last_known"], limit=16 * 1024)
                if not isinstance(cached, dict):
                    raise ValueError("Local project index has an invalid last-known summary")
                entry["last_known"] = _last_known_project_summary(cached)
            entries.append(entry)
        return {"schema_version": REGISTRY_SCHEMA, "projects": entries}

    def _write_index(self, index: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _reject_link(self.root, "Project index directory")
        atomic_json(self.index_path, index)

    def _register(self, manifest: dict[str, Any], directory: Path) -> None:
        with self._lock:
            index = self._read_index()
            previous = next((item for item in index["projects"] if item["id"] == manifest["id"]), None)
            known = _last_known_project_summary(project_summary(manifest, []))
            if previous and previous.get("last_known", {}).get("has_results"):
                known["has_results"] = True
            entry = {"id": manifest["id"], "path": str(directory),
                     "last_opened_utc": utc_now(), "last_known": known}
            index["projects"] = [item for item in index["projects"] if item["id"] != manifest["id"]]
            index["projects"].insert(0, entry)
            index["projects"] = index["projects"][:500]
            self._write_index(index)

    def _remember_summary(self, project_id: str, summary: dict[str, Any]) -> None:
        # The project manifest is authoritative. This secondary snapshot only
        # improves the recent-project card if its folder later becomes unavailable.
        with self._lock:
            try:
                index = self._read_index()
                entry = next((item for item in index["projects"] if item["id"] == project_id), None)
                if entry is None:
                    return
                known = _last_known_project_summary(summary)
                previous = entry.get("last_known") or {}
                # A manifest update does not carry queue results. Keep a prior
                # positive observation as historical information; list() can
                # still show the live result state while the folder is available.
                known["has_results"] = known["has_results"] or previous.get("has_results") is True
                entry["last_known"] = known
                self._write_index(index)
            except (OSError, ValueError):
                # This cache is advisory and must not turn a durable manifest
                # update into an apparent failure.
                pass

    def _load_directory(self, directory: Path) -> dict[str, Any]:
        _reject_link(directory, "Project directory")
        resolved = directory.expanduser().resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError("Selected project path is not a directory")
        path = resolved / PROJECT_FILENAME
        _reject_link(path, "Project manifest")
        try:
            manifest = read_json(path, limit=MAX_PROJECT_BYTES)
        except FileNotFoundError:
            raise ValueError("Selected folder is not a SARVEX project; its data were left untouched") from None
        self._validate_manifest(manifest)
        return manifest

    @staticmethod
    def _validate_manifest(manifest: Any) -> None:
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != PROJECT_SCHEMA
                or not isinstance(manifest.get("id"), str) or not _ID.fullmatch(manifest["id"])
                or not isinstance(manifest.get("name"), str) or not manifest["name"].strip()
                or type(manifest.get("revision")) is not int or manifest["revision"] < 1
                or not isinstance(manifest.get("run_ids"), list) or len(manifest["run_ids"]) > 1000
                or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in manifest["run_ids"])):
            raise ValueError("Project manifest is incomplete or has an unsupported format")
        fingerprints = manifest.get("run_input_fingerprints", {})
        if (not isinstance(fingerprints, dict) or len(fingerprints) > 1000
                or any(not isinstance(key, str) or not _ID.fullmatch(key)
                       or not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                       for key, value in fingerprints.items())):
            raise ValueError("Project run input fingerprints are invalid")
        if manifest.get("scientific_readiness") != "NOT_VALIDATED" or manifest.get("scientific_acceptance") is not False:
            raise ValueError("Project manifest cannot promote scientific acceptance")
        _validate_map_markers(manifest.get("map_markers", []))
        if "asf_cart" in manifest:
            _validate_asf_cart(manifest["asf_cart"])
        if "map_marker_identity" in manifest:
            _validate_marker_identity(manifest["map_marker_identity"], len(manifest.get("map_markers", [])))
        _clone_json(manifest)

    def create(self, name: str, parent_directory: str | Path) -> dict[str, Any]:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120 or any(ord(c) < 32 for c in name):
            raise ValueError("Project name must contain 1–120 printable characters")
        parent = Path(parent_directory).expanduser()
        _reject_link(parent, "Project parent directory")
        try:
            parent = parent.resolve(strict=True)
        except OSError:
            raise ValueError("Project parent directory is missing or inaccessible") from None
        if not parent.is_dir():
            raise ValueError("Project parent path is not a directory")
        project_id = uuid.uuid4().hex
        directory = parent / f"{_safe_directory_name(name.strip())}-{project_id[:8]}"
        directory.mkdir(mode=0o700, exist_ok=False)
        manifest = _new_manifest(name.strip(), project_id)
        try:
            atomic_json(directory / PROJECT_FILENAME, manifest)
            self._register(manifest, directory)
        except BaseException:
            # The durable project file is intentionally retained if index
            # registration fails; the user can open it by selecting its folder.
            raise
        return manifest

    def open_path(self, path: str | Path) -> dict[str, Any]:
        selected = Path(path).expanduser()
        if selected.name.casefold() == PROJECT_FILENAME.casefold():
            selected = selected.parent
        manifest = self._load_directory(selected)
        directory = selected.resolve(strict=True)
        self._register(manifest, directory)
        return manifest

    def get(self, project_id: str) -> tuple[dict[str, Any], Path]:
        project_id = _project_id(project_id)
        index = self._read_index()
        entry = next((item for item in index["projects"] if item["id"] == project_id), None)
        if entry is None:
            raise KeyError(project_id)
        directory = Path(entry["path"])
        try:
            manifest = self._load_directory(directory)
        except (OSError, ValueError) as exc:
            raise FileNotFoundError("Project moved or inaccessible; its saved path and data were preserved") from exc
        if manifest["id"] != project_id:
            raise ValueError("Project index points to a different project")
        return manifest, directory.resolve(strict=True)

    def update(self, project_id: str, revision: int, updates: dict[str, Any]) -> dict[str, Any]:
        if type(revision) is not int or revision < 1 or not isinstance(updates, dict) or not updates:
            raise ValueError("Supply the current project revision and at least one update")
        unknown = set(updates) - _EDITABLE
        if unknown:
            raise ValueError("Unsupported project fields: " + ", ".join(sorted(unknown)))
        updates = _clone_json(updates)
        with self._lock:
            current, directory = self.get(project_id)
            if current["revision"] != revision:
                raise ProjectConflict("Project changed in another window; reload it before saving")
            for key, value in updates.items():
                if key == "active_stage" and value not in _STAGES:
                    raise ValueError("Unknown project stage")
                if key == "display_mode" and value not in _MODES:
                    raise ValueError("Unknown project settings mode")
                if key == "method" and value not in _METHODS:
                    raise ValueError("Method must be SBAS, PS-InSAR, or unset")
                if key == "selected_products" and (not isinstance(value, list) or len(value) > 10000):
                    raise ValueError("Selected product list exceeds its bound")
                if key == "selected_burst_ids":
                    from .parent_slc import BURST_ID
                    from .asf_cart import MAX_CART
                    if (not isinstance(value, list) or len(value) > MAX_CART
                            or any(not isinstance(x, str) or not BURST_ID.fullmatch(x) for x in value)
                            or len(set(value)) != len(value)):
                        raise ValueError("Invalid selected burst identifiers")
                if key == "aoi_label" and (not isinstance(value, str) or len(value) > 240):
                    raise ValueError("AOI label exceeds its bound")
                current[key] = value
            if "map_markers" in updates and "map_marker_identity" not in updates:
                count = len(current["map_markers"]) if isinstance(current["map_markers"], list) else 0
                current["map_marker_identity"] = {"ids": list(range(1, count + 1)), "next_id": count + 1}
            configuration = current.get("configuration")
            if not isinstance(configuration, dict) or configuration.get("mode", "user") not in _MODES:
                raise ValueError("Project processing configuration is invalid")
            current["revision"] += 1
            current["updated_utc"] = utc_now()
            self._validate_manifest(current)
            atomic_json(directory / PROJECT_FILENAME, current)
            self._remember_summary(project_id, project_summary(current, []))
            return current

    def add_run(self, project_id: str, job_id: str, input_fingerprint: str | None = None) -> dict[str, Any]:
        _project_id(job_id)
        with self._lock:
            current, directory = self.get(project_id)
            fingerprint = input_fingerprint or project_input_fingerprint(current)
            if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                raise ValueError("Project run input fingerprint is invalid")
            if job_id in current["run_ids"]:
                return current
            if len(current["run_ids"]) >= 1000:
                raise ValueError("Project run history reached its storage limit")
            current["run_ids"].append(job_id)
            fingerprints = current.setdefault("run_input_fingerprints", {})
            fingerprints[job_id] = fingerprint
            current["revision"] += 1
            current["updated_utc"] = utc_now()
            atomic_json(directory / PROJECT_FILENAME, current)
            self._remember_summary(project_id, project_summary(current, []))
            return current

    def list(self, queue_jobs: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        with self._lock:
            index = self._read_index()
            jobs = {item.get("id"): item for item in (queue_jobs or []) if isinstance(item, dict)}
            result = []
            changed = False
            for entry in index["projects"]:
                try:
                    manifest = self._load_directory(Path(entry["path"]))
                    if manifest["id"] != entry["id"]:
                        raise ValueError("Project index points to a different project")
                    summary = project_summary(manifest, jobs.values())
                    summary["path"] = entry["path"]
                    summary["last_opened_utc"] = entry.get("last_opened_utc")
                    known = _last_known_project_summary(summary)
                    previous = entry.get("last_known") or {}
                    known["has_results"] = known["has_results"] or previous.get("has_results") is True
                    if entry.get("last_known") != known:
                        entry["last_known"] = known
                        changed = True
                    result.append(summary)
                except (OSError, ValueError):
                    known = entry.get("last_known") or {}
                    has_results = known.get("has_results") is True
                    result.append({
                        "id": entry["id"],
                        "name": known.get("name") or "Проект недоступний",
                        "path": entry["path"],
                        "aoi_label": known.get("aoi_label") or "Метадані недоступні",
                        "period": known.get("period") or {"start": None, "end": None},
                        "method": known.get("method"),
                        "active_stage": known.get("active_stage") or "data",
                        "updated_utc": known.get("updated_utc"),
                        "availability": "MOVED_OR_INACCESSIBLE",
                        "summary_source": "LAST_KNOWN" if known else "UNAVAILABLE",
                        "last_opened_utc": entry.get("last_opened_utc"),
                        "has_results": has_results,
                        "results_freshness": "UNKNOWN",
                        "processing_state": "UNKNOWN",
                        "user_state": "NEEDS_ATTENTION",
                    })
            if changed:
                try:
                    self._write_index(index)
                except OSError:
                    pass
        return result


def project_summary(manifest: dict[str, Any], queue_jobs: Any = ()) -> dict[str, Any]:
    run_ids = set(manifest.get("run_ids", []))
    runs = [item for item in queue_jobs if item.get("id") in run_ids or item.get("project_id") == manifest.get("id")]
    runs.sort(key=lambda item: item.get("created_utc", ""))
    latest = runs[-1] if runs else None
    active_runs = [item for item in runs if item.get("state") in {"QUEUED", "RUNNING", "CANCELLING"}]
    active = active_runs[-1] if active_runs else None
    completed = [item for item in runs if item.get("state") == "COMPLETED"]
    has_results = any(bool((item.get("result") or {}).get("products") or (item.get("result") or {}).get("asf_stack_report"))
                      for item in completed)
    current_fingerprint = project_input_fingerprint(manifest)
    fingerprints = manifest.get("run_input_fingerprints", {})
    result_runs = [item for item in completed if (item.get("result") or {}).get("products")
                   or (item.get("result") or {}).get("asf_stack_report")]
    stale_result_job_ids = [item.get("id") for item in result_runs
                            if fingerprints.get(item.get("id"))
                            and fingerprints[item.get("id")] != current_fingerprint]
    latest_result = result_runs[-1] if result_runs else None
    latest_result_fingerprint = fingerprints.get(latest_result.get("id")) if latest_result else None
    freshness = ("NONE" if not latest_result else
                 "UNKNOWN" if not latest_result_fingerprint else
                 "CURRENT" if latest_result_fingerprint == current_fingerprint else "STALE")
    if active:
        processing_state = active["state"]
        user_state = "RUNNING"
    elif latest and latest.get("state") in {"FAILED", "CANCELLED", "INTERRUPTED"}:
        processing_state = latest["state"]
        user_state = "NEEDS_ATTENTION"
    elif has_results:
        processing_state = "COMPLETED"
        user_state = "COMPLETED"
    elif latest:
        processing_state = latest.get("state", "UNKNOWN")
        user_state = "PARTIAL_RESULTS" if completed else "DRAFT"
    else:
        processing_state = "NOT_STARTED"
        user_state = "READY_TO_RUN" if manifest.get("method") and manifest.get("configuration", {}).get("values") else "DRAFT"
    query = manifest.get("search_request") or {}
    selected = manifest.get("selected_products") or []
    return {
        "id": manifest["id"], "name": manifest["name"], "path": manifest.get("path"),
        "aoi_label": manifest.get("aoi_label") or ("AOI задана" if manifest.get("aoi") else "Територію не вибрано"),
        "period": {"start": query.get("start", query.get("start_date")),
                   "end": query.get("end", query.get("end_date"))},
        "selected_count": len(selected), "method": manifest.get("method"),
        "user_state": user_state, "processing_state": processing_state,
        "active_stage": manifest.get("active_stage", "data"), "updated_utc": manifest.get("updated_utc"),
        "has_results": has_results, "results_freshness": freshness,
        "stale_result_job_ids": stale_result_job_ids,
        "run_count": len(runs), "latest_job_id": latest.get("id") if latest else None,
        "active_job_id": active.get("id") if active else None,
        "availability": "AVAILABLE",
    }


def project_input_fingerprint(manifest: dict[str, Any]) -> str:
    """Hash only saved project inputs that can change a processing result."""
    configuration = manifest.get("configuration") if isinstance(manifest.get("configuration"), dict) else {}
    snapshot = {
        "aoi": manifest.get("aoi"),
        "selected_products": manifest.get("selected_products"),
        "selected_stack": manifest.get("selected_stack"),
        "method": manifest.get("method"),
        "configuration": {key: configuration.get(key) for key in ("values", "acquisitions", "automatic_decisions")},
    }
    encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
