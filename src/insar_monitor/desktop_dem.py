"""Local PS absolute-height DEM jobs and verified viewer publication."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import re
import uuid

from .desktop_jobs import atomic_json, read_json, sha256_file
from .path_safety import is_junction

MAX_CSV_BYTES = 512 * 1024**2
SCHEMA = "sarvex-desktop-ps-dem/1"


def submit_dem(queue, body, project_id=None):
    if project_id is not None and (not isinstance(project_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", project_id)):
        raise ValueError("Некоректний ідентифікатор проекту.")
    specification = prepare_dem(body)
    from .desktop_jobs import utc_now
    with queue._mutex:
        queue._require_running()
        job_id = uuid.uuid4().hex
        directory = queue.root / job_id
        directory.mkdir(mode=0o700)
        atomic_json(directory / "request.json", specification)
        atomic_json(directory / "preflight.json", {"ready": True, "status": "PS_DEM_INPUT_BOUND",
                    "scientific_acceptance": False})
        record = {"id": job_id, "label": "Модель висот PS", "kind": "ps_dem", "state": "QUEUED",
            "created_utc": utc_now(), "started_utc": None, "finished_utc": None,
            "scientific_readiness": "NOT_VALIDATED", "attempt": 0, "attempts": [],
            "request_sha256": sha256_file(directory / "request.json"),
            "preflight_sha256": sha256_file(directory / "preflight.json")}
        if project_id is not None:
            record["project_id"] = project_id
        atomic_json(directory / "job.json", record)
        queue._wake.set()
        return record


def _source_path(value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Вкажіть локальний CSV з абсолютними висотами PS.")
    path = Path(value).expanduser().absolute()
    if str(path).startswith(("\\\\", "//")) or any(
        p.is_symlink() or is_junction(p) for p in (path, *path.parents)
    ):
        raise ValueError("CSV має бути локальним файлом без символічних посилань.")
    if path.suffix.lower() != ".csv" or not path.is_file():
        raise ValueError("Виберіть наявний файл CSV.")
    if not 0 < path.stat().st_size <= MAX_CSV_BYTES:
        raise ValueError("CSV має бути непорожнім і не перевищувати 512 MiB.")
    return path


def prepare_dem(body):
    """Validate settings and bind the input file before queue admission."""
    from sarvex_ps_dem import DemConfig, PointSource
    from sarvex_ps_dem.reference import Reference

    if not isinstance(body, dict) or set(body) != {"input", "source", "config"}:
        raise ValueError("Потрібні input, source та config.")
    path = _source_path(body["input"])
    source, config = body["source"], body["config"]
    if not isinstance(source, dict) or not isinstance(config, dict):
        raise ValueError("Метадані джерела й параметри мають бути об’єктами.")
    if set(source) - {"source_id", "crs", "vertical_reference", "ground_selection"}:
        raise ValueError("Невідомі поля джерела висот.")
    for name in ("source_id", "crs", "vertical_reference"):
        if not isinstance(source.get(name), str) or not source[name].strip() or len(source[name]) > 512:
            raise ValueError(f"Вкажіть {name}.")
    try:
        src = PointSource(**source)
        cfg = DemConfig(**config)
        Reference(src, cfg)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    return {"schema_version": SCHEMA, "kind": "ps_dem", "input": str(path),
            "input_sha256": sha256_file(path), "source": asdict(src), "config": asdict(cfg)}


def iter_height_csv(path):
    """Read explicitly supplied absolute heights. No DEM-error conversion is performed."""
    import csv
    from sarvex_ps_dem import DemInputError, PSPoint

    def number(value):
        return float(value) if value and value.strip() else None

    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames or []
        fields = set(header)
        if len(fields) != len(header) or not {"id", "height_m", "coherence"} <= fields:
            raise DemInputError("CSV потребує унікальних полів id, height_m, coherence.")
        pair = fields & {"x", "y", "longitude", "latitude"}
        if pair == {"x", "y"}:
            x, y = "x", "y"
        elif pair == {"longitude", "latitude"}:
            x, y = "longitude", "latitude"
        else:
            raise DemInputError("CSV потребує x/y або longitude/latitude.")
        flags = {"": None, "0": False, "1": True, "false": False, "true": True}
        for row in reader:
            try:
                if None in row or None in row.values():
                    raise ValueError
                yield PSPoint(id=row["id"], x=number(row[x]), y=number(row[y]),
                    height_m=number(row["height_m"]), coherence=number(row["coherence"]),
                    height_error_m=number(row.get("height_error_m")),
                    residual_height_m=number(row.get("residual_height_m")),
                    ground_confirmed=flags[row.get("ground_confirmed", "").strip().lower()],
                    crs=row.get("crs", "").strip() or None,
                    vertical_reference=row.get("vertical_reference", "").strip() or None)
            except (ValueError, KeyError) as exc:
                raise DemInputError(f"Некоректний CSV у рядку {reader.line_num}.") from exc


def run_dem(directory, specification, progress, cancelled):
    from sarvex_ps_dem import DemConfig, PointSource, build_dem_from_ps
    if specification.get("schema_version") != SCHEMA or specification.get("kind") != "ps_dem":
        raise ValueError("Непідтримуваний запит DEM.")
    path = _source_path(specification["input"])
    if sha256_file(path) != specification["input_sha256"]:
        raise ValueError("Вхідний CSV змінився після подання задачі.")
    config = dict(specification["config"])
    if config.get("bounds") is not None:
        config["bounds"] = tuple(config["bounds"])
    output = directory / "output"
    output.mkdir(mode=0o700, exist_ok=True)
    def update(event):
        progress({"stage": "PS_DEM", "workflow_step": "build_dem",
                  "operation": event.stage, "fraction": event.fraction})
    result = build_dem_from_ps(iter_height_csv(path), source=PointSource(**specification["source"]),
        config=DemConfig(**config), output_dir=output / "ps-dem", progress=update, cancelled=cancelled)
    if cancelled():
        raise InterruptedError("Побудову DEM скасовано.")
    if sha256_file(path) != specification["input_sha256"]:
        raise ValueError("Вхідний CSV змінився під час побудови DEM.")
    return {"report_sha256": sha256_file(result.report_path)}


def verify_dem(directory, record, result):
    """Verify the queue receipt and every published raster before exposing a run."""
    if (result.get("schema_version") != "insar-native-job-result/1"
            or result.get("state") != "COMPLETED" or result.get("kind") != "ps_dem"
            or result.get("scientific_readiness") != "NOT_VALIDATED"
            or result.get("scientific_acceptance") is not False or result.get("products") != []):
        raise ValueError("Некоректний результат DEM.")
    if sha256_file(directory / "request.json") != record["request_sha256"]:
        raise ValueError("Запит DEM змінився.")
    if sha256_file(directory / "preflight.json") != record["preflight_sha256"]:
        raise ValueError("Перевірка DEM змінилася.")
    if read_json(directory / "output" / "job.json") != result:
        raise ValueError("Квитанція DEM не збігається.")
    run = directory / "output" / "ps-dem"
    if any(p.is_symlink() or is_junction(p) for p in (run, run.parent)):
        raise ValueError("Каталог DEM містить посилання.")
    report_path = run / "report.json"
    if sha256_file(report_path) != result["dem_report"]["report_sha256"]:
        raise ValueError("Звіт DEM змінився.")
    report = read_json(report_path)
    if report["schema_version"] != 1 or report["software"]["sarvex_ps_dem"] != "0.1.0":
        raise ValueError("Непідтримувана версія DEM.")
    for name in ("surface.tif", "residuals.tif", "fit_residuals.tif", "density.tif", "support.tif"):
        if sha256_file(run / name) != report["products"][name]["sha256"]:
            raise ValueError("Контрольна сума растра DEM не збігається.")
    return run, report


def publish_dem(directory, record, result, catalog):
    from sarvex_viewer import Product, Stage
    import hashlib
    import json
    run, report = verify_dem(directory, record, result)
    job = record["id"]
    if not re.fullmatch(r"[0-9a-f]{32}", job):
        raise ValueError("Некоректний ідентифікатор задачі.")
    relative = run.resolve().relative_to(catalog.root)
    stage = "ps-dem"
    catalog.register_stage(Stage(job_id=job, stage_id=stage, family="PS-InSAR", title="Модель висот PS"))
    grid = report["grid"]
    grid_id = hashlib.sha256(json.dumps(grid, sort_keys=True).encode()).hexdigest()
    layers = {"surface": ("dem", "Модель висот", "viridis"),
              "residuals": ("ps_height_residuals", "Залишки висот PS", "diverging"),
              "fit_residuals": ("fit_residuals", "Залишки опорних висот", "diverging"),
              "density": ("ps_density", "Щільність PS", "viridis"),
              "support": ("support_mask", "Просторова підтримка", "classes")}
    for stem, (kind, title, palette) in layers.items():
        name = stem + ".tif"
        info = report["products"][name]
        metadata = {"provenance": report["source"]["source_id"], "parameters": report["parameters"],
            "grid_id": grid_id, "transform": grid["affine_a_b_c_d_e_f"], "palette": palette,
            "vertical_reference": report["height"]["vertical_reference"],
            "height_kind": report["height"]["kind"], "scientific_acceptance": False,
            "independent_validation": report["independent_validation"], "sha256": info["sha256"]}
        if stem == "support":
            metadata["labels"] = {"0": "Немає прогнозу", "1": "Інтерполяція", "2": "Є опора"}
        catalog.publish(Product(product_id=stage + "." + kind, job_id=job, stage_id=stage,
            product_type=kind, title=title, units=info["units"], file_path=(relative / name).as_posix(),
            crs=grid["output_crs"], nodata=info["nodata"], metadata=metadata))
    return {"url": "/result-viewer/?job=" + job + "&stage=" + stage}
