"""ASF REST catalogue adapter, retaining the M0 SDK injection boundary.

The adapter never substitutes example products for an unavailable catalogue.
Public search requires internet; downloading is a separate authenticated action.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import urlparse
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx
from shapely.geometry import shape

from .aoi import buffered_aoi, parse_aoi, coverage_fraction, provider_search_polygon
from .config import Settings, load_settings
from .http_source import AsfHttpSource, CatalogueUnavailable
from .provenance import RunStore
from .stacks import rank_slc_stacks
from .models import DiscoveryResult, Scene, SearchRequest


logger = logging.getLogger("insar_monitor.catalogue")


class ProductFiltered(ValueError):
    """Legitimate product not matching requested channel, mode or type."""


def summarise_metadata_issues(rejected: list[dict[str, str]]) -> dict[str, int]:
    """Return bounded reason codes without exposing raw provider metadata."""
    prefixes = (
        ("Missing or invalid polarization metadata", "INVALID_POLARIZATION"),
        ("Missing acquisition time", "INVALID_TIME"),
        ("Invalid isoformat string", "INVALID_TIME"),
        ("Missing/invalid footprint", "INVALID_FOOTPRINT"),
        ("Missing fullBurstID", "MISSING_BURST_ID"),
        ("fullBurstID does not agree", "BURST_ID_MISMATCH"),
        ("Provider pathNumber", "INVALID_ORBIT"),
        ("Provider orbit", "INVALID_ORBIT"),
        ("Unknown Sentinel-1 platform", "UNKNOWN_PLATFORM"),
        ("Provider download URL", "INVALID_DOWNLOAD_URL"),
    )
    counts = Counter()
    for item in rejected:
        if item.get("category") != "INVALID_METADATA":
            continue
        reason = item.get("reason", "")
        code = next((code for prefix, code in prefixes if reason.startswith(prefix)),
                    "SCENE_VALIDATION_FAILED" if "validation error for Scene" in reason else "OTHER_INVALID_METADATA")
        counts[code] += 1
    return dict(sorted(counts.items()))


def _date(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    # Provider timestamps without offsets are documented as UTC.
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _frame_number(value: Any) -> int | None:
    """Preserve the provider's optional frame number without inventing one."""
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,4}", str(value)):
        return None
    number = int(value)
    return number if 0 <= number <= 7200 else None


