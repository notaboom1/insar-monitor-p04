"""DEM-resolved radar shadow and local layover, with explicit unknown support.

This is an independent geometric implementation, not ISCE2 ``topo`` mask
equivalence. Layover means local slant-range order reversal on the DEM surface.
Shadow means a back-facing surface or an obstruction found along the straight
ground-to-satellite ray. Features below the supplied DEM resolution cannot be
recovered. Unobserved terrain, unsupported geometry and an exhausted sampling
budget remain unknown; they are never labelled clear.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag
import math
import weakref

import numpy as np

from .errors import ProcessingError
from .geometry import A, E2, ConstantDEM, RegularDEM, ecef_to_llh
from .runtime import check_cancelled


class VisibilityReason(IntFlag):
    INVALID_GEOMETRY = 1
    DEM_MISSING = 2
    GROUND_DEM_MISMATCH = 4
    RAY_OUTSIDE_DEM = 8
    RAY_SAMPLE_LIMIT = 16
    LOCAL_BACKFACE = 32
    TERRAIN_OBSTRUCTION = 64
    LOCAL_LAYOVER = 128


@dataclass(frozen=True)
class VisibilityResult:
    shadow: np.ndarray
    layover: np.ndarray
    unknown: np.ndarray
    local_incidence_angle: np.ndarray
    reason_codes: np.ndarray
    samples_per_ray: np.ndarray
    metadata: dict

    @property
    def usable(self):
        """True only where no exclusion was detected and coverage is complete."""
        return ~(self.shadow | self.layover | self.unknown)


_DEM_SUMMARY = weakref.WeakKeyDictionary()


def _dem_summary(dem, cancelled):
    if isinstance(dem, ConstantDEM):
        return dem.height, True
    if not isinstance(dem, RegularDEM):
        raise ProcessingError('VISIBILITY_DEM', 'Visibility requires a RegularDEM or explicit ConstantDEM')
    cached = _DEM_SUMMARY.get(dem)
    if cached is not None:
        return cached
    maximum, complete = -np.inf, True
    data = dem.heights.reshape(-1)
    for start in range(0, data.size, 1024*1024):
        check_cancelled(cancelled)
        block = data[start:start+1024*1024]
        good = np.isfinite(block)
        complete &= bool(good.all())
        if good.any():
            maximum = max(maximum, float(np.max(block[good])))
    _DEM_SUMMARY[dem] = (maximum, complete)
    return maximum, complete


def _local_frame(lat, lon, height):
    phi, lam = np.deg2rad(lat), np.deg2rad(lon)
    sinlat, coslat = np.sin(phi), np.cos(phi)
    up = np.stack((coslat*np.cos(lam), coslat*np.sin(lam), sinlat), axis=-1)
    north = np.stack((-sinlat*np.cos(lam), -sinlat*np.sin(lam), coslat), axis=-1)
    east = np.stack((-np.sin(lam), np.cos(lam), np.zeros_like(lam)), axis=-1)
    radius = A/np.sqrt(1-E2*sinlat*sinlat)
    meridian = A*(1-E2)/(1-E2*sinlat*sinlat)**1.5
    return up, north, east, (meridian+height)*np.pi/180, (radius+height)*coslat*np.pi/180


def _segment_inside_dem_above_ellipsoid(start, end, dem):
    """Conservative geographic bounds of an exterior ECEF straight segment.

    Longitude is monotone unless a segment crosses the z axis or the longitude
    branch cut. Geocentric latitude has at most one stationary point on a
    straight segment. Geodetic and geocentric latitude outside WGS84 differ by
    at most atan(e2/(2*sqrt(1-e2))). Bounding by that full difference may prevent
    an optimization near the DEM edge, but never relaxes coverage requirements.
    """
    direction = end-start
    x, y, z = start.T
    dx, dy, dz = direction.T
    a, b = x*x+y*y, x*dx+y*dy
    c = dx*dx+dy*dy
    numerator, denominator = dz*a-z*b, dz*b-z*c
    with np.errstate(divide='ignore', invalid='ignore'):
        extremum = np.clip(-numerator/denominator, 0., 1.)
        closest_xy = np.clip(-b/c, 0., 1.)
    extremum = np.where(np.isfinite(extremum), extremum, 0.)
    closest_xy = np.where(np.isfinite(closest_xy), closest_xy, 0.)
    middle = start+extremum[:, None]*direction
    geocentric = np.stack([np.rad2deg(np.arctan2(p[:, 2], np.hypot(p[:, 0], p[:, 1])))
                          for p in (start, middle, end)], axis=1)
    bound = np.rad2deg(np.arctan(E2/(2*np.sqrt(1-E2))))+1e-10
    lon0, lon1 = [np.rad2deg(np.arctan2(p[:, 1], p[:, 0])) for p in (start, end)]
    closest = start+closest_xy[:, None]*direction
    return ((np.min(geocentric, axis=1)-bound >= dem.latitudes[0]) &
            (np.max(geocentric, axis=1)+bound <= dem.latitudes[-1]) &
            (np.minimum(lon0, lon1) >= dem.longitudes[0]) &
            (np.maximum(lon0, lon1) <= dem.longitudes[-1]) &
            (np.abs(lon1-lon0) < 180.) &
            (np.hypot(closest[:, 0], closest[:, 1]) > 1.))


def classify_visibility(orbit, times, xyz, dem, *, terrain_ceiling_m=None,
                        ray_step_m=None, max_samples_per_ray=4096,
                        ground_tolerance_m=1., obstruction_tolerance_m=.05,
                        chunk_size=4096, cancelled=None):
    """Classify a tile using local DEM slopes and sampled ECEF sight lines.

    All masks use exclusion semantics: ``shadow=True`` is detected shadow,
    ``layover=True`` is local range-order reversal, and ``unknown=True`` means
    visibility could not be decided. ``result.usable`` excludes all three.

    ``terrain_ceiling_m`` is an explicitly asserted upper bound for terrain
    anywhere along the sight lines, including outside this DEM. Once a ray
    rises above it, further DEM support is unnecessary. The largest value in a
    finite DEM is NOT silently promoted to a bound on unobserved terrain. A
    ConstantDEM is explicitly global and therefore supplies its own bound.

    ``ray_step_m`` is the maximum ground-projected sampling spacing. For a
    RegularDEM it is capped at half the smaller local DEM cell spacing. The
    test resolves the supplied bilinear surface at that spacing; it does not
    certify sub-grid features or all nonlocal many-to-one radar mappings.
    Near tangencies and obstacles below ``obstruction_tolerance_m`` are limited
    by the numerical/resolution model. ``max_samples_per_ray`` caps work.
    """
    check_cancelled(cancelled)
    if (isinstance(max_samples_per_ray, (bool, np.bool_)) or
            not isinstance(max_samples_per_ray, (int, np.integer)) or
            max_samples_per_ray < 1 or max_samples_per_ray > np.iinfo(np.uint32).max):
        raise ProcessingError('VISIBILITY_BUDGET', 'max_samples_per_ray must be a positive uint32-sized integer')
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, (int, np.integer)) or chunk_size < 1:
        raise ProcessingError('VISIBILITY_CHUNK', 'chunk_size must be a positive integer')
    for name, value, zero in (('ray_step_m', ray_step_m, False),
                               ('ground_tolerance_m', ground_tolerance_m, True),
                               ('obstruction_tolerance_m', obstruction_tolerance_m, True)):
        if value is not None and (not np.isfinite(value) or value < 0 or (value == 0 and not zero)):
            raise ProcessingError('VISIBILITY_TOLERANCE', f'{name} is outside its finite positive range')
    maximum, complete_dem = _dem_summary(dem, cancelled)
    if terrain_ceiling_m is not None:
        terrain_ceiling_m = float(terrain_ceiling_m)
        if not math.isfinite(terrain_ceiling_m) or terrain_ceiling_m < maximum:
            raise ProcessingError('TERRAIN_CEILING', 'The declared global terrain ceiling must be finite and at least the maximum known DEM height')
    elif isinstance(dem, ConstantDEM):
        terrain_ceiling_m = dem.height

    point = np.asarray(xyz, dtype=np.float64)
    if point.ndim < 1 or point.shape[-1] != 3:
        raise ProcessingError('ECEF_SHAPE', 'Visibility coordinates need last dimension 3')
    try:
        shape = np.broadcast_shapes(point.shape[:-1], np.shape(times))
        point = np.broadcast_to(point, shape+(3,)).reshape(-1, 3)
        time = np.broadcast_to(np.asarray(times, dtype=float), shape).reshape(-1)
    except ValueError as exc:
        raise ProcessingError('VISIBILITY_SHAPE', 'Times and ground coordinate shapes are incompatible') from exc
    size = time.size
    shadow = np.zeros(size, dtype=bool)
    layover = np.zeros(size, dtype=bool)
    unknown = np.zeros(size, dtype=bool)
    angle = np.full(size, np.nan, dtype=np.float32)
    reasons = np.zeros(size, dtype=np.uint16)
    samples = np.zeros(size, dtype=np.uint32)
    step_min, step_max, bounded_skips = np.inf, 0., 0
    lo, hi = orbit.time_bounds
    for start in range(0, size, chunk_size):
        check_cancelled(cancelled)
        stop = min(start+chunk_size, size)
        p, t = point[start:stop], time[start:stop]
        bad = ~np.isfinite(p).all(axis=-1) | ~np.isfinite(t) | (t < lo) | (t > hi)
        sat = np.full_like(p, np.nan)
        if (~bad).any():
            sat[~bad] = orbit.interpolate(t[~bad])[0]
        lat, lon, height = ecef_to_llh(p)
        terrain, dlat, dlon = dem.sample_with_gradient(lat, lon)
        up, north, east, metres_lat, metres_lon = _local_frame(lat, lon, height)
        ray = sat-p
        distance = np.linalg.norm(ray, axis=-1)
        with np.errstate(divide='ignore', invalid='ignore'):
            ray /= distance[:, None]
            slope = north*(dlat/metres_lat)[:, None]+east*(dlon/metres_lon)[:, None]
            normal = up-slope
            normal /= np.linalg.norm(normal, axis=-1)[:, None]
        cos_inc = np.sum(ray*up, axis=-1)
        sin_inc = np.sqrt(np.maximum(0., 1-np.clip(cos_inc, -1., 1.)**2))
        bad |= (~np.isfinite(ray).all(axis=-1) | (distance <= 0) |
                ~np.isfinite(lat) | (cos_inc <= 0) | (sin_inc < 1e-7) |
                (np.abs(metres_lon) < 1e-5))
        missing = ~np.isfinite(terrain) | ~np.isfinite(dlat) | ~np.isfinite(dlon)
        mismatch = ~missing & (np.abs(height-terrain) > ground_tolerance_m)
        valid = ~(bad | missing | mismatch)
        unknown[start:stop] = ~valid
        reasons[start:stop][bad] |= int(VisibilityReason.INVALID_GEOMETRY)
        reasons[start:stop][missing] |= int(VisibilityReason.DEM_MISSING)
        reasons[start:stop][mismatch] |= int(VisibilityReason.GROUND_DEM_MISMATCH)
        local_cos = np.sum(ray*normal, axis=-1)
        angle[start:stop][valid] = np.rad2deg(np.arccos(np.clip(local_cos[valid], -1., 1.)))
        backface = valid & (local_cos <= 0.)
        shadow[start:stop][backface] = True
        reasons[start:stop][backface] |= int(VisibilityReason.LOCAL_BACKFACE)
        # h points away from the radar in the ellipsoidal tangent plane. The
        # derivative of slant range along this terrain direction is sin(theta)
        # - cos(theta)*dh/dground. Negative derivative is local layover.
        with np.errstate(divide='ignore', invalid='ignore'):
            away = (cos_inc[:, None]*up-ray)/sin_inc[:, None]
        slope_away = np.sum(slope*away, axis=-1)
        reversed_range = valid & (sin_inc-cos_inc*slope_away <= 0.)
        layover[start:stop][reversed_range] = True
        reasons[start:stop][reversed_range] |= int(VisibilityReason.LOCAL_LAYOVER)

        if isinstance(dem, RegularDEM):
            ground_step = .5*np.minimum(abs(dem.latitudes[1]-dem.latitudes[0])*metres_lat,
                                      abs(dem.longitudes[1]-dem.longitudes[0])*np.abs(metres_lon))
            if ray_step_m is not None:
                ground_step = np.minimum(ground_step, float(ray_step_m))
        else:
            ground_step = np.full(t.size, 100. if ray_step_m is None else float(ray_step_m))
        with np.errstate(divide='ignore', invalid='ignore'):
            slant_step = ground_step/np.maximum(sin_inc, 1e-7)
        active = valid & ~backface
        if terrain_ceiling_m is not None:
            active &= height < terrain_ceiling_m
        if valid.any():
            step_min = min(step_min, float(np.min(ground_step[valid])))
            step_max = max(step_max, float(np.max(ground_step[valid])))
        travelled = np.zeros(t.size, dtype=float)
        for _ in range(max_samples_per_ray):
            if not active.any():
                break
            check_cancelled(cancelled)
            q = np.flatnonzero(active)
            travelled[q] = np.minimum(distance[q], travelled[q]+slant_step[q])
            probe = p[q]+travelled[q, None]*ray[q]
            qlat, qlon, qheight = ecef_to_llh(probe)
            qterrain = dem.sample(qlat, qlon)
            samples[start+q] += 1
            supported = np.isfinite(qterrain) & np.isfinite(qheight)
            unsupported = q[~supported]
            if unsupported.size:
                unknown[start+unsupported] = True
                if isinstance(dem, RegularDEM):
                    outside = ((qlat[~supported] < dem.latitudes[0]) |
                               (qlat[~supported] > dem.latitudes[-1]) |
                               (qlon[~supported] < dem.longitudes[0]) |
                               (qlon[~supported] > dem.longitudes[-1]))
                    reasons[start+unsupported] |= np.where(outside,
                        int(VisibilityReason.RAY_OUTSIDE_DEM), int(VisibilityReason.DEM_MISSING)).astype(np.uint16)
                else:
                    reasons[start+unsupported] |= int(VisibilityReason.DEM_MISSING)
                active[unsupported] = False
            blocked = supported & (qterrain-qheight > obstruction_tolerance_m)
            if blocked.any():
                blocked_q = q[blocked]
                shadow[start+blocked_q] = True
                reasons[start+blocked_q] |= int(VisibilityReason.TERRAIN_OBSTRUCTION)
                active[blocked_q] = False
            reached = travelled[q] >= distance[q]
            if terrain_ceiling_m is not None:
                reached |= qheight >= terrain_ceiling_m
            active[q[supported & reached]] = False
            # Above the complete DEM's maximum, no observed terrain can block
            # an outward ray. Skip its remaining segment only when an analytic
            # geographic bound proves the ENTIRE segment stays inside that DEM.
            # This also handles a wide DEM without an assumed global ceiling.
            if complete_dem and isinstance(dem, RegularDEM):
                candidate = supported & ~blocked & active[q] & (qheight > max(0., maximum)+obstruction_tolerance_m)
                cq = q[candidate]
                if cq.size:
                    end_distance = distance[cq].copy()
                    if terrain_ceiling_m is not None:
                        # Distance from a point exterior to a convex ellipsoid
                        # along an outward straight ray is convex. Initial
                        # normal projection therefore gives an upper bound on
                        # distance needed to attain the chosen ceiling.
                        estimate = (terrain_ceiling_m-height[cq])/cos_inc[cq]+1.
                        end_distance = np.minimum(end_distance, np.maximum(travelled[cq], estimate))
                    end = p[cq]+end_distance[:, None]*ray[cq]
                    end_height = ecef_to_llh(end)[2]
                    high_enough = end_distance >= distance[cq]
                    if terrain_ceiling_m is not None:
                        high_enough |= end_height >= terrain_ceiling_m
                    inside = _segment_inside_dem_above_ellipsoid(probe[candidate], end, dem)
                    clear = high_enough & inside
                    active[cq[clear]] = False
                    bounded_skips += int(clear.sum())
        if active.any():
            q = np.flatnonzero(active)
            unknown[start+q] = True
            reasons[start+q] |= int(VisibilityReason.RAY_SAMPLE_LIMIT)

    metadata = {
        'method': 'DEM local range-order reversal and sampled straight ECEF line of sight',
        'mask_semantics': 'True means excluded; usable = NOT(shadow OR layover OR unknown)',
        'layover_scope': 'local range-order reversal; does not establish absence of every nonlocal many-to-one mapping',
        'terrain_ceiling_m': terrain_ceiling_m,
        'terrain_ceiling_source': ('explicit global ConstantDEM' if isinstance(dem, ConstantDEM)
                                   else 'caller assertion' if terrain_ceiling_m is not None else None),
        'unobserved_terrain': 'unknown unless ray already exceeded explicit global ceiling',
        'known_dem_maximum_m': maximum if np.isfinite(maximum) else None,
        'known_dem_has_no_holes': bool(complete_dem),
        'sampling': 'ground spacing <= half smaller local DEM cell spacing; unresolved sub-grid obstructions remain outside model',
        'ground_step_min_m': float(step_min) if np.isfinite(step_min) else None,
        'ground_step_max_m': float(step_max) if step_max else None,
        'max_samples_per_ray': int(max_samples_per_ray),
        'bounded_clear_segment_skips': bounded_skips,
        'obstruction_tolerance_m': float(obstruction_tolerance_m),
        'reason_codes': {reason.name: int(reason) for reason in VisibilityReason},
        'counts': {'shadow': int(shadow.sum()), 'layover': int(layover.sum()),
                   'unknown': int(unknown.sum()), 'usable': int((~(shadow|layover|unknown)).sum())},
    }
    return VisibilityResult(*(value.reshape(shape) for value in
        (shadow, layover, unknown, angle, reasons, samples)), metadata)
