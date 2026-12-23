"""Confirmation is an operator workflow decision, never scientific acceptance."""

from __future__ import annotations

import re
from pathlib import Path

from isce2_s1.coreg_checkpoint import geometry_config

from .desktop_jobs import (
    atomic_json,
    owned_product_directory,
    read_json,
    sha256_file,
    utc_now,
)


def completion(directory, record, result, spec):
    root = owned_product_directory(directory, "output/safe_stack")
    source = root / "manifest.json"
    doc = read_json(source, limit=32 * 1024**2)
    digest = sha256_file(source)
    if (
        doc.get("kind") != "ISCE2_S1_COMMON_REFERENCE_STACK"
        or doc.get("preparation_only") is not True
        or doc.get("status") != "COMPLETED"
        or doc.get("reference_date") != spec["reference_date"]
        or doc.get("pixel_roi") != spec.get("pixel_roi")
        or not doc.get("artifacts")
        or spec["kind"] != "safe_coreg"
        or result["products"] != []
        or set(doc["bursts"]) != set(spec["bursts"])
        or len(doc["dates"]) != len(spec["acquisitions"])
        or set(doc["coregistered"]) != set(doc["dates"]) - {spec["reference_date"]}
        or sha256_file(directory / "preflight.json") != record["preflight_sha256"]
        or not any(
            item["sha256"] == digest
            and Path(item["path"]).resolve() == source.resolve()
            for item in result["sources"]
        )
    ):
        raise ValueError("Preparation has no verified complete common-reference stack")
    return {"job_id": record["id"], "manifest_sha256": digest}


def approved_source(queue_root, spec, project_id):
    """Check immutable lineage on submission and again inside the worker."""
    link = spec["coreg_source"]
    if not re.fullmatch("[0-9a-f]{32}", link["job_id"]):
        raise ValueError("Invalid preparation ID")
    directory = owned_product_directory(queue_root, link["job_id"])
    job = read_json(directory / "job.json")
    request = read_json(directory / "request.json")
    decision = read_json(directory / "coreg-approval.json")
    root = owned_product_directory(directory, "output/safe_stack")
    if (
        job.get("project_id") != project_id
        or job["kind"] != "safe_coreg"
        or job["state"] != "COMPLETED"
        or job["completion"].get("coreg_source") != link
        or decision.get("source") != link
        or decision.get("confirmed") is not True
        or decision.get("request_sha256") != job["request_sha256"]
        or sha256_file(directory / "request.json") != job["request_sha256"]
        or sha256_file(root / "manifest.json") != link["manifest_sha256"]
        or sha256_file(root.parent / "job.json")
        != job["completion"]["pipeline_receipt_sha256"]
    ):
        raise ValueError(
            "A matching completed preparation must be confirmed in this project"
        )
    if any(
        spec.get(k) != request.get(k)
        for k in (
            "acquisitions",
            "auto_fetch_precise_orbits",
            "reference_date",
            "pixel_roi",
            "dem",
            "qualification_policy",
        )
    ) or geometry_config(spec["pair_config"]) != geometry_config(
        request["pair_config"]
    ):
        raise ValueError(
            "COREG_SOURCE_MISMATCH: inputs or geometry changed. Reopen preparation."
        )
    return root, request, job


def install_approval(app, queue):
    @app.post("/api/jobs/{job_id}/coreg/confirm")
    def confirm(job_id: str, body: dict):
        job = queue.get(job_id)
        if job["kind"] != "safe_coreg" or job["state"] != "COMPLETED":
            raise ValueError("Only a completed preparation can be confirmed")
        link = job["completion"]["coreg_source"]
        if (
            set(body) != {"confirm", "manifest_sha256", "project_id"}
            or body["confirm"] is not True
            or body["manifest_sha256"] != link["manifest_sha256"]
            or body["project_id"] != job.get("project_id")
        ):
            raise ValueError(
                "Explicit confirmation of the displayed preparation is required"
            )
        folder = owned_product_directory(queue.root, job_id)
        root = owned_product_directory(folder, "output/safe_stack")
        if sha256_file(root / "manifest.json") != link["manifest_sha256"]:
            raise ValueError("Preparation changed after publication")
        queue.request(job_id)
        atomic_json(
            folder / "coreg-approval.json",
            {
                "confirmed": True,
                "confirmed_utc": utc_now(),
                "request_sha256": job["request_sha256"],
                "source": link,
                "scientific_acceptance": False,
            },
        )
        return {"coreg_source": link, "scientific_acceptance": False}