def normalise_product(product: Any, polarization: str) -> Scene:
    p = product.properties
    burst = p.get("burst") or {}
    channels = str(p.get("polarization", "")).upper().replace("/", "+").split("+")
    if not channels or any(c not in {"VV","VH","HH","HV"} for c in channels):
        raise ValueError("Missing or invalid polarization metadata")
    if polarization not in channels:
        raise ProductFiltered(f"Selected polarization {polarization} absent from {channels}")
    kind = str(p["processingLevel"]).upper()
    if kind not in {"SLC", "BURST"}:
        raise ProductFiltered(f"Not a complex SLC/BURST product: {kind}")
    swath = burst.get("subswath")
    mode = str(p.get("beamModeType") or p.get("beamMode") or "")
    if kind == "BURST" and swath:
        mode = str(swath)[:2]
    if mode != "IW":
        raise ProductFiltered(f"IW adapter supports IW only, received {mode!r}")
    acquired = _date(p.get("startTime"))
    if acquired is None:
        raise ValueError("Missing acquisition time")
    footprint = product.geometry
    if not footprint or shape(footprint).geom_type not in {"Polygon", "MultiPolygon"} or shape(footprint).is_empty or not shape(footprint).is_valid:
        raise ValueError("Missing/invalid footprint")
    full_id = burst.get("fullBurstID")
    if kind == "BURST" and not full_id:
        raise ValueError("Missing fullBurstID; cannot form a safe temporal stack")
    if kind == "BURST":
        match = re.fullmatch(r"(\d{3})_(\d+)_((?:IW)[123])", str(full_id))
        # ASF's fullBurstID prefix can differ from the platform's pathNumber.
        # Keep both identities and validate the burst number and swath independently.
        relative_burst = burst.get("relativeBurstID")
        if (not match or not 1 <= int(match[1]) <= 175 or match[3] != swath
                or (relative_burst is not None and
                    (isinstance(relative_burst, bool) or not re.fullmatch(r"[0-9]+", str(relative_burst))
                     or int(relative_burst) != int(match[2])))):
            raise ValueError("fullBurstID does not agree with subswath/relative burst ID")
    raw_bytes = p.get("bytes")
    # Do not silently truncate fractional orbit numbers from malformed provider metadata.
    for field in ("pathNumber", "orbit"):
        if isinstance(p[field], bool) or not re.fullmatch(r"[0-9]+", str(p[field])):
            raise ValueError(f"Provider {field} must be an integer")
    platform = str(p["platform"]).upper().replace("SENTINEL-", "Sentinel-")
    if not re.fullmatch(r"Sentinel-1[ABCD]", platform):
        raise ValueError("Unknown Sentinel-1 platform in provider metadata")
    url = p.get("url")
    parent = None
    if url:
        parsed = urlparse(str(url))
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Provider download URL must be HTTPS without credentials")
        if kind == "BURST":
            # Derive only from a catalogued ASF URL, never by guessing fullBurstID.
            match = re.search(r"/(S1[ABCD]_IW_SLC__[A-Z0-9_]+)(?:/|\.zip)",parsed.path)
            if match: parent = match[1]
    availability = ("ON_DEMAND_AUTH_REQUIRED" if kind=="BURST" else
                    "CATALOGUED_DOWNLOAD_UNVERIFIED") if url else "NO_DOWNLOAD_URL"
    return Scene(
        granule_id=str(p.get("sceneName") or p["fileID"]),
        platform=platform, direction={"A":"ASCENDING","ASC":"ASCENDING","D":"DESCENDING","DESC":"DESCENDING"}.get(str(p["flightDirection"]).upper(),str(p["flightDirection"]).upper()),
        relative_orbit=int(p["pathNumber"]), absolute_orbit=int(p["orbit"]),
        polarization=polarization, acquired_at=acquired,
        processing_date=_date(p.get("processingDate")), product_type=kind,
        footprint=footprint, size_bytes=None if raw_bytes is None else int(raw_bytes),
        full_burst_id=full_id, subswath=swath,
        group_id=p.get("groupID"), frame_number=_frame_number(p.get("frameNumber")), url=url,
        provider_product_id=p.get("fileID"), available_polarizations=channels,
        stopped_at=_date(p.get("stopTime")), availability=availability,
        burst_index=burst.get("burstIndex"), samples_per_burst=burst.get("samplesPerBurst"),
        parent_slc_id=parent,
        additional_urls=list(p.get("additionalUrls") or []),
    )


def summarise_stacks(products: list[Scene]) -> list[dict[str, Any]]:
    groups: dict[str, list[Scene]] = defaultdict(list)
    for product in products:
        groups[product.stack_key].append(product)
    result = []
    for key, group in sorted(groups.items()):
        epochs: dict[str, datetime] = {}
        for p in group:
            epochs[p.acquisition_id] = min(epochs.get(p.acquisition_id, p.acquired_at), p.acquired_at)
        dates = sorted(epochs.values())
        gaps = [(b-a).total_seconds()/86400 for a, b in zip(dates, dates[1:])]
        result.append({
            "stack_key": key, "direction": group[0].direction,
            "relative_orbit": group[0].relative_orbit, "polarization": group[0].polarization,
            "scene_count": len(group), "acquisition_count": len(dates),
            "start": dates[0].isoformat(), "end": dates[-1].isoformat(),
            "max_gap_days": max(gaps) if gaps else None,
            "platforms": sorted({p.platform for p in group}),
            "full_burst_ids": sorted({p.full_burst_id for p in group if p.full_burst_id}),
            "status": "CATALOGUE_CANDIDATE_NOT_PROCESSING_VALIDATED",
        })
    return result


