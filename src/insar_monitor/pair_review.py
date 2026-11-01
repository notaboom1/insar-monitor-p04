"""Offline review of explicit SAR-only candidates, never a displacement processor."""
from __future__ import annotations

import csv
from datetime import date
import hashlib
from html import escape
import io
import json
import math
import re
from pathlib import Path, PurePosixPath


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError("LOS values must be finite numbers")
    return float(value)


def _day(value: str) -> str:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Epochs must use YYYY-MM-DD")
    return value


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _load_pair_result(path: Path) -> tuple[dict, list[tuple[str, Path]]]:
    """Check the review contract, candidate arithmetic, coverage, and attached hashes."""
    path = Path(path)
    if path.stat().st_size > 8_000_000:
        raise ValueError("Pair review input exceeds 8 MB")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        raise ValueError("Unsupported pair review schema")
    if doc.get("scientific_status") != "NOT_VALIDATED" or doc.get("physical_validation_complete") is not False:
        raise ValueError("This diagnostic importer cannot accept or promote scientific validation")
    if doc.get("GNSS_displacement_used_for_selection") is not False:
        raise ValueError("Candidate selection must explicitly exclude GNSS displacement")
    pair = doc["pair"]
    if (pair["units"] != "mm" or pair["contrast"] != "target_minus_reference"
            or pair["target"] == pair["reference"]):
        raise ValueError("Require distinct targets, millimetres, and an explicit signed contrast")
    ref = _day(pair["reference_date"])
    cycle_mm = _number(doc["cycle_mm"])
    if cycle_mm <= 0:
        raise ValueError("Cycle spacing must be positive")
    models = doc["models"]
    if not isinstance(models, list) or not 1 <= len(models) <= 1000:
        raise ValueError("Require 1 to 1000 explicit candidate models")
    model_ids = [model["id"] for model in models]
    if any(not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,199}", mid) for mid in model_ids) or len(set(model_ids)) != len(model_ids):
        raise ValueError("Model IDs must be unique nonempty strings")
    epochs = doc["epochs"]
    if not isinstance(epochs, list) or not 2 <= len(epochs) <= 10000:
        raise ValueError("Require a bounded multi-epoch result")
    dates = [_day(epoch["date"]) for epoch in epochs]
    if dates != sorted(set(dates)) or ref not in dates:
        raise ValueError("Epochs must be unique, sorted, and include the reference")
    rows = []
    for epoch in epochs:
        if epoch.get("accepted_los_mm") is not None:
            raise ValueError("Unvalidated candidates cannot contain an accepted LOS")
        wrapped = _number(epoch["wrapped_los_mm"])
        if abs(wrapped) > cycle_mm / 2 + 1e-6:
            raise ValueError("Wrapped LOS lies outside the declared principal interval")
        candidates = epoch["candidates"]
        if not isinstance(candidates, list) or not candidates:
            raise ValueError("Each epoch needs explicit candidate branches")
        cycles, seen = [], []
        for candidate in candidates:
            k = candidate["cycle"]
            if isinstance(k, bool) or not isinstance(k, int) or abs(k) > 100000:
                raise ValueError("Candidate cycles must be bounded integers")
            los = _number(candidate["los_mm"])
            if not math.isclose(los, wrapped + cycle_mm * k, rel_tol=0, abs_tol=1e-6):
                raise ValueError("Candidate LOS disagrees with its cycle and wrapped phase")
            members = candidate["model_ids"]
            if not isinstance(members, list) or not members or any(mid not in model_ids for mid in members):
                raise ValueError("Candidate model membership is missing or unknown")
            seen.extend(members)
            cycles.append(k)
        if len(set(cycles)) != len(cycles) or sorted(seen) != sorted(model_ids):
            raise ValueError("Every model must occur exactly once per epoch")
        is_ref = epoch["date"] == ref
        if is_ref and (abs(wrapped) > 1e-9 or cycles != [0]):
            raise ValueError("The reference zero is a gauge, not a measured displacement")
        state = "REFERENCE_ONLY" if is_ref else "COMMON_CANDIDATE" if len(cycles) == 1 else "AMBIGUOUS"
        # Recompute state; never trust an input 'accepted' or 'reliable' label.
        rows.append({**epoch, "state": state, "accepted_los_mm": None})
    evidence = doc["source_artifacts"]
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 64:
        raise ValueError("Attached source evidence is required")
    attachments, names = [], set()
    for entry in evidence:
        relative = PurePosixPath(entry["path"])
        if (relative.is_absolute() or ".." in relative.parts or "\\" in str(relative)
                or len(relative.parts) < 2 or relative.parts[0] != "evidence"):
            raise ValueError("Evidence must stay inside the bundle's evidence directory")
        name = relative.as_posix()
        if name in names:
            raise ValueError("Duplicate evidence path")
        names.add(name)
        source = (path.parent / name).resolve()
        if not source.is_relative_to(path.parent.resolve()) or not source.is_file():
            raise ValueError("Missing or escaping source evidence")
        if source.stat().st_size != entry["bytes"] or _digest(source) != entry["sha256"]:
            raise ValueError("Source evidence integrity check failed")
        attachments.append((name, source))
    return {**doc, "epochs": rows, "source_integrity": "VERIFIED"}, attachments


def load_pair_result(path: Path) -> tuple[dict, list[tuple[str, Path]]]:
    try:
        return _load_pair_result(path)
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"Malformed pair review document: {type(exc).__name__}") from None


