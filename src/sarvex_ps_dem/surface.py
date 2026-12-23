"""Surface estimators for metric cell centres with a common spatial support test."""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import Delaunay, QhullError, cKDTree

from .models import DemConfig, InsufficientSupportError, ResourceLimitError

Array = NDArray[np.float64]
_BARY_TOL = 1e-12
_BYTES_PER_SAMPLE = 1280  # Includes working space for 2-D Qhull, tree, and fit.


def _design(xy: Array, quadratic: bool) -> Array:
    x, y = xy.T
    columns = [np.ones(len(x)), x, y]
    if quadratic:
        columns.extend((x * x, x * y, y * y))
    return np.column_stack(columns)


def _weights(tri: Delaunay, simplex: NDArray[np.intp], query: Array) -> Array:
    transform = tri.transform[simplex]
    first = np.einsum("ijk,ik->ij", transform[:, :2], query - transform[:, 2])
    return np.column_stack((first, 1.0 - first.sum(axis=1)))


class Surface:
    """Fit one representative per occupied cell and evaluate in bounded blocks.

    The caller supplies distinct XY coordinates in metres. All methods mask
    unsupported pixels, even if their mathematical formula allows extrapolation.
    """

    def __init__(self, xy: Array, z: Array, config: DemConfig):
        self.config = config
        self._budget = config.memory_limit_mb * 1024**2
        n = len(xy)
        if n == 0 or n < config.min_neighbors:
            raise InsufficientSupportError("Fewer cell samples than required neighbours")
        if n * _BYTES_PER_SAMPLE > self._budget:
            raise ResourceLimitError("Surface fit exceeds memory estimate. Use coarser cells.")
        xy = np.asarray(xy, dtype=np.float64)
        self._z = np.asarray(z, dtype=np.float64)
        if xy.shape != (n, 2) or self._z.shape != (n,):
            raise ValueError("Expected coordinates (N, 2) and elevations (N,)")
        if not (np.isfinite(xy).all() and np.isfinite(self._z).all()):
            raise ValueError("Cell samples must be finite")

        # Local coordinates reduce loss of precision at large projected offsets.
        self._origin = xy.mean(axis=0)
        self._xy = xy - self._origin
        self._tol = min(
            1e-5 * config.cell_size_m,
            16 * np.spacing(max(float(np.max(np.abs(xy))), config.cell_size_m)),
        )
        self._tree = cKDTree(self._xy)
        self._tri: Delaunay | None = None
        self._good = np.empty(0, dtype=bool)
        if n >= 3:
            try:
                self._tri = Delaunay(self._xy)
            except QhullError as exc:
                if config.interpolation not in ("nearest", "idw"):
                    raise InsufficientSupportError(
                        "Cannot triangulate the cell centres. Check for collinear samples."
                    ) from exc
        elif config.interpolation not in ("nearest", "idw"):
            raise InsufficientSupportError("At least three non-collinear cells are required")

        if self._tri is not None:
            vertices = self._xy[self._tri.simplices]
            self._good = np.ones(len(vertices), dtype=bool)
            for i in range(3):
                dx, dy = (vertices[:, i] - vertices[:, i - 1]).T
                self._good &= np.hypot(dx, dy) <= config.max_edge_m + self._tol

        self.diagnostics: dict[str, Any] = {
            "method": config.interpolation,
            "samples": n,
            "triangles": len(self._good),
            "triangles_within_edge_limit": int(self._good.sum()),
            "observed_centres_only": not bool(self._good.any()),
        }
        if config.interpolation in ("poly1", "poly2"):
            self._fit_polynomial()

    def _fit_polynomial(self) -> None:
        self._quadratic = self.config.interpolation == "poly2"
        self._scale = np.max(np.abs(self._xy), axis=0)
        if np.any(self._scale == 0):
            raise InsufficientSupportError("Polynomial samples must span both dimensions")
        design = _design(self._xy / self._scale, self._quadratic)
        try:
            coef, _, rank, singular = np.linalg.lstsq(design, self._z, rcond=None)
        except np.linalg.LinAlgError as exc:
            raise InsufficientSupportError("Polynomial fit failed to converge") from exc
        if rank < design.shape[1] or singular[-1] < 1e-8 * singular[0]:
            raise InsufficientSupportError("Rank-deficient or ill-conditioned polynomial fit")
        self._coef = coef
        self.diagnostics["global_polynomial"] = {
            "origin_m": self._origin.tolist(),
            "scale_m": self._scale.tolist(),
            "basis": ["1", "x", "y", "x^2", "x*y", "y^2"][: len(coef)],
            "coefficients_m": coef.tolist(),
            "rank": int(rank),
            "condition_number": float(singular[0] / singular[-1]),
        }

    def _supported_simplex(self, query: Array) -> NDArray[np.intp]:
        """Include boundaries shared by an accepted and a rejected triangle."""
        tri = self._tri
        if tri is None or not self._good.any():
            return np.full(len(query), -1, dtype=np.intp)
        simplex = tri.find_simplex(query).astype(np.intp)
        bad = np.flatnonzero((simplex >= 0) & ~self._good[simplex])
        if bad.size:
            rejected = simplex[bad]
            bary = _weights(tri, rejected, query[bad])
            simplex[bad] = -1
            # find_simplex chooses just one arbitrary triangle on a shared edge.
            for i in range(3):
                adjacent = tri.neighbors[rejected, i]
                ok = (np.abs(bary[:, i]) <= _BARY_TOL) & (adjacent >= 0)
                ok &= self._good[adjacent]
                simplex[bad[ok]] = adjacent[ok]
        return simplex

    def _linear(self, query: Array, simplex: NDArray[np.intp]) -> Array:
        tri = self._tri
        assert tri is not None
        corners = tri.simplices[simplex]
        weights = _weights(tri, simplex, query)
        delta = self._xy[corners] - query[:, None, :]
        dist = np.hypot(delta[:, :, 0], delta[:, :, 1])
        # A zero-weight third vertex on an edge is not a contributor.
        weights[np.abs(weights) <= _BARY_TOL] = 0.0
        valid = np.all((dist <= self.config.max_distance_m + self._tol) | (weights == 0), axis=1)
        valid &= np.all(weights >= 0, axis=1)
        result = np.full(len(query), np.nan)
        w = weights[valid]
        result[valid] = np.einsum("ij,ij->i", w, self._z[corners[valid]]) / w.sum(axis=1)
        return result

    def _idw(self, dist: Array, indices: NDArray[np.intp]) -> Array:
        # The exact-centre case is resolved before this method. Normalising by
        # the shortest distance avoids overflow when the IDW power is high.
        limit = min(self.config.max_distance_m, self.config.max_edge_m) + self._tol
        # Advanced indexing in predict() supplies a private scratch array.
        # Reuse it for weights to keep temporary storage bounded for large k.
        weights = dist
        nearest = dist[:, :1].copy()
        weights[dist > limit] = np.inf
        np.divide(nearest, weights, out=weights)
        np.power(weights, self.config.idw_power, out=weights)
        total = weights.sum(axis=1)
        result = np.full(len(dist), np.nan)
        numerator = np.einsum("ij,ij->i", weights, self._z[indices])
        np.divide(numerator, total, out=result, where=total > 0)
        return result

    def predict(self, query: Array) -> Array:
        """Return float64 heights, with NaN where support is insufficient."""
        cfg = self.config
        method = cfg.interpolation
        k = min(cfg.idw_k, len(self._z)) if method == "idw" else 1
        # Only the first and Nth distances are needed for the support test.
        # A list of ranks keeps SciPy's output 2-D even for a single neighbour.
        extra = int(cfg.min_neighbors > k)
        required = len(self._z) * _BYTES_PER_SAMPLE + len(query) * (768 + 48 * (k + extra))
        if required > self._budget:
            raise ResourceLimitError("Query block exceeds memory estimate. Reduce the block size.")
        query = np.asarray(query, dtype=np.float64)
        if query.shape != (len(query), 2) or not np.isfinite(query).all():
            raise ValueError("Expected finite query coordinates (M, 2)")
        result = np.full(len(query), np.nan)
        if not len(query):
            return result
        local = query - self._origin
        ranks = list(range(1, k + 1))
        if extra:
            ranks.append(cfg.min_neighbors)
        distances, indices = self._tree.query(local, k=ranks)
        rank = min(k + 1, cfg.min_neighbors) - 1
        # Count only neighbours that are eligible for IDW weighting.
        radius = min(cfg.max_distance_m, cfg.max_edge_m) if method == "idw" else cfg.max_distance_m
        enough = distances[:, rank] <= radius + self._tol
        observed = enough & (distances[:, 0] <= self._tol)
        candidates = enough & ~observed
        simplex = np.full(len(query), -1, dtype=np.intp)
        if candidates.any():
            simplex[candidates] = self._supported_simplex(local[candidates])
        valid = simplex >= 0
        if method in ("poly1", "poly2"):
            valid |= observed
            design = _design(local[valid] / self._scale, self._quadratic)
            result[valid] = design @ self._coef
            return result

        result[observed] = self._z[indices[observed, 0]]
        if method == "nearest":
            result[valid] = self._z[indices[valid, 0]]
        elif method == "idw":
            result[valid] = self._idw(distances[valid, :k], indices[valid, :k])
        elif method == "linear":
            result[valid] = self._linear(local[valid], simplex[valid])
        else:
            raise ValueError(f"Unknown surface method: {method}")
        return result
