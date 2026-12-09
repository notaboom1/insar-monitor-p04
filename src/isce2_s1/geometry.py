"""Vectorized WGS84 zero-Doppler geometry with DEM and convergence masks.

The range-Doppler solvers are new implementations, not a claim of bitwise
equivalence to ISCE2 topo/geo2rdr. Times are UTC POSIX seconds; coordinates and
DEM heights are ellipsoidal metres. No geoid conversion is guessed.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .errors import ProcessingError
from .runtime import check_cancelled

A = 6378137.0
F = 1.0/298.257223563
E2 = F*(2-F)
B = A*(1-F)


def llh_to_ecef(lat_deg, lon_deg, height_m):
    lat, lon, height = np.broadcast_arrays(np.deg2rad(np.asarray(lat_deg, dtype=float)),
        np.deg2rad(np.asarray(lon_deg, dtype=float)), np.asarray(height_m, dtype=float))
    n = A/np.sqrt(1-E2*np.sin(lat)**2)
    return np.stack(((n+height)*np.cos(lat)*np.cos(lon),
                     (n+height)*np.cos(lat)*np.sin(lon),
                     (n*(1-E2)+height)*np.sin(lat)), axis=-1)


def ecef_to_llh(xyz):
    point = np.asarray(xyz, dtype=float)
    if point.ndim < 1 or point.shape[-1] != 3:
        raise ProcessingError('ECEF_SHAPE', 'ECEF coordinates need last dimension 3')
    x, y, z = np.moveaxis(point, -1, 0)
    p = np.hypot(x, y)
    lon = np.arctan2(y, x)
    lat = np.arctan2(z, p*(1-E2))
    for _ in range(12):
        n = A/np.sqrt(1-E2*np.sin(lat)**2)
        lat = np.arctan2(z+E2*n*np.sin(lat), p)
    # Projection onto the local normal is stable at the poles, unlike p/cos(lat).
    height = p*np.cos(lat)+z*np.sin(lat)-A*np.sqrt(1-E2*np.sin(lat)**2)
    invalid = ~np.isfinite(point).all(axis=-1) | (np.linalg.norm(point, axis=-1) < 1)
    return (np.where(invalid, np.nan, np.rad2deg(lat)),
            np.where(invalid, np.nan, np.rad2deg(lon)),
            np.where(invalid, np.nan, height))


def surface_normal(xyz):
    lat, lon, _ = ecef_to_llh(xyz)
    phi, lam = np.deg2rad(lat), np.deg2rad(lon)
    return np.stack((np.cos(phi)*np.cos(lam), np.cos(phi)*np.sin(lam), np.sin(phi)), axis=-1)


class RegularDEM:
    """Regular latitude/longitude grid, centre coordinates, ellipsoidal heights.

    Bilinear interpolation requires four finite supporting cells. Out-of-grid
    queries are NaN. Descending coordinates are normalized without changing
    their geography; antimeridian-spanning grids must be split by the host.
    """
    def __init__(self, latitudes, longitudes, heights, *, height_reference='ELLIPSOIDAL_H'):
        if height_reference != 'ELLIPSOIDAL_H':
            raise ProcessingError('DEM_VERTICAL_DATUM', 'DEM must explicitly use WGS84 ellipsoidal height')
        if any(np.iscomplexobj(value) for value in (latitudes, longitudes, heights)):
            raise ProcessingError('DEM_FORMAT', 'DEM coordinates and heights must be real-valued')
        lat = np.asarray(latitudes, dtype=np.float64)
        lon = np.asarray(longitudes, dtype=np.float64)
        h = np.asarray(heights, dtype=np.float64)
        if lat.ndim != 1 or lon.ndim != 1 or min(lat.size, lon.size) < 2 or h.shape != (lat.size, lon.size):
            raise ProcessingError('DEM_SHAPE', 'DEM needs two coordinate vectors and a matching height raster')
        if not np.isfinite(lat).all() or not np.isfinite(lon).all():
            raise ProcessingError('DEM_COORDINATES', 'DEM coordinates must be finite')
        if np.any(np.abs(lat) > 90) or np.any(np.abs(lon) > 180):
            raise ProcessingError('DEM_COORDINATES', 'DEM coordinates must be WGS84 geographic degrees')
        if lat[1] < lat[0]:
            lat, h = lat[::-1], h[::-1]
        if lon[1] < lon[0]:
            lon, h = lon[::-1], h[:, ::-1]
        for coordinate in (lat, lon):
            steps = np.diff(coordinate)
            if not np.all(steps > 0) or not np.allclose(steps, steps[0], rtol=1e-7, atol=1e-12):
                raise ProcessingError('DEM_GRID', 'DEM coordinates must form a regular increasing grid')
        self.latitudes = np.array(lat, copy=True)
        self.longitudes = np.array(lon, copy=True)
        self.heights = np.array(h, copy=True)
        self.height_reference = height_reference
        for array in (self.latitudes, self.longitudes, self.heights):
            array.setflags(write=False)

    def sample_with_gradient(self, lat, lon):
        lat, lon = np.broadcast_arrays(np.asarray(lat, dtype=float), np.asarray(lon, dtype=float))
        dy = self.latitudes[1]-self.latitudes[0]
        dx = self.longitudes[1]-self.longitudes[0]
        y = (lat-self.latitudes[0])/dy
        x = (lon-self.longitudes[0])/dx
        eps = 1e-9
        valid = (np.isfinite(y) & np.isfinite(x) & (y >= -eps) & (x >= -eps) &
                 (y <= len(self.latitudes)-1+eps) & (x <= len(self.longitudes)-1+eps))
        y = np.clip(np.where(valid, y, 0), 0, len(self.latitudes)-1)
        x = np.clip(np.where(valid, x, 0), 0, len(self.longitudes)-1)
        i = np.clip(np.floor(y).astype(np.int64), 0, len(self.latitudes)-2)
        j = np.clip(np.floor(x).astype(np.int64), 0, len(self.longitudes)-2)
        fy, fx = y-i, x-j
        z00, z01 = self.heights[i, j], self.heights[i, j+1]
        z10, z11 = self.heights[i+1, j], self.heights[i+1, j+1]
        valid &= np.isfinite(z00) & np.isfinite(z01) & np.isfinite(z10) & np.isfinite(z11)
        height = (1-fy)*((1-fx)*z00+fx*z01)+fy*((1-fx)*z10+fx*z11)
        dlat = ((1-fx)*(z10-z00)+fx*(z11-z01))/dy
        dlon = ((1-fy)*(z01-z00)+fy*(z11-z10))/dx
        return tuple(np.where(valid, item, np.nan) for item in (height, dlat, dlon))

    def sample(self, lat, lon):
        return self.sample_with_gradient(lat, lon)[0]

    @classmethod
    def load(cls, path, *, height_reference=None):
        """Read NPZ or a north-up geographic GeoTIFF with explicit height datum.

        NPZ keys: latitudes, longitudes, heights, height_reference. GeoTIFF must
        declare EPSG:4326 and PixelIsArea/PixelIsPoint; pass the vertical datum
        explicitly or put {"height_reference":"ELLIPSOIDAL_H"} in <file>.json.
        Projected, rotated, geocentric and ambiguous DEMs are rejected.
        """
        path = Path(path)
        if path.suffix.lower() == '.npz':
            with np.load(path, allow_pickle=False) as data:
                required = {'latitudes', 'longitudes', 'heights', 'height_reference'}
                if not required.issubset(data.files):
                    raise ProcessingError('DEM_METADATA', 'DEM NPZ is missing coordinate or datum fields')
                datum = str(data['height_reference'].item())
                if height_reference is not None and height_reference != datum:
                    raise ProcessingError('DEM_VERTICAL_DATUM', 'DEM datum declarations disagree')
                return cls(data['latitudes'], data['longitudes'], data['heights'], height_reference=datum)
        if path.suffix.lower() not in {'.tif', '.tiff'}:
            raise ProcessingError('DEM_FORMAT', 'Supported DEM formats are NPZ and geographic GeoTIFF')
        if height_reference is None:
            metadata = Path(str(path)+'.json')
            if metadata.is_file():
                height_reference = json.loads(metadata.read_text(encoding='utf-8')).get('height_reference')
        if height_reference != 'ELLIPSOIDAL_H':
            raise ProcessingError('DEM_VERTICAL_DATUM', 'GeoTIFF needs an explicit ELLIPSOIDAL_H declaration')
        try:
            import tifffile
        except ImportError as exc:
            raise ProcessingError('DEM_READER_MISSING', 'Bundle tifffile to read GeoTIFF') from exc
        with tifffile.TiffFile(path) as tiff:
            if len(tiff.pages) != 1:
                raise ProcessingError('DEM_FORMAT', 'Expected a single-page DEM')
            page = tiff.pages[0]
            tags = page.tags
            if 34264 in tags or any(key not in tags for key in (33550, 33922, 34735)):
                raise ProcessingError('DEM_GEOREFERENCE', 'Only axis-aligned geographic GeoTIFF is supported')
            raw = tuple(tags[34735].value)
            keys = {}
            for k in range(int(raw[3])):
                key, location, count, value = raw[4+4*k:8+4*k]
                if location == 0 and count == 1:
                    keys[key] = value
            if keys.get(1024) != 2 or keys.get(2048) != 4326:
                raise ProcessingError('DEM_CRS', 'DEM must declare geographic EPSG:4326')
            pixel_type = keys.get(1025)
            if pixel_type not in (1, 2):
                raise ProcessingError('DEM_GEOREFERENCE', 'DEM must declare PixelIsArea or PixelIsPoint')
            scale = tags[33550].value
            tie = tags[33922].value
            if len(scale) < 2 or len(tie) != 6 or scale[0] <= 0 or scale[1] <= 0:
                raise ProcessingError('DEM_GEOREFERENCE', 'Invalid GeoTIFF scale or tiepoint')
            try:
                heights = page.asarray()
            except (ValueError, KeyError, NotImplementedError, ImportError) as exc:
                unavailable = 'imagecodecs' in str(exc).lower() or isinstance(exc,(ImportError,NotImplementedError))
                code = 'DEM_CODEC_UNAVAILABLE' if unavailable else 'DEM_TIFF_DECODE'
                compression = getattr(page.compression,'name',str(page.compression))
                raise ProcessingError(code,
                    f'Cannot decode DEM GeoTIFF compression {compression} with bundled TIFF support; '
                    'provide an uncompressed GeoTIFF or NPZ DEM') from exc
            if np.iscomplexobj(heights):
                raise ProcessingError('DEM_FORMAT', 'DEM height samples must be real-valued')
            heights = heights.astype(np.float64)
            if heights.ndim != 2:
                raise ProcessingError('DEM_SHAPE', 'DEM must have a single height band')
            if 42113 in tags:
                text = str(tags[42113].value).rstrip('\x00')
                try:
                    nodata = float(text)
                except ValueError as exc:
                    raise ProcessingError('DEM_NODATA', 'Invalid DEM NoData metadata') from exc
                heights[heights == nodata] = np.nan
            offset = 0.5 if pixel_type == 1 else 0.0
            lon = tie[3]+(np.arange(heights.shape[1])+offset-tie[0])*scale[0]
            lat = tie[4]-(np.arange(heights.shape[0])+offset-tie[1])*scale[1]
        return cls(lat, lon, heights, height_reference=height_reference)


class ConstantDEM:
    """Explicit constant ellipsoidal height for analytic tests or a stated datum."""
    height_reference = 'ELLIPSOIDAL_H'

    def __init__(self, height):
        self.height = float(height)
        if not np.isfinite(self.height):
            raise ProcessingError('DEM_NONFINITE', 'Constant height must be finite')

    def sample_with_gradient(self, lat, lon):
        lat, lon = np.broadcast_arrays(np.asarray(lat, dtype=float), np.asarray(lon, dtype=float))
        good = np.isfinite(lat) & np.isfinite(lon)
        return np.where(good, self.height, np.nan), np.where(good, 0., np.nan), np.where(good, 0., np.nan)

    def sample(self, lat, lon):
        return self.sample_with_gradient(lat, lon)[0]


def _surface(dem, xyz, *, seed_outside=False):
    lat, lon, height = ecef_to_llh(xyz)
    if seed_outside and isinstance(dem, RegularDEM):
        # The spherical seed may sit just outside an otherwise sufficient DEM.
        # Extend only its edge height during iteration, never a hole. Final
        # acceptance below always samples the strict, unextended DEM again.
        sample_lat = np.clip(lat, dem.latitudes[0], dem.latitudes[-1])
        sample_lon = np.clip(lon, dem.longitudes[0], dem.longitudes[-1])
        terrain, dlat, dlon = dem.sample_with_gradient(sample_lat, sample_lon)
        dlat = np.where(lat == sample_lat, dlat, 0.)
        dlon = np.where(lon == sample_lon, dlon, 0.)
    else:
        terrain, dlat, dlon = dem.sample_with_gradient(lat, lon)
    phi, lam = np.deg2rad(lat), np.deg2rad(lon)
    sinlat, coslat = np.sin(phi), np.cos(phi)
    up = np.stack((coslat*np.cos(lam), coslat*np.sin(lam), sinlat), axis=-1)
    north = np.stack((-sinlat*np.cos(lam), -sinlat*np.sin(lam), coslat), axis=-1)
    east = np.stack((-np.sin(lam), np.cos(lam), np.zeros_like(lam)), axis=-1)
    meridian = A*(1-E2)/(1-E2*sinlat*sinlat)**1.5
    normal = A/np.sqrt(1-E2*sinlat*sinlat)
    metres_lat = (meridian+height)*np.pi/180
    metres_lon = (normal+height)*coslat*np.pi/180
    with np.errstate(divide='ignore', invalid='ignore'):
        slope = north*(dlat/metres_lat)[..., None] + east*(dlon/metres_lon)[..., None]
    return height-terrain, up-slope


def geo2rdr(orbit, xyz, *, initial_time=None, time_bounds=None,
            max_iterations=40, tolerance_m=0.002, cancelled=None):
    """Find zero-Doppler time and slant range; unbracketed roots are invalid.

    A safeguarded Newton iteration keeps the root within orbit/time coverage.
    Returns (UTC_seconds, slant_range_metres, valid_mask), with NaN for failures.
    ``time_bounds`` may be narrowed to an acquisition/burst's time coverage.
    ``cancelled`` is checked before and between vectorized solver iterations.
    """
    check_cancelled(cancelled)
    points = np.asarray(xyz, dtype=np.float64)
    if points.ndim < 1 or points.shape[-1] != 3:
        raise ProcessingError('ECEF_SHAPE', 'ECEF coordinates need last dimension 3')
    if max_iterations < 1 or not np.isfinite(tolerance_m) or tolerance_m <= 0:
        raise ProcessingError('GEOMETRY_OPTIONS', 'Positive iteration count and tolerance required')
    shape = points.shape[:-1]
    points = points.reshape(-1, 3)
    lo, hi = orbit.time_bounds
    if time_bounds is not None:
        low, high = map(float, time_bounds)
        lo, hi = max(lo, low), min(hi, high)
    if not np.isfinite(lo+hi) or hi <= lo:
        raise ProcessingError('ORBIT_COVERAGE', 'No usable orbit/time-bound intersection')
    lower = np.full(points.shape[0], lo)
    upper = np.full(points.shape[0], hi)
    if initial_time is None:
        times = np.full(points.shape[0], 0.5*(lo+hi))
    else:
        times = np.broadcast_to(np.asarray(initial_time, dtype=float), shape).copy().reshape(-1)
        times = np.clip(np.where(np.isfinite(times), times, 0.5*(lo+hi)), lo, hi)
    def residual(query, position):
        sat, vel = orbit.interpolate(query)
        return np.sum((position-sat)*vel, axis=-1), sat, vel
    flo, _, _ = residual(lower, points)
    fhi, _, _ = residual(upper, points)
    valid = np.isfinite(points).all(axis=-1) & (flo*fhi <= 0)
    done = np.zeros_like(valid)
    for _ in range(max_iterations):
        check_cancelled(cancelled)
        active = valid & ~done
        if not np.any(active):
            break
        index = np.flatnonzero(active)
        t = times[index]
        point = points[index]
        value, sat, vel = residual(t, point)
        speed = np.linalg.norm(vel, axis=-1)
        ok = np.isfinite(value) & (speed > 0)
        converged = ok & (np.abs(value) <= tolerance_m*speed)
        done[index[converged]] = True
        valid[index[~ok]] = False
        moving = ok & ~converged
        if not np.any(moving):
            continue
        index = index[moving]
        t, value, sat, vel, point = t[moving], value[moving], sat[moving], vel[moving], point[moving]
        # ECEF acceleration from derivative velocities. Clip, do not extrapolate.
        t0, t1 = np.maximum(t-0.05, lo), np.minimum(t+0.05, hi)
        _, v0 = orbit.interpolate(t0)
        _, v1 = orbit.interpolate(t1)
        acceleration = (v1-v0)/(t1-t0)[:, None]
        derivative = np.sum((point-sat)*acceleration-vel*vel, axis=-1)
        left = flo[index]*value > 0
        lower[index[left]], flo[index[left]] = t[left], value[left]
        upper[index[~left]] = t[~left]
        with np.errstate(divide='ignore', invalid='ignore'):
            candidate = t-value/derivative
        in_bracket = np.isfinite(candidate) & (candidate > lower[index]) & (candidate < upper[index])
        times[index] = np.where(in_bracket, candidate, lower[index]+0.5*(upper[index]-lower[index]))
    check_cancelled(cancelled)
    value, sat, vel = residual(times, points)
    speed = np.linalg.norm(vel, axis=-1)
    ranges = np.linalg.norm(points-sat, axis=-1)
    valid &= np.isfinite(value) & np.isfinite(ranges) & (ranges > 0) & (speed > 0)
    valid &= np.abs(value) <= tolerance_m*speed
    return (np.where(valid, times, np.nan).reshape(shape),
            np.where(valid, ranges, np.nan).reshape(shape), valid.reshape(shape))


def rdr2geo(orbit, times, ranges, dem, *, look_side='right',
            max_iterations=30, tolerance_m=0.002, cancelled=None):
    """Solve range, zero Doppler and DEM-height constraints on WGS84.

    Returns ECEF positions and validity. Terrain slopes enter the Newton
    Jacobian. DEM edge heights may initialize an out-of-grid spherical seed,
    but only strict in-grid DEM samples can pass final acceptance. Nonconvergence,
    wrong-looking geometry, missing DEM and impossible ranges are invalid.
    ``cancelled`` is checked before and between vectorized solver iterations.
    """
    check_cancelled(cancelled)
    if look_side not in {'right', 'left'}:
        raise ProcessingError('LOOK_SIDE', 'look_side must be right or left')
    if getattr(dem, 'height_reference', None) != 'ELLIPSOIDAL_H':
        raise ProcessingError('DEM_VERTICAL_DATUM', 'Radar geometry requires ellipsoidal heights')
    if max_iterations < 1 or not np.isfinite(tolerance_m) or tolerance_m <= 0:
        raise ProcessingError('GEOMETRY_OPTIONS', 'Positive iteration count and tolerance required')
    t, rho = np.broadcast_arrays(np.asarray(times, dtype=float), np.asarray(ranges, dtype=float))
    shape = t.shape
    t, rho = t.reshape(-1), rho.reshape(-1)
    valid = (np.isfinite(t) & np.isfinite(rho) & (rho > 0) &
             (t >= orbit.times[0]) & (t <= orbit.times[-1]))
    sat = np.full((t.size, 3), np.nan)
    vel = np.full_like(sat, np.nan)
    sat[valid], vel[valid] = orbit.interpolate(t[valid])
    radius = np.linalg.norm(sat, axis=-1)
    speed = np.linalg.norm(vel, axis=-1)
    with np.errstate(divide='ignore', invalid='ignore'):
        up = sat/radius[:, None]
        along = vel-np.sum(vel*up, axis=-1)[:, None]*up
        along /= np.linalg.norm(along, axis=-1)[:, None]
        right = np.cross(along, up)
        vhat = vel/speed[:, None]
    lat, lon, _ = ecef_to_llh(sat)
    surface_radius = np.linalg.norm(llh_to_ecef(lat, lon, 0), axis=-1)
    with np.errstate(divide='ignore', invalid='ignore'):
        cosine = (radius*radius+surface_radius*surface_radius-rho*rho)/(2*radius*surface_radius)
    valid &= np.isfinite(cosine) & (np.abs(cosine) < 1) & (speed > 0)
    side = 1 if look_side == 'right' else -1
    sine = np.sqrt(np.maximum(0, 1-np.clip(cosine, -1, 1)**2))
    xyz = surface_radius[:, None]*(cosine[:, None]*up+side*sine[:, None]*right)
    done = np.zeros_like(valid)
    for _ in range(max_iterations):
        check_cancelled(cancelled)
        active = valid & ~done
        if not np.any(active):
            break
        index = np.flatnonzero(active)
        point = xyz[index]
        delta = point-sat[index]
        dist = np.linalg.norm(delta, axis=-1)
        herror, hgradient = _surface(dem, point, seed_outside=True)
        doppler = np.sum(delta*vhat[index], axis=-1)
        values = np.stack((dist-rho[index], doppler, herror), axis=-1)
        jacobian = np.stack((delta/dist[:, None], vhat[index], hgradient), axis=1)
        good = (np.isfinite(values).all(axis=-1) & np.isfinite(jacobian).all(axis=(1, 2)))
        determinant = np.zeros(index.size)
        determinant[good] = np.linalg.det(jacobian[good])
        good &= np.abs(determinant) > 1e-10
        valid[index[~good]] = False
        converged = good & np.all(np.abs(values) <= tolerance_m, axis=-1)
        done[index[converged]] = True
        moving = good & ~converged
        if not np.any(moving):
            continue
        step = np.linalg.solve(jacobian[moving], values[moving, :, None])[..., 0]
        length = np.linalg.norm(step, axis=-1)
        step *= np.minimum(1, 100000/np.maximum(length, 1e-30))[:, None]
        xyz[index[moving]] -= step
    # Acceptance depends on final physical residuals, never iteration count alone.
    check_cancelled(cancelled)
    delta = xyz-sat
    dist = np.linalg.norm(delta, axis=-1)
    herror, _ = _surface(dem, xyz)
    doppler = np.sum(delta*vhat, axis=-1)
    valid &= (np.isfinite(xyz).all(axis=-1) & np.isfinite(herror) &
              (np.abs(dist-rho) <= tolerance_m) & (np.abs(doppler) <= tolerance_m) &
              (np.abs(herror) <= tolerance_m) & (side*np.sum(delta*right, axis=-1) > 0))
    return np.where(valid[:, None], xyz, np.nan).reshape(shape+(3,)), valid.reshape(shape)


def incidence_angle(orbit, times, xyz, *, cancelled=None):
    """Geodetic ellipsoid-normal incidence in degrees, not terrain-local incidence."""
    check_cancelled(cancelled)
    point = np.asarray(xyz, dtype=float)
    times = np.broadcast_to(np.asarray(times, dtype=float), point.shape[:-1])
    finite = np.isfinite(point).all(axis=-1) & np.isfinite(times)
    finite &= (times >= orbit.times[0]) & (times <= orbit.times[-1])
    sat = np.full(point.shape, np.nan)
    sat[finite], _ = orbit.interpolate(times[finite])
    delta = sat-point
    with np.errstate(divide='ignore', invalid='ignore'):
        direction = delta/np.linalg.norm(delta, axis=-1)[..., None]
    cosine = np.sum(direction*surface_normal(point), axis=-1)
    return np.rad2deg(np.arccos(np.clip(cosine, -1, 1)))
