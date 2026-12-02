"""Structured, bounded logs. Do not log AOI, request bodies, credentials or URLs."""
import json
import logging
from datetime import datetime, timezone

class JsonFormatter(logging.Formatter):
    def format(self, record):
        body = {"time": datetime.now(timezone.utc).isoformat(),
                "level": record.levelname, "logger": record.name,
                "event": record.getMessage()}
        for name in ("run_id", "request_id", "count", "attempt", "status_code", "elapsed_ms", "error_type"):
            if hasattr(record, name):
                body[name] = getattr(record, name)
        return json.dumps(body, ensure_ascii=False, allow_nan=False)

def configure_logging(level="INFO"):
    logger = logging.getLogger("insar_monitor")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    # HTTP clients otherwise log full query URLs, including a potentially private AOI.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