def summarise_relative_orbits(products: list[Scene]) -> list[dict[str, Any]]:
    """Summarise matching catalogue products without implying processing readiness."""
    groups: dict[int, list[Scene]] = defaultdict(list)
    for product in products:
        groups[product.relative_orbit].append(product)
    return [{"relative_orbit": orbit,
             "directions": sorted({p.direction for p in group}),
             "platforms": sorted({p.platform for p in group}),
             "product_count": len(group),
             "acquisition_count": len({p.acquisition_id for p in group})}
            for orbit, group in sorted(groups.items())]


class AsfCatalogue:
    def __init__(self, sdk: Any | None = None, *, settings: Settings | None = None,
                 http_source: AsfHttpSource | None = None, persist: bool = True,
                 source_hash: str | None = None):
        self._sdk = sdk  # Optional compatibility boundary, never a runtime fallback.
        self.settings = settings or load_settings()
        self._custom_http_source = http_source is not None
        self.http_source = http_source or AsfHttpSource(self.settings)
        self.persist = persist and sdk is None
        self._source_hash = source_hash

    @staticmethod
    def _finish(store: RunStore, result: DiscoveryResult) -> DiscoveryResult:
        # finish() adds provenance to the serialized record. Keep the validated
        # scenes instead of validating every scene a second time.
        record = store.finish(result.model_dump(mode="json"))
        return result.model_copy(update={"provenance": record["provenance"]})

    def search(self, query: SearchRequest, *, bursts: bool = False, newest_first: bool = False,
               relative_orbit: int | None = None) -> DiscoveryResult:
        if query.relative_orbits is not None:
            if relative_orbit is not None:
                raise ValueError("Cannot override direction-specific relative orbits")
            store = RunStore(self.settings.data_dir, {"query": query.model_dump(mode="json"),
                             "bursts": bursts}, source_hash=self._source_hash) if self.persist else None
            try:
                selections = [(direction, orbit) for direction in query.directions
                    for orbit in (query.relative_orbits[direction] if isinstance(query.relative_orbits[direction], list)
                                  else [query.relative_orbits[direction]])]
                if not selections or query.max_products < len(selections):
                    raise ValueError("The product limit must cover each requested orbit")
                limit, remainder = divmod(query.max_products, len(selections))
                children = [query.model_copy(update={"directions": [direction], "relative_orbits": None,
                    "relative_orbit": orbit, "max_products": limit + (index < remainder)})
                    for index, (direction, orbit) in enumerate(selections)]
                # Each HTTP source tracks its own request count and deadline.
                # Preserve the sequential contract for injected SDKs and test sources.
                if len(children) > 1 and self._sdk is None and not self._custom_http_source:
                    # HTTPX clients support concurrent requests. Each source keeps
                    # independent request limits while connections are reused.
                    with httpx.Client(follow_redirects=False, headers={
                        "User-Agent": "insar-monitor/0.3.0", "Accept": "application/geo+json,application/json"
                    }) as client:
                        def search_child(child):
                            source = AsfHttpSource(self.settings)
                            source.client = client
                            return AsfCatalogue(settings=self.settings, persist=self.persist,
                                http_source=source,
                                source_hash=store.manifest["code_sha256"] if store else None).search(
                                    child, bursts=bursts, newest_first=newest_first)
                        with ThreadPoolExecutor(max_workers=min(4, len(children))) as pool:
                            results = list(pool.map(search_child, children))
                else:
                    results = [self.search(child, bursts=bursts, newest_first=newest_first) for child in children]
                products = [p for result in results for p in result.products]
                products.sort(key=lambda p: (p.stack_key, p.acquired_at, p.granule_id))
                result = DiscoveryResult(query=query, processing_aoi=results[0].processing_aoi,
                    products=products, rejected=[r for item in results for r in item.rejected],
                    catalogue_complete=all(item.catalogue_complete for item in results),
                    metadata_valid=all(item.metadata_valid for item in results),
                    query_kind="BURST" if bursts else "SLC",
                    stacks=summarise_stacks(products) if bursts else [],
                    warnings=list(dict.fromkeys(w for item in results for w in item.warnings)),
                    selection_status="DIRECTIONAL_CATALOGUE_ONLY",
                    provenance={"direction_queries": [item.provenance for item in results]})
                if store:
                    result = self._finish(store, result)
                return result
            except Exception as exc:
                if store:
                    store.fail(exc)
                raise
        aoi = buffered_aoi(query.aoi, query.reference_buffer_m)
        relative_orbit = query.relative_orbit if relative_orbit is None else relative_orbit
        if relative_orbit is not None and not 1 <= relative_orbit <= 175:
            raise ValueError("Invalid relative orbit")
        params = {"dataset":"SLC-BURST" if bursts else "SENTINEL-1",
                  "processingLevel":"BURST" if bursts else "SLC", "beamMode":"IW",
                  "platform": ",".join(query.platforms),
                  "intersectsWith": provider_search_polygon(aoi).wkt,
                  "start":query.start.isoformat(),"end":query.end.isoformat()}
        if len(query.directions)==1: params["flightDirection"] = query.directions[0]
        if bursts: params["polarization"] = query.polarization
        if relative_orbit is not None: params["relativeOrbit"] = relative_orbit
        if not bursts and query.frame_numbers: params["frame"] = ",".join(map(str, query.frame_numbers))
        elif not bursts and query.frame_number is not None: params["frame"] = query.frame_number
        if query.group_id: params["groupID"] = query.group_id
        store = RunStore(self.settings.data_dir, {"query":query.model_dump(mode="json"),
                         "bursts":bursts, "relative_orbit":relative_orbit}, source_hash=self._source_hash) if self.persist else None
        if store: store.manifest["settings"] = self.settings.model_dump(mode="json")
        logger.info("catalogue_search_started",extra={"run_id": store.run_id if store else None})
        try:
            if self._sdk is not None:
                sdk_params = {**params,"flightDirection":query.directions,"maxResults":query.max_products+1}
                sdk_params["platform"] = query.platforms
                raws=[]
                for page in self._sdk.search_generator(**sdk_params):
                    raws.extend(page)
                    if len(raws)>query.max_products: break
                complete = len(raws)<=query.max_products
                raws=raws[:query.max_products]
            else:
                options = {"newest_first": True} if newest_first else {}
                fetched=self.http_source.fetch(params,max_products=query.max_products,
                                               record=store.record if store else None, **options)
                complete=fetched.complete
                raws=[SimpleNamespace(properties=f["properties"],geometry=f.get("geometry")) for f in fetched.features]
            result = self.normalise(raws, query, aoi, bursts=bursts, complete=complete, relative_orbit=relative_orbit)
            if store:
                result=self._finish(store, result)
            logger.info("catalogue_search_completed",extra={"run_id":store.run_id if store else None,"count":len(result.products)})
            return result
        except Exception as exc:
            if store: store.fail(exc)
            logger.error("catalogue_search_failed",extra={"run_id":store.run_id if store else None,"error_type":type(exc).__name__})
            if isinstance(exc,(CatalogueUnavailable,ValueError)): raise
            raise CatalogueUnavailable(f"ASF catalogue request failed ({type(exc).__name__}); no substitute data returned") from exc

    @staticmethod
    def normalise(raws, query, aoi, *, bursts=False, complete=True, relative_orbit=None):
        products, rejected, seen = [], [], set()
        metadata_valid = True
        processing, target = parse_aoi(aoi), parse_aoi(query.aoi)
        for raw in raws:
            raw_id=str(raw.properties.get("fileID", "unknown"))
            channel = query.polarization
            if not bursts and query.slc_polarization:
                if query.slc_polarization == "ANY":
                    channel = str(raw.properties.get("polarization", "")).upper().replace("/", "+").split("+")[0]
                else:
                    channel = query.slc_polarization.split("+")[0]
            try: item=normalise_product(raw,channel)
            except ProductFiltered as exc:
                rejected.append({"granule_id":raw_id,"reason":str(exc),"category":"FILTERED"})
                continue
            except (ValueError,KeyError,TypeError,OverflowError) as exc:
                rejected.append({"granule_id":raw_id,"reason":str(exc),"category":"INVALID_METADATA"})
                metadata_valid=False
                continue
            reason=None
            if item.product_type != ("BURST" if bursts else "SLC"): reason="WRONG_PRODUCT_TYPE"
            elif not query.start<=item.acquired_at<query.end: reason="OUTSIDE_DATE_INTERVAL"
            elif item.direction not in query.directions: reason="WRONG_ORBIT_DIRECTION"
            elif item.platform not in query.platforms: reason="WRONG_PLATFORM"
            elif relative_orbit is not None and item.relative_orbit!=relative_orbit: reason="WRONG_RELATIVE_ORBIT"
            elif not bursts and query.frame_numbers and item.frame_number not in query.frame_numbers: reason="WRONG_FRAME"
            elif not bursts and query.frame_number is not None and item.frame_number != query.frame_number: reason="WRONG_FRAME"
            elif query.group_id and item.group_id != query.group_id: reason="WRONG_GROUP_ID"
            elif (not bursts and query.slc_polarization not in (None, "ANY")
                  and set(item.available_polarizations) != set(query.slc_polarization.split("+"))):
                reason="WRONG_PRODUCT_POLARIZATION"
            elif bursts and item.subswath not in query.subswaths: reason="WRONG_SUBSWATH"
            elif item.granule_id in seen: reason="DUPLICATE_PRODUCT_ID"
            else:
                footprint=shape(item.footprint)
                pc=coverage_fraction(footprint,processing)
                if pc<=0: reason="NO_POSITIVE_AREA_INTERSECTION"
                else:
                    item.processing_coverage_fraction=pc
                    item.target_coverage_fraction=coverage_fraction(footprint,target)
            if reason:
                rejected.append({"granule_id":raw_id,"reason":reason,"category":"FILTERED"})
                continue
            products.append(item); seen.add(item.granule_id)
        products.sort(key=lambda p:(p.stack_key,p.acquired_at,p.granule_id))
        if bursts:
            selection = {"stacks": summarise_stacks(products)}
        elif query.slc_polarization is not None:
            # The full-SAFE browser may include multiple channels. Stack ranking
            # requires a single processing channel, so keep this search catalogue-only.
            selection = {"stacks": [], "selection_status": "CATALOGUE_ONLY"}
        else:
            selection = rank_slc_stacks(products, query, aoi,
                catalogue_complete=complete, metadata_valid=metadata_valid)
        warnings=["Catalogue footprint is not valid-sample/phase coverage.",
                  "Download availability is UNVERIFIED; catalogue membership does not prove access.",
                  "No coherence, perpendicular baselines or cross-platform processing validation.",
                  "No PS/SBAS method selection or deformation processing in this module."]
        if not complete: warnings.append("SEARCH_TRUNCATED: selection and subset plans are blocked.")
        if not metadata_valid: warnings.append("INVALID_PROVIDER_METADATA: inspect rejections; selection is blocked.")
        return DiscoveryResult(query=query,processing_aoi=aoi,products=products,rejected=rejected,
                catalogue_complete=complete,metadata_valid=metadata_valid,query_kind="BURST" if bursts else "SLC",
                warnings=warnings,**selection)
