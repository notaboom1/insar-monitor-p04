"""Small-baseline network planning with explicit measured pair baselines."""
from __future__ import annotations
from datetime import datetime
import math
from typing import Iterable


def plan_sbas_network(dates: list[datetime], pair_baselines_m: Iterable[tuple[int, int, float]], *,
                      max_days: float = 48, max_perpendicular_m: float = 150) -> dict:
    if len(dates) < 3 or any(d.tzinfo is None for d in dates) or any(b <= a for a, b in zip(dates, dates[1:])):
        raise ValueError("Need >=3 strictly increasing timezone-aware acquisition epochs")
    if not all(math.isfinite(x) and x > 0 for x in (max_days, max_perpendicular_m)):
        raise ValueError("Baseline thresholds must be finite and positive")
    parent = list(range(len(dates)))
    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    edges = []
    seen = set()
    degree = [0]*len(dates)
    for i, j, perpendicular in pair_baselines_m:
        if not (0 <= i < j < len(dates)) or not math.isfinite(perpendicular):
            raise ValueError("Invalid pair indices or unavailable/non-finite baseline")
        if (i, j) in seen:
            raise ValueError("Duplicate interferometric pair")
        seen.add((i, j))
        dt = (dates[j]-dates[i]).total_seconds()/86400
        if dt <= max_days and abs(perpendicular) <= max_perpendicular_m:
            edges.append({"i": i, "j": j, "temporal_days": dt, "perpendicular_m": perpendicular})
            parent[root(i)] = root(j)
            degree[i] += 1; degree[j] += 1
    components: dict[int, list[int]] = {}
    for i in range(len(dates)):
        components.setdefault(root(i), []).append(i)
    connected = len(components) == 1
    cycle_count = len(edges)-len(dates)+len(components)
    return {"edges": edges, "components": list(components.values()), "connected": connected,
            "cycle_count": cycle_count, "degree": degree,
            "status": "NETWORK_CANDIDATE" if connected and cycle_count > 0 else "NETWORK_NOT_ACCEPTED",
            "warnings": ["Post-unwrapping coherence/masks can disconnect individual pixels even when this graph is connected.",
                         "Thresholds are configurable pilot values, not guaranteed suitability criteria."]}
