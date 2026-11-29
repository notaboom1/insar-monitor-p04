"""Conservative evidence-ledger evaluator; not the complete P2.2 quality product."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any


IMPLEMENTED = True  # Conservative evidence-ledger evaluator only.
LEDGER_CORE_IMPLEMENTED = True
TODO_ID = "P2.2"
MAX_LEDGER_BYTES = 8 * 1024 * 1024
_STATUSES = {"PASS", "FAIL", "INCONCLUSIVE", "BLOCKED", "NOT_APPLICABLE"}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_AGGREGATE_ORDER = ("FAIL", "BLOCKED", "INCONCLUSIVE", "PASS", "NOT_APPLICABLE")


def _verify_evidence(item: Any, root: Path) -> tuple[bool, str | None]:
    if not isinstance(item, dict):
        return False, "Evidence entry must be an object."
    rel = item.get("path")
    digest = item.get("sha256")
    size = item.get("bytes")
    if (not isinstance(rel, str) or not rel or "\\" in rel or
            PureWindowsPath(rel).is_absolute() or PureWindowsPath(rel).drive or
            PurePosixPath(rel).is_absolute() or ".." in PurePosixPath(rel).parts or
            not isinstance(digest, str) or not _SHA256.fullmatch(digest) or
            isinstance(size, bool) or not isinstance(size, int) or size < 0):
        return False, "Evidence path, byte count, or SHA-256 is invalid."
    unresolved = root / Path(*PurePosixPath(rel).parts)
    current = root
    for part in PurePosixPath(rel).parts:
        current = current / part
        if current.is_symlink():
            return False, "Evidence path contains a symbolic link."
    candidate = unresolved.resolve()
    if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
        return False, "Evidence file is missing or escapes the evidence root."
    if candidate.stat().st_size != size:
        return False, "Evidence byte count does not match the ledger."
    h = hashlib.sha256()
    with candidate.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != digest:
        return False, "Evidence SHA-256 does not match the ledger."
    return True, None


def assess_ledger(document: Any, evidence_root: str | Path) -> dict[str, Any]:
    """Check evidence completeness and report conservative gate dispositions.

    A PASS describes only the declared evidence gate. `scientific_readiness` is
    intentionally fixed at NOT_VALIDATED; external scientific review is separate.
    """
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("Unsupported evidence-ledger schema.")
    scope = document.get("scope")
    gates = document.get("gates")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("Ledger scope is required.")
    if not isinstance(gates, list) or not 1 <= len(gates) <= 1000:
        raise ValueError("Ledger must contain 1 to 1000 gates.")
    root = Path(evidence_root).resolve()
    rows = []
    seen_ids = set()
    for gate in gates:
        if not isinstance(gate, dict):
            raise ValueError("Each gate must be an object.")
        gate_id = gate.get("id")
        status = gate.get("status")
        if not isinstance(gate_id, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,99}", gate_id):
            raise ValueError("Gate ID is invalid.")
        if gate_id in seen_ids:
            raise ValueError("Gate IDs must be unique.")
        seen_ids.add(gate_id)
        if not isinstance(status, str) or status not in _STATUSES:
            raise ValueError(f"Unsupported status for gate {gate_id}.")
        reasons = []
        observation = gate.get("observation")
        uncertainty = gate.get("uncertainty")
        limitations = gate.get("limitations")
        if not isinstance(observation, str) or not observation.strip():
            reasons.append("Observation is missing.")
        if not isinstance(uncertainty, str) or not uncertainty.strip():
            reasons.append("Uncertainty scope is missing.")
        if not isinstance(limitations, list) or any(
                not isinstance(x, str) or not x.strip() for x in limitations):
            reasons.append("Limitations must be a list of non-empty strings.")
        evidence = gate.get("evidence")
        source_digests: set[str] = set()
        if status == "NOT_APPLICABLE":
            if not isinstance(limitations, list) or not limitations:
                reasons.append("Not-applicable gates require an explicit reason.")
        elif not isinstance(evidence, list) or not evidence:
            reasons.append("Source evidence is missing.")
        elif len(evidence) > 64:
            raise ValueError(f"Gate {gate_id} exceeds the 64-source evidence limit.")
        else:
            for item in evidence:
                valid, reason = _verify_evidence(item, root)
                if not valid:
                    reasons.append(reason or "Evidence validation failed.")
                else:
                    source_digests.add(item["sha256"])
        requires_holdout = gate.get("requires_holdout", False)
        if not isinstance(requires_holdout, bool):
            reasons.append("requires_holdout must be a boolean.")
        if requires_holdout is True:
            heldout = gate.get("heldout_evidence")
            if not isinstance(heldout, list) or not heldout:
                reasons.append("Required held-out evidence is missing.")
            elif len(heldout) > 64:
                raise ValueError(f"Gate {gate_id} exceeds the 64 held-out evidence limit.")
            else:
                for item in heldout:
                    valid, reason = _verify_evidence(item, root)
                    if not valid:
                        reasons.append(reason or "Held-out evidence validation failed.")
                    elif item["sha256"] in source_digests:
                        reasons.append("Held-out evidence reuses source evidence content.")
        checked_status = "BLOCKED" if reasons else status
        rows.append({"id": gate_id, "declared_status": status, "status": checked_status,
                     "evidence_count": len(evidence) if isinstance(evidence, list) else 0,
                     "heldout_evidence_count": len(gate.get("heldout_evidence", []))
                     if isinstance(gate.get("heldout_evidence"), list) else 0,
                     "reasons": reasons, "limitations": limitations if isinstance(limitations, list) else []})
    statuses = {row["status"] for row in rows}
    overall = next(status for status in _AGGREGATE_ORDER if status in statuses)
    return {"schema_version": 1, "scope": scope, "gate_status": overall,
            "scientific_readiness": "NOT_VALIDATED", "gates": rows,
            "limitations": ["Evidence-gate PASS is not scientific acceptance.",
                            "Distinct evidence content does not establish independent observations.",
                            "This evaluator does not estimate uncertainty or validate geodetic methods."]}


def load_and_assess_ledger(path: str | Path) -> dict[str, Any]:
    """Load a bounded JSON ledger; evidence paths are relative to its directory."""
    path = Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_LEDGER_BYTES:
        raise ValueError("Ledger is missing, linked, or exceeds the 8 MiB limit.")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("Ledger is not valid UTF-8 JSON.") from None
    return assess_ledger(document, path.parent)
