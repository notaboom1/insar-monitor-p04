"""Read-only inventory of existing SARVEX ESD attempts. No SLC access or network."""
import argparse
from collections import Counter
import json
from pathlib import Path
import stat
import sys

NAMES = {'esd-auto-retry.json', 'esd-coreg-rejection.json'}
LIMIT = 32 * 1024**2


def linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def reports(root):
    if linked(root):
        raise ValueError("Supply the original location, not a link")
    if root.is_file():
        if root.name not in NAMES:
            raise ValueError("Supply an ESD retry or final rejection receipt")
        yield root
        return
    pending = [root]
    while pending:
        current = pending.pop()
        for item in current.iterdir():
            if linked(item):
                continue
            if item.name in NAMES and item.is_file():
                yield item
            elif item.is_dir() and not item.name.upper().endswith(".SAFE"):
                pending.append(item)


def read(path):
    if path.name not in NAMES or linked(path) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Invalid ESD receipt")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Report exceeds 32 MiB")
    return json.loads(data.decode("utf-8"))


def summarize(doc):
    if doc["schema_version"] == "sarvex-esd-coreg-rejection/1":
        if doc["status"] != "REJECTED":
            raise ValueError("Unexpected final receipt")
        return dict(stage="final", reference=doc["reference_acquisition_id"],
                    secondary=doc["secondary_acquisition_id"], code=doc["code"],
                    message=doc.get("message"), diagnostics=doc.get("diagnostics"),
                    evidence_complete=bool(doc.get("diagnostics")))
    if doc["schema_version"] != "sarvex-esd-auto-retry/1":
        raise ValueError("Unsupported report")
    attempts, pairs, issues = [], [], []
    for p in doc["pairs"]:
        key = (p["reference_acquisition_id"], p["secondary_acquisition_id"])
        entries = p.get("attempts") or []
        if not entries or any(any(x.get(f) is None for f in ("attempt", "phase", "sampling", "status")) for x in entries):
            issues.append([*key, "missing attempt details"])
        if any(key == (q["reference"], q["secondary"]) for q in pairs):
            issues.append([*key, "duplicate pair"])
        if not isinstance(entries, list):
            raise ValueError("Invalid attempts")
        if p.get("status") == "FAILED" and (p.get("error") or {}).get("code") == "ESD_AUTO_RETRY_FAILED":
            if len(entries) != 2 or any(x.get("status") != "REJECTED" for x in entries):
                issues.append([*key, "incomplete two-attempt evidence"])
        if p.get("status") not in {"ACCEPTED", "FAILED"}:
            issues.append([*key, "incomplete pair"])
        pairs.append(dict(reference=key[0], secondary=key[1], status=p.get("status"),
                          pair_code=(p.get("error") or {}).get("code"), attempts=len(entries)))
        for item in entries:
            diag = item.get("diagnostics") or {}
            screen = diag.get("range_screen") or {}
            pf = diag.get("preflight") or {}
            gate = diag.get("amplitude_correlation_gate") or {}
            center, width = screen.get("center_pixels"), screen.get("half_width_pixels")
            bound = None if center is None or width is None else abs(center) + width
            attempts.append(dict(reference=key[0], secondary=key[1], attempt=item.get("attempt"),
                grid=item.get("sampling"), stage=item.get("phase"), status=item.get("status"),
                code=item.get("code"), message=item.get("message"), patch_count=diag.get("patch_count",
                screen.get("patch_count")), amplitude_rejected=gate.get("rejected"), range_screen=screen,
                abs_center_plus_width_px=bound, preflight=pf, history=diag.get("history"),
                verification=item.get("verification"), diagnostics=diag,
                evidence_complete=all(p.get(k) is not None for k in ("swath", "pixel_roi", "windows", "config"))
                    if p.get("pixel_roi") is not None else
                    all(p.get(k) is not None for k in ("swath", "windows", "config"))))
    if not pairs:
        issues.append(["no pairs recorded"])
    return dict(stage="auto", status=doc.get("status"), pairs=pairs, issues=issues, attempts=attempts,
                rejected_attempt_codes=dict(Counter(a["code"] for a in attempts if a["code"] and a["status"] == "REJECTED")),
                distinct_failed_secondaries=sorted({p["secondary"] for p in pairs if p["status"] == "FAILED"}))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", type=Path, nargs="+", help="One or more local job folders or report files")
    args = cli.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    seen = set()
    errors = 0
    for i, root in enumerate(args.roots):
        try:
            for path in reports(root):
                key = path.resolve(strict=True)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    data = summarize(read(path))
                    print(json.dumps(dict(root_index=i, report=path.relative_to(root.parent if root.is_file() else root).as_posix(),
                                          data=data), ensure_ascii=True, allow_nan=False))
                except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
                    errors += 1
                    print(f"{path.name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        except (ValueError, OSError) as exc:
            errors += 1
            print(f"Root {i}: {exc}", file=sys.stderr)
    if not seen:
        print("No matching ESD receipts found", file=sys.stderr)
    return 2 if errors or not seen else 0


if __name__ == "__main__":
    raise SystemExit(main())
