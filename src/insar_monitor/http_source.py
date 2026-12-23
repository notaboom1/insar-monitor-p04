"""Bounded ASF REST transport using only documented parameters.

There is no invented REST cursor. A full response is divided into smaller temporal
windows, with duplicate boundary products removed locally. Exhausted limits make
completeness false and block stack selection. No automatic SLC download occurs.
"""
from __future__ import annotations
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Any
import httpx
from .config import Settings

ASF_SEARCH_URL = "https://api.daac.asf.alaska.edu/services/search/param"
logger = logging.getLogger("insar_monitor.catalogue")


class CatalogueUnavailable(RuntimeError):
    pass


class CatalogueProtocolError(CatalogueUnavailable):
    pass


class CatalogueResponseTooLarge(CatalogueProtocolError):
    pass


@dataclass
class FetchResult:
    features: list[dict]
    complete: bool
    request_count: int


class AsfHttpSource:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client
        self.request_count = 0

    def lookup(self, params: dict, *, deadline: float) -> list[dict]:
        """Read a bounded, exact-identifier metadata query without a date window."""
        owned = self.client is None
        client = self.client or httpx.Client(follow_redirects=False,
                    headers={"User-Agent": "insar-monitor/0.3.0", "Accept": "application/geo+json,application/json"})
        try:
            return self._get(client, {**params, "output": "geojson"}, deadline, None,
                             max_attempts=self.settings.retries + 1)
        finally:
            if owned:
                client.close()

    def _get(self, client, params, deadline, record, *, max_attempts):
        cfg = self.settings
        attempts = 0
        for attempt in range(cfg.retries + 1):
            if attempts >= max_attempts:
                raise CatalogueUnavailable("ASF physical request budget exhausted; results are incomplete")
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise CatalogueUnavailable("Catalogue search deadline exceeded; no fallback data")
            try:
                timeout = httpx.Timeout(min(cfg.read_timeout_s, remaining),
                                        connect=min(cfg.connect_timeout_s, remaining))
                # Count at the transport boundary, including responses and transport failures.
                attempts += 1
                self.request_count += 1
                with client.stream("GET", ASF_SEARCH_URL, params=params, timeout=timeout) as response:
                    status = response.status_code
                    if status == 429 or status in {500, 502, 503, 504}:
                        if attempt == cfg.retries:
                            raise CatalogueUnavailable(f"ASF returned HTTP {status}; retry budget exhausted")
                        logger.warning("catalogue_retry", extra={"attempt": attempt+1,"status_code":status})
                        # Bound Retry-After; ignore untrusted or nonnumeric headers.
                        try: retry_after = min(10., max(0., float(response.headers.get("retry-after", 0))))
                        except ValueError: retry_after = 0.
                        delay = max(retry_after, cfg.retry_backoff_s * 2**attempt)
                    elif status != 200:
                        raise CatalogueUnavailable(f"ASF returned HTTP {status}; no substitute scenes returned")
                    else:
                        data = bytearray()
                        for chunk in response.iter_bytes():
                            data.extend(chunk)
                            if len(data) > cfg.max_response_bytes:
                                raise CatalogueResponseTooLarge("Catalogue response exceeds byte limit; narrow query")
                            if time.monotonic() > deadline:
                                raise CatalogueUnavailable("Catalogue search deadline exceeded while receiving metadata")
                        body = bytes(data)
                        if record: record(params, body, status)
                        try: payload = json.loads(body)
                        except (ValueError, UnicodeError) as exc:
                            raise CatalogueProtocolError("ASF did not return JSON metadata") from exc
                        if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
                            raise CatalogueProtocolError("Expected ASF GeoJSON FeatureCollection, not an empty/error substitute")
                        if any(not isinstance(f, dict) or f.get("type") != "Feature" or not isinstance(f.get("properties"), dict) for f in payload["features"]):
                            raise CatalogueProtocolError("Malformed ASF feature")
                        return payload["features"]
            except httpx.TransportError as exc:
                if attempt == cfg.retries:
                    raise CatalogueUnavailable(f"ASF connection failed ({type(exc).__name__}); no substitute scenes returned") from exc
                delay = cfg.retry_backoff_s * 2**attempt
                logger.warning("catalogue_retry", extra={"attempt":attempt+1,"error_type":type(exc).__name__})
            remaining = deadline-time.monotonic()
            if delay >= remaining:
                raise CatalogueUnavailable("Catalogue retry would exceed deadline")
            time.sleep(delay)
        raise AssertionError("unreachable")

    def fetch(self, params: dict, *, max_products: int, newest_first: bool = False,
              record: Callable[[dict, bytes, int], None] | None = None) -> FetchResult:
        owned = self.client is None
        client = self.client or httpx.Client(follow_redirects=False,
                    headers={"User-Agent":"insar-monitor/0.3.0", "Accept":"application/geo+json,application/json"})
        cfg = self.settings
        self.request_count = 0
        deadline = time.monotonic()+cfg.search_deadline_s
        windows = [(datetime.fromisoformat(params["start"]), datetime.fromisoformat(params["end"]),0)]
        unique: dict[str,dict] = {}
        complete = True
        try:
            while windows:
                if len(unique) >= max_products:
                    # Unvisited windows may contain more products.
                    complete = False
                    break
                if self.request_count >= cfg.max_requests:
                    complete = False
                    break
                lo, hi, depth = windows.pop()
                limit = min(cfg.page_size, max_products) + 1
                p = {**params, "start":lo.isoformat(), "end":hi.isoformat(), "maxResults":limit,"output":"geojson"}
                try:
                    features = self._get(client, p, deadline, record,
                                         max_attempts=cfg.max_requests-self.request_count)
                except CatalogueResponseTooLarge:
                    if depth >= 25 or (hi-lo).total_seconds() <= 1:
                        raise
                    midpoint = lo + (hi-lo)/2
                    halves = [(midpoint,hi,depth+1),(lo,midpoint,depth+1)]
                    windows.extend(reversed(halves) if newest_first else halves)
                    continue
                if len(features) >= limit and depth < 25 and (hi-lo).total_seconds()>1:
                    midpoint = lo + (hi-lo)/2
                    halves = [(midpoint,hi,depth+1),(lo,midpoint,depth+1)]
                    windows.extend(reversed(halves) if newest_first else halves)
                    continue  # capped parent window is not evidence of completeness
                if len(features) >= limit:
                    complete = False
                for f in features:
                    ident = f["properties"].get("fileID") or f["properties"].get("sceneName")
                    if not isinstance(ident,str) or not ident:
                        raise CatalogueProtocolError("Catalogue feature has no unique product identifier")
                    if ident in unique and unique[ident] != f:
                        raise CatalogueProtocolError("Conflicting metadata for the same product in one search")
                    unique[ident] = f
                    if len(unique)>max_products:
                        complete = False
                        break
                if len(unique)>max_products: break
            return FetchResult(list(unique.values())[:max_products], complete, self.request_count)
        finally:
            if owned: client.close()
