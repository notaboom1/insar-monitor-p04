"""Read-only processor preflight; never download data or execute SAR processing."""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def probe(command: list[str]) -> dict:
    try:
        run = subprocess.run(command, capture_output=True, timeout=20, check=False)
        def decode(raw: bytes) -> str:
            encoding = "utf-16-le" if b"\x00" in raw[:100] else "utf-8"
            return raw.decode(encoding, errors="replace")[:4096]
        return {"command": command, "exit_code": run.returncode,
                "stdout": decode(run.stdout), "stderr": decode(run.stderr)}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"command": command, "error": type(exc).__name__}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a fresh evidence output; existing evidence is preserved")
    commands = {name: shutil.which(name) for name in
                ("docker", "wsl", "stackSentinel.py", "topsApp.py")}
    modules = {}
    for name in ("isce", "isceobj", "iscesys"):
        try:
            spec = importlib.util.find_spec(name)
            modules[name] = {"found": spec is not None,
                             "origin": spec.origin if spec else None}
        except (ImportError, ValueError):
            modules[name] = {"found": False, "origin": None}
    native_ready = (platform.system() == "Linux" and
                    all(item["found"] for item in modules.values()) and
                    commands["stackSentinel.py"] is not None)
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(), "python": sys.executable,
        "commands": commands, "modules": modules,
        "status": "ISCE2_RUNTIME_DISCOVERED_NOT_PROCESSING_VALIDATED" if native_ready
                  else "ISCE2_RUNTIME_NOT_DISCOVERED",
        "scientific_readiness": "NOT_VALIDATED",
        "network_requests": 0, "processing_executed": False,
        "limitations": ["Discovery does not validate compiled extensions, processor versions, or scientific results.",
                        "Docker availability alone does not prove an ISCE2 image exists.",
                        "Windows Python discovery does not inspect packages inside Linux distributions."],
    }
    if platform.system() == "Windows" and commands["wsl"]:
        report["wsl_status"] = probe([commands["wsl"], "--status"])
        report["wsl_distributions"] = probe([commands["wsl"], "--list", "--quiet"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(report["status"])
    return 0 if native_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
