"""Bounded amplitude-window correspondence diagnostic, not a SAR processor."""
from __future__ import annotations

import numpy as np
import time
import os


def _current_rss_bytes():
    """Best-effort current resident set size for bounded diagnostic telemetry."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            process = kernel32.GetCurrentProcess()
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            ok = psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
            return int(counters.WorkingSetSize) if ok else None
        with open("/proc/self/statm", encoding="ascii") as stream:
            resident_pages = int(stream.read().split()[1])
        return resident_pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def normalized_window_search(template, search, template_valid, search_valid, *, max_element_visits=50_000_000, deadline=None) -> dict:
    """Search full valid windows with mean-removed normalized correlation.

    The search centre is the caller's predicted secondary centre. Positive
    offsets move that centre toward increasing secondary row/column indices.
    No acceptance threshold, complex interpolation or phase inference is used.
    """
    started = time.monotonic()
    peak_rss = _current_rss_bytes()
    visited = 0

    def finish(result):
        result["elapsed_seconds"] = time.monotonic() - started
        result["candidate_windows_evaluated"] = visited
        result["sampled_peak_rss_bytes"] = peak_rss
        result["rss_sample_interval_candidates"] = 32
        return result

    if np.iscomplexobj(template) or np.iscomplexobj(search):
        raise ValueError("Expected real amplitudes, not complex signal")
    a, b = np.asarray(template, dtype=float), np.asarray(search, dtype=float)
    am, bm = np.asarray(template_valid), np.asarray(search_valid)
    if (a.ndim != 2 or b.ndim != 2 or am.shape != a.shape or bm.shape != b.shape
            or am.dtype != bool or bm.dtype != bool or a.size == 0
            or a.size > 65536 or b.size > 262144
            or any(n % 2 != 1 for n in (*a.shape, *b.shape))
            or any(x > y for x, y in zip(a.shape, b.shape))):
        raise ValueError("Expected bounded odd 2D windows and explicit boolean support")
    if not am.all() or not np.isfinite(a).all():
        return finish({"status": "INVALID_REFERENCE_SUPPORT", "eligible_candidates": 0})
    amplitude_scale = float(np.max(np.abs(a)))
    scaled = a / amplitude_scale if amplitude_scale else a
    centred = scaled - scaled.mean()
    norm = float(np.linalg.norm(centred))
    if norm == 0:
        return finish({"status": "FLAT_REFERENCE", "eligible_candidates": 0})
    margins = [(y - x) // 2 for x, y in zip(a.shape, b.shape)]
    work = (2*margins[0] + 1) * (2*margins[1] + 1) * a.size
    if not isinstance(max_element_visits, int) or max_element_visits < 1 or work > max_element_visits:
        return finish({"status": "WORK_BUDGET_EXCEEDED", "eligible_candidates": 0,
                "estimated_element_visits": work, "max_element_visits": max_element_visits}
        )
    candidates = []
    predicted = None
    for r in range(2*margins[0] + 1):
        for c in range(2*margins[1] + 1):
            visited += 1
            if visited % 32 == 1:
                current_rss = _current_rss_bytes()
                if current_rss is not None:
                    peak_rss = max(peak_rss or 0, current_rss)
            if deadline is not None and time.monotonic() >= deadline:
                return finish({"status": "DEADLINE_EXCEEDED", "eligible_candidates": 0,
                               "estimated_element_visits": work})
            window = b[r:r+a.shape[0], c:c+a.shape[1]]
            valid = bm[r:r+a.shape[0], c:c+a.shape[1]]
            if not valid.all() or not np.isfinite(window).all():
                continue
            amplitude_scale = float(np.max(np.abs(window)))
            scaled = window / amplitude_scale if amplitude_scale else window
            removed = scaled - scaled.mean()
            scale = float(np.linalg.norm(removed))
            if scale == 0:
                continue
            score = float(np.clip(np.sum(centred * removed) / (norm * scale), -1, 1))
            dr, dc = r - margins[0], c - margins[1]
            candidates.append((score, dr, dc))
            if (dr, dc) == (0, 0):
                predicted = score
    if not candidates:
        return finish({"status": "NO_VALID_SECONDARY_WINDOW", "eligible_candidates": 0})
    candidates.sort(reverse=True)
    best, dr, dc = candidates[0]
    separated = [score for score, r, c in candidates if max(abs(r-dr), abs(c-dc)) > 1]
    second = max(separated) if separated else None
    return finish({"status": "AMPLITUDE_SEARCH_DIAGNOSTIC_NOT_ACCEPTED_REGISTRATION",
            "eligible_candidates": len(candidates), "predicted_centre_ncc": predicted,
            "best_ncc": best, "best_residual_rows": dr, "best_residual_columns": dc,
            "best_at_search_boundary": abs(dr) == margins[0] or abs(dc) == margins[1],
            "second_separated_peak_ncc": second,
            "peak_gap": best-second if second is not None else None,
            "search_radius_rows_columns": margins})
