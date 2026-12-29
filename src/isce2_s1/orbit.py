"""ISCE2 four-vector Hermite orbit interpolation with explicit coverage.

Unlike historical ISCE2 wrappers, out-of-coverage requests are rejected rather
than returned as extrapolated coordinates accompanied by an ignored status.
"""
from __future__ import annotations

import numpy as np

from . import _native
from .errors import ProcessingError


class Orbit:
    def __init__(self, times, positions, velocities, *, backend='auto'):
        t = np.array(times, dtype=np.float64, order='C', copy=True)
        p = np.array(positions, dtype=np.float64, order='C', copy=True)
        v = np.array(velocities, dtype=np.float64, order='C', copy=True)
        if t.ndim != 1 or t.size < 4 or p.shape != (t.size, 3) or v.shape != p.shape:
            raise ProcessingError('ORBIT_SHAPE', 'At least four times and matching (N,3) positions/velocities are required')
        if not (np.isfinite(t).all() and np.isfinite(p).all() and np.isfinite(v).all()):
            raise ProcessingError('ORBIT_NONFINITE', 'Orbit vectors must be finite')
        if not np.all(np.diff(t) > 0):
            raise ProcessingError('ORBIT_TIME_ORDER', 'Orbit UTC times must be strictly increasing')
        _native.select_backend(backend)
        for array in (t, p, v):
            array.setflags(write=False)
        self.times, self.positions, self.velocities = t, p, v
        self.backend = backend

    @property
    def time_bounds(self):
        return float(self.times[0]), float(self.times[-1])

    def interpolate(self, times):
        q = np.asarray(times, dtype=np.float64)
        if not np.isfinite(q).all() or np.any(q < self.times[0]) or np.any(q > self.times[-1]):
            raise ProcessingError('ORBIT_COVERAGE', 'Orbit interpolation cannot extrapolate beyond its state vectors')
        flat = q.reshape(-1)
        native = _native.interpolate_orbit(self.times, self.positions, self.velocities,
                                           flat, backend=self.backend)
        if native is None:
            p, v = self._reference(flat)
        else:
            p, v = native
        return p.reshape(q.shape+(3,)), v.reshape(q.shape+(3,))

    def _reference(self, q):
        # Algebraic translation of upstream orbitHermite.c; n=4, all query
        # pixels are vectorized. Use local time origin before differences.
        start = np.clip(np.searchsorted(self.times, q, side='left')-2, 0, len(self.times)-4)
        indices = start[:, None] + np.arange(4)[None, :]
        origin = self.times[start]
        t = self.times[indices]-origin[:, None]
        tau = q-origin
        p, v = self.positions[indices], self.velocities[indices]
        h = np.ones((q.size, 4))
        hd = np.zeros_like(h)
        f0, f1, sums = np.empty_like(h), np.empty_like(h), np.zeros_like(h)
        for i in range(4):
            f1[:, i] = tau-t[:, i]
            for j in range(4):
                if j != i:
                    sums[:, i] += 1.0/(t[:, i]-t[:, j])
                    h[:, i] *= (tau-t[:, j])/(t[:, i]-t[:, j])
            f0[:, i] = 1-2*f1[:, i]*sums[:, i]
            for j in range(4):
                if j == i:
                    continue
                product = np.ones(q.size)
                for k in range(4):
                    if k != i and k != j:
                        product *= (tau-t[:, k])/(t[:, i]-t[:, k])
                # Preserve orbitHermite.c operation order. Even one ulp can
                # change validity at a burst's inclusive first/last time.
                hd[:, i] += (1.0/(t[:, i]-t[:, j]))*product
        g1 = h+2*f1*hd
        g0 = 2*(f0*hd-h*sums)
        pos = np.sum((p*f0[..., None]+v*f1[..., None])*h[..., None]*h[..., None], axis=1)
        vel = np.sum((p*g0[..., None]+v*g1[..., None])*h[..., None], axis=1)
        return pos, vel