def _html(doc: dict) -> str:
    pair = doc["pair"]
    title = escape(f"{pair['target']} − {pair['reference']}")
    rows, points = [], []
    width, height = 960, 270
    days = [date.fromisoformat(row["date"]).toordinal() for row in doc["epochs"]]
    span = max(days) - min(days)
    limit = doc["cycle_mm"] / 2
    labels = {"REFERENCE_ONLY": "Опорний нуль", "COMMON_CANDIDATE": "Спільний кандидат", "AMBIGUOUS": "Неоднозначно"}
    for ordinal, row in zip(days, doc["epochs"]):
        x = 45 + (ordinal - min(days)) / span * (width - 70)
        y = 20 + (limit - row["wrapped_los_mm"]) / (2 * limit) * (height - 50)
        points.append(f'{x:.2f},{y:.2f}')
        branches = "; ".join(f"k={c['cycle']}: {c['los_mm']:+.3f}" for c in sorted(row["candidates"], key=lambda c: c["cycle"]))
        rows.append(f"<tr><td>{escape(row['date'])}</td><td>{row['wrapped_los_mm']:+.3f}</td><td>{escape(branches)}</td><td>{labels[row['state']]}</td></tr>")
    counts = {state: sum(r["state"] == state for r in doc["epochs"]) for state in labels}
    return f'''<!doctype html><html lang="uk"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — огляд результату</title><style>body{{font:16px system-ui;margin:0;background:#f4f6f8;color:#172b3a}}main{{max-width:1100px;margin:auto;padding:28px}}section{{background:white;border-radius:12px;padding:22px;margin:18px 0}}h1{{margin:8px 0}}.status{{color:#8b3600;font-weight:bold}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:10px;text-align:left;border-bottom:1px solid #dde4e9}}.scroll{{overflow:auto}}svg{{width:100%;height:auto}}small{{color:#536877}}code{{overflow-wrap:anywhere}}</style>
<main><small>InSAR Monitor · локальний огляд наявного розрахунку</small><h1>{title}</h1><p class="status">NOT_VALIDATED — незалежна фізична перевірка не завершена</p>
<section><b>{escape(pair['track'])}</b><p>Опорна дата: {escape(pair['reference_date'])}. Знак: {title}. Одиниці: мм LOS, не вертикаль.</p><p>Дат: {len(doc['epochs'])}; спільних кандидатів: {counts['COMMON_CANDIDATE']}; неоднозначних: {counts['AMBIGUOUS']}. Опорний нуль до цих підсумків не входить.</p><p>Узгоджений кандидат ще не є прийнятим переміщенням. Програма не вибирає цикл і не усереднює суперечливі гілки.</p></section>
<section><h2>Загорнутий LOS</h2><p>Modulo {doc['cycle_mm']:.5f} мм. Стрибки через межу циклу не означають стрибків руху.</p><svg viewBox="0 0 {width} {height}" role="img" aria-label="Загорнутий LOS відносно опорної дати"><rect x="45" y="20" width="{width-70}" height="{height-50}" fill="#f1f5f8"/><line x1="45" y1="{20+(height-50)/2}" x2="{width-25}" y2="{20+(height-50)/2}" stroke="#a7bac8"/><polyline points="{' '.join(points)}" fill="none" stroke="#176b96" stroke-width="2"/>{''.join(f'<circle cx="{point.split(",")[0]}" cy="{point.split(",")[1]}" r="3" fill="#176b96"/>' for point in points)}<text x="4" y="24" font-size="12">+{limit:.2f}</text><text x="8" y="{height-30}" font-size="12">−{limit:.2f}</text><text x="45" y="{height-4}" font-size="12">{doc['epochs'][0]['date']}</text><text x="{width-110}" y="{height-4}" font-size="12">{doc['epochs'][-1]['date']}</text></svg></section>
<section><h2>Кандидати гілок</h2><p>Наведені значення — кандидати моделей. Їхній розмах не є довірчим інтервалом.</p><div class="scroll"><table><thead><tr><th>Дата</th><th>Modulo, мм</th><th>Цикл і кандидат LOS, мм</th><th>Стан</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>
<section><h2>Межі результату</h2><ul>{''.join('<li>'+escape(str(reason))+'</li>' for reason in doc['limitations'])}</ul><p>Цілісність доданих джерел: перевірено. Це не підтвердження фізичної точності.</p><p>Повні дані: <a href="result.json">JSON</a> · <a href="candidates.csv">CSV</a> · <a href="manifest.json">контрольні суми</a>.</p></section></main></html>'''


def export_pair_review(source: Path, output: Path) -> dict:
    """Export a checked, read-only review bundle into a NEW directory."""
    source, output = Path(source), Path(output)
    doc, attachments = load_pair_result(source)
    html = _html(doc)
    csv_stream = io.StringIO(newline="")
    writer = csv.writer(csv_stream)
    writer.writerow(["date", "wrapped_los_mm", "cycle", "candidate_los_mm", "model_ids", "state", "scientific_status"])
    for epoch in doc["epochs"]:
        for candidate in epoch["candidates"]:
            writer.writerow([epoch["date"], epoch["wrapped_los_mm"], candidate["cycle"], candidate["los_mm"], "|".join(candidate["model_ids"]), epoch["state"], "NOT_VALIDATED"])
    output.mkdir(parents=True, exist_ok=False)
    (output / "result.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    (output / "candidates.csv").write_text(csv_stream.getvalue(), encoding="utf-8-sig")
    (output / "index.html").write_text(html, encoding="utf-8")
    for relative, path in attachments:
        dest = output / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        expected = next(item for item in doc["source_artifacts"] if item["path"] == relative)
        if hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError("Source evidence changed during export")
        dest.write_bytes(data)
    manifest = {p.relative_to(output).as_posix(): {"bytes": p.stat().st_size, "sha256": _digest(p)} for p in output.rglob("*") if p.is_file()}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"status": "PAIR_REVIEW_EXPORTED", "scientific_status": "NOT_VALIDATED", "output": str(output), "epochs": len(doc["epochs"]), "accepted_displacement_available": False}
