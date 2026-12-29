"""Bounded overlapping ICU tiles with verified integer-cycle component gauges.

Every tile uses the embedded ICU implementation. Overlaps establish integer
gauge constraints, not phase averages. Conflicting overlap samples or graph
cycles fail closed. Disconnected gauge graphs remain separate, and unresolved
ownership boundaries are cut explicitly. This algorithm is not equivalent to
one global ICU solve: native branch-cut choices can depend on tile boundaries.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import math
from pathlib import Path
import shutil

import numpy as np

from .errors import ProcessingError
from .icu import ICUResult, _integer, _number, icu_unwrap
from .runtime import (_windows_long_path, check_cancelled, close_memmaps, reserve_output,
                      sha256_file, track_memmap, write_json)
from .unwrap import phase_residues


@dataclass(frozen=True)
class TiledICUResult(ICUResult):
    method: str = 'icu_tiled_integer_gauges'
    paths: dict = field(default_factory=dict)

    @property
    def metadata(self):
        return self.diagnostics

    def close(self):
        """Release returned maps explicitly, including on Windows."""
        close_memmaps([self.phase, self.components, self.branch_cuts])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class _GaugeGraph:
    """Weighted union/find for g_b-g_a=k with exact Python integer offsets."""
    def __init__(self):
        self.parent, self.rank, self.weight = [], [], []

    def add(self, count):
        base = len(self.parent)
        self.parent.extend(range(base, base+count))
        self.rank.extend([0]*count)
        self.weight.extend([0]*count)
        return base

    def find(self, node):
        root, shift = node, 0
        while self.parent[root] != root:
            shift += self.weight[root]
            root = self.parent[root]
        cursor, remaining = node, shift
        while self.parent[cursor] != cursor:
            parent, edge = self.parent[cursor], self.weight[cursor]
            self.parent[cursor], self.weight[cursor] = root, remaining
            cursor, remaining = parent, remaining-edge
        return root, shift

    def constrain(self, a, b, cycle):
        ra, wa = self.find(a)
        rb, wb = self.find(b)
        if ra == rb:
            if wb-wa != cycle:
                raise ProcessingError('ICU_TILE_CYCLE',
                    'Overlapping tile components imply a nonzero integer-cycle graph loop')
            return False
        # g_root_b-g_root_a = (g_b-g_a) + (g_a-g_root_a) - (g_b-g_root_b)
        shift = int(cycle)+wa-wb
        if self.rank[ra] < self.rank[rb]:
            self.parent[ra], self.weight[ra] = rb, -shift
        else:
            self.parent[rb], self.weight[rb] = ra, shift
            if self.rank[ra] == self.rank[rb]:
                self.rank[ra] += 1
        return True


@contextmanager
def _tile_maps(tile):
    arrays = {}
    try:
        for name, path in tile['files'].items():
            arrays[name] = np.load(path, mmap_mode='r', allow_pickle=False)
        yield arrays
    finally:
        close_memmaps(arrays)


def _overlap_constraints(a, b, graph, *, minimum_samples, tolerance, counters,
                         maximum_pairs, cancelled):
    ay0, ay1, ax0, ax1 = a['extent']
    by0, by1, bx0, bx1 = b['extent']
    # Only b's owned core is assembled into the output. Its halo is temporary
    # context and must not veto a gauge using phase samples that will be dropped.
    cy0, cy1, cx0, cx1 = b['core']
    y0, y1, x0, x1 = max(ay0, cy0), min(ay1, cy1), max(ax0, cx0), min(ax1, cx1)
    if y0 >= y1 or x0 >= x1 or not a['components'] or not b['components']:
        return
    check_cancelled(cancelled)
    with _tile_maps(a) as left, _tile_maps(b) as right:
        sa, sb = np.s_[y0-ay0:y1-ay0, x0-ax0:x1-ax0], np.s_[y0-by0:y1-by0, x0-bx0:x1-bx0]
        la, lb = np.asarray(left['components'][sa]), np.asarray(right['components'][sb])
        ua, ub = np.asarray(left['phase'][sa]), np.asarray(right['phase'][sb])
        good = (la != 0) & (lb != 0) & np.isfinite(ua) & np.isfinite(ub)
        if not good.any():
            return
        difference = ua[good].astype(np.float64)-ub[good].astype(np.float64)
        cycles_float = np.rint(difference/(2*np.pi))
        fractional = np.abs(difference-2*np.pi*cycles_float)
        counters['maximum_overlap_fractional_residual_rad'] = max(
            counters['maximum_overlap_fractional_residual_rad'], float(fractional.max()))
        if np.any(fractional > tolerance):
            raise ProcessingError('ICU_TILE_FRACTIONAL',
                f'Tiles {a["index"]} and {b["index"]} disagree by a noninteger phase offset in their overlap')
        if np.any(np.abs(cycles_float) > 2**52):
            raise ProcessingError('ICU_TILE_GAUGE_RANGE', 'Integer gauge exceeds exact floating-point cycle representation')
        cycles = cycles_float.astype(np.int64)
        stride = b['components']+1
        keys = la[good].astype(np.uint64)*np.uint64(stride)+lb[good].astype(np.uint64)
        unique, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
        counters['overlap_component_pairs'] += int(unique.size)
        if counters['overlap_component_pairs'] > maximum_pairs:
            raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Tile overlap component-pair budget exceeded')
        lower, upper = np.full(unique.size, np.iinfo(np.int64).max, dtype=np.int64), np.full(unique.size, np.iinfo(np.int64).min, dtype=np.int64)
        np.minimum.at(lower, inverse, cycles)
        np.maximum.at(upper, inverse, cycles)
        if np.any(lower != upper):
            raise ProcessingError('ICU_TILE_MIXED_GAUGE',
                f'Tiles {a["index"]} and {b["index"]} need different integer offsets for the same overlap component pair')
        for i, key in enumerate(unique):
            if i % 256 == 0:
                check_cancelled(cancelled)
            if counts[i] < minimum_samples:
                counters['insufficient_overlap_pairs'] += 1
                continue
            ca, cb = divmod(int(key), stride)
            merged = graph.constrain(a['node_base']+ca-1, b['node_base']+cb-1, int(lower[i]))
            counters['accepted_overlap_constraints'] += 1
            counters['overlap_constraint_samples'] += int(counts[i])
            counters['graph_cycle_checks'] += int(not merged)


def _owned_residue_count(phase, quality, mask, core, minimum_coherence):
    y0, y1, x0, x1 = core
    h, w = phase.shape
    sl = np.s_[y0:min(y1+1, h), x0:min(x1+1, w)]
    p, q = np.asarray(phase[sl]), np.asarray(quality[sl])
    if min(p.shape) < 2:
        return 0
    good = np.isfinite(p) & np.isfinite(q) & (q >= minimum_coherence) & (q <= 1.)
    if mask is not None:
        good &= np.asarray(mask[sl], dtype=bool)
    residues, _ = phase_residues(p, good)
    return int(np.count_nonzero(residues))


def _wrapped(value):
    return np.remainder(value+np.pi, 2*np.pi)-np.pi


def _seams_and_edges(phase, components, cuts, wrapped, core_shape, *, tolerance,
                     rows_per_chunk, cancelled):
    h, w = phase.shape
    seam_cuts = 0
    # Separate neighboring ownership cores whose integer gauges could not be
    # connected with enough overlap observations. Never silently join them.
    for x in range(core_shape[1], w, core_shape[1]):
        for y in range(0, h, rows_per_chunk):
            check_cancelled(cancelled)
            sl = np.s_[y:min(y+rows_per_chunk, h)]
            a, b = np.asarray(components[sl, x-1]), np.asarray(components[sl, x])
            unresolved = (a != 0) & (b != 0) & (a != b)
            if unresolved.any():
                yy = np.flatnonzero(unresolved)+y
                seam_cuts += int(yy.size)
                phase[yy, x], components[yy, x], cuts[yy, x] = np.nan, 0, True
    for y in range(core_shape[0], h, core_shape[0]):
        check_cancelled(cancelled)
        a, b = np.asarray(components[y-1]), np.asarray(components[y])
        unresolved = (a != 0) & (b != 0) & (a != b)
        xx = np.flatnonzero(unresolved)
        seam_cuts += int(xx.size)
        phase[y, xx], components[y, xx], cuts[y, xx] = np.nan, 0, True
    max_error = 0.
    for y in range(0, h, rows_per_chunk):
        check_cancelled(cancelled)
        stop = min(y+rows_per_chunk, h)
        # Include the next row but give each vertical edge only one owner.
        sl = np.s_[y:min(stop+1, h)]
        p = np.asarray(phase[sl])
        labels = np.asarray(components[sl])
        source = _wrapped(np.asarray(wrapped[sl], dtype=np.float64))
        for a, b in ((np.s_[:-1, :], np.s_[1:, :]),
                     (np.s_[:stop-y, :-1], np.s_[:stop-y, 1:])):
            good = (labels[a] != 0) & (labels[a] == labels[b])
            if good.any():
                error = np.abs(p[b]-p[a]-_wrapped(source[b]-source[a]))
                value = float(error[good].max())
                max_error = max(max_error, value)
                if value > tolerance:
                    raise ProcessingError('ICU_TILE_SEAM',
                        'Assembled pixels in the same gauge component disagree with a wrapped neighbor edge')
    return seam_cuts, max_error


def icu_unwrap_tiled(phase, coherence, output_directory, *, valid=None,
                     tile_shape=(1024, 1024), overlap=64, minimum_overlap_samples=16,
                     overlap_tolerance_rad=1e-3, max_pixels=4_000_000,
                     max_total_pixels=500_000_000, max_tiles=10_000,
                     max_nodes=1_000_000, max_overlap_pairs=4_000_000,
                     memory_limit_mb=1024, minimum_coherence=.3,
                     minimum_component_pixels=16, num_trees=7, max_branch_length=64,
                     pixel_spacing_ratio=1., seed=0, cancelled=None, progress=None):
    """Unwrap a large raster with bounded ICU calls and verified tile gauges.

    ``tile_shape`` includes a per-side halo of ``overlap`` pixels. Owned cores
    have stride ``tile_shape - 2*overlap`` and cover the image exactly once.
    Matching common valid overlap pixels must agree on one integer-cycle
    offset for EACH pair of tile components. At least
    ``minimum_overlap_samples`` are needed to connect a component pair.
    Noninteger offsets, mixed integer offsets and inconsistent graph loops
    raise. Unsupported seams remain separate gauges and receive a cut.

    ``max_pixels`` limits EACH native ICU tile; ``max_total_pixels`` limits the
    scene. Resource estimates bound temporary arrays and graph storage, not OS
    page cache for mapped files. The output directory must be new or empty.
    Results are staged and published only after full seam verification.

    Returns a TiledICUResult with float64 phase, uint32 gauge components and
    Boolean cuts backed by NPY memmaps. Call ``result.close()`` in a finally
    block after consuming/copying them. The caller owns the output directory.
    Gauge constraints use the owned core of the newly added tile against prior
    tile extents; temporary halo samples are excluded. No algorithm fallback,
    phase averaging or real-scene acceptance is implied.
    """
    check_cancelled(cancelled)
    p, q = np.asarray(phase), np.asarray(coherence)
    if (p.ndim != 2 or q.shape != p.shape or min(p.shape, default=0) < 2 or
            p.dtype.kind not in 'fiu' or q.dtype.kind not in 'fiu' or
            np.iscomplexobj(p) or np.iscomplexobj(q)):
        raise ProcessingError('UNWRAP_SHAPE', 'Tiled ICU requires matching real 2D phase/coherence arrays')
    mask = None if valid is None else np.asarray(valid)
    if mask is not None and mask.shape != p.shape:
        raise ProcessingError('MASK_SHAPE', 'Validity mask differs from phase shape')
    if mask is not None and mask.dtype.kind not in 'bifu':
        raise ProcessingError('MASK_SHAPE', 'Validity mask must have a numeric or Boolean dtype')
    try:
        if len(tile_shape) != 2:
            raise ValueError()
        tile_shape = tuple(_integer('tile_shape', n, 4, 2**31-1) for n in tile_shape)
    except (TypeError, ValueError) as exc:
        raise ProcessingError('UNWRAP_CONFIG', 'tile_shape must contain two integer dimensions') from exc
    overlap = _integer('overlap', overlap, 1, (min(tile_shape)-1)//2)
    minimum_overlap_samples = _integer('minimum_overlap_samples', minimum_overlap_samples, 1, 2**31-1)
    tolerance = _number('overlap_tolerance_rad', overlap_tolerance_rad, 1e-8, .1)
    max_pixels = _integer('max_pixels', max_pixels, 1, 2**31-1)
    max_total_pixels = _integer('max_total_pixels', max_total_pixels, 1, 2**63-1)
    max_tiles = _integer('max_tiles', max_tiles, 1, 1_000_000)
    max_nodes = _integer('max_nodes', max_nodes, 1, 2**32-1)
    max_overlap_pairs = _integer('max_overlap_pairs', max_overlap_pairs, 1, 2**63-1)
    minimum_coherence = _number('minimum_coherence', minimum_coherence, 0., 1.)
    minimum_component_pixels = _integer('minimum_component_pixels', minimum_component_pixels, 1, 2**32-1)
    num_trees = _integer('num_trees', num_trees, 1, 64)
    max_branch_length = _integer('max_branch_length', max_branch_length, 1, 256)
    pixel_spacing_ratio = _number('pixel_spacing_ratio', pixel_spacing_ratio, 1/64, 64.)
    seed = _integer('seed', seed, 0, 2**32-1)
    memory_limit_mb = _number('memory_limit_mb', memory_limit_mb, 1/1024, 8_388_608.)
    if cancelled is not None and not callable(cancelled):
        raise ProcessingError('UNWRAP_CONFIG', 'cancelled must be callable')
    h, w = p.shape
    if p.size > max_total_pixels:
        raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Scene exceeds max_total_pixels')
    core_shape = tuple(value-2*overlap for value in tile_shape)
    rows, columns = math.ceil(h/core_shape[0]), math.ceil(w/core_shape[1])
    if rows*columns > max_tiles:
        raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Tile count exceeds max_tiles')
    layout, tile_pixels = [], 0
    for row in range(rows):
        for col in range(columns):
            y0, x0 = row*core_shape[0], col*core_shape[1]
            y1, x1 = min(h, y0+core_shape[0]), min(w, x0+core_shape[1])
            extent = (max(0, y0-overlap), min(h, y1+overlap),
                      max(0, x0-overlap), min(w, x1+overlap))
            pixels = (extent[1]-extent[0])*(extent[3]-extent[2])
            if pixels > max_pixels:
                raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Expanded tile exceeds the per-native-call max_pixels budget')
            tile_pixels += pixels
            layout.append({'index': len(layout), 'row': row, 'column': col,
                           'core': (y0, y1, x0, x1), 'extent': extent, 'pixels': pixels})
    maximum_tile = max(tile['pixels'] for tile in layout)
    memory_bytes = int(memory_limit_mb*1024**2)
    native_base = 256*maximum_tile+32*(2*max_branch_length+1)**2+1024**2
    metadata_reserve = 4096*len(layout)
    array_reserve = 32*maximum_tile+metadata_reserve
    if native_base+array_reserve > memory_bytes:
        raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Tile working-memory estimate exceeds memory_limit_mb; reduce tile_shape')
    disk_bytes = 9*tile_pixels+13*int(p.size)+4096*len(layout)+16*1024**2
    input_paths = [Path(value.filename) for value in (phase, coherence, valid)
                   if isinstance(value, np.memmap) and getattr(value, 'filename', None)]
    root = _windows_long_path(reserve_output(output_directory, input_paths))
    tiles_directory, staging, published = root/'tiles', root/'products.partial', root/'products'
    arrays, returned = {}, {}
    record = {'schema_version': '1.0', 'kind': 'TILED_ICU_UNWRAPPING', 'status': 'IN_PROGRESS',
              'shape': list(p.shape), 'method': 'icu_tiled_integer_gauges',
              'scientific_acceptance': False, 'estimated_peak_disk_bytes': disk_bytes}
    counters = {'overlap_component_pairs': 0, 'accepted_overlap_constraints': 0,
                'insufficient_overlap_pairs': 0, 'overlap_constraint_samples': 0,
                'graph_cycle_checks': 0, 'maximum_overlap_fractional_residual_rad': 0.}
    graph = _GaugeGraph()
    residues, empty_tiles, algorithm_residues, native_branch_cuts = 0, 0, 0, 0
    try:
        write_json(root/'manifest.json', record)
        if shutil.disk_usage(root).free < disk_bytes:
            raise ProcessingError('DISK_BUDGET', 'Insufficient disk space for tiled ICU staging and output')
        tiles_directory.mkdir()
        staging.mkdir()
        reach_y, reach_x = (tile_shape[0]-1)//core_shape[0], (tile_shape[1]-1)//core_shape[1]
        options = dict(minimum_coherence=minimum_coherence,
            minimum_component_pixels=minimum_component_pixels, num_trees=num_trees,
            max_branch_length=max_branch_length, pixel_spacing_ratio=pixel_spacing_ratio,
            seed=seed, max_pixels=max_pixels, cancelled=cancelled)
        native_version = None
        for tile in layout:
            check_cancelled(cancelled)
            native_budget = memory_bytes-array_reserve-256*len(graph.parent)
            if native_budget < native_base:
                raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Accumulated tile gauge graph exceeds the working-memory budget')
            y0, y1, x0, x1 = tile['extent']
            sl = np.s_[y0:y1, x0:x1]
            try:
                result = icu_unwrap(p[sl], q[sl], valid=None if mask is None else mask[sl],
                                    memory_limit_mb=native_budget/1024**2, **options)
            except ProcessingError as exc:
                if exc.code != 'UNWRAP_EMPTY':
                    raise
                empty_tiles += 1
                shape = (y1-y0, x1-x0)
                result = ICUResult(np.full(shape, np.nan, np.float32), np.zeros(shape, np.uint32),
                    0, 0, 0, branch_cuts=np.zeros(shape, bool), diagnostics={'empty': True})
            tile['components'] = int(result.component_count)
            if len(graph.parent)+tile['components'] > max_nodes:
                raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Tile component count exceeds max_nodes')
            if native_base+array_reserve+256*(len(graph.parent)+tile['components']) > memory_bytes:
                raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'Tile component graph exceeds the working-memory budget')
            if result.inconsistent_edges:
                raise ProcessingError('ICU_TILE_LOCAL_INCONSISTENCY', 'A native tile retained inconsistent phase edges')
            if (np.max(result.components, initial=0) > tile['components'] or
                    np.any((result.components != 0) & (~np.isfinite(result.phase) | result.branch_cuts))):
                raise ProcessingError('ICU_TILE_INVALID_RESULT', 'Native tile component/cut validity is inconsistent')
            tile['node_base'] = graph.add(tile['components'])
            tile['files'] = {}
            for name, data in (('phase', result.phase), ('components', result.components), ('cuts', result.branch_cuts)):
                check_cancelled(cancelled)
                path = tiles_directory/f'{tile["index"]:06d}_{name}.npy'
                np.save(path, data, allow_pickle=False)
                tile['files'][name] = str(path)
            native_version = result.diagnostics.get('native_version', native_version)
            algorithm_residues += int(result.diagnostics.get('algorithm_residue_count', 0))
            native_branch_cuts += int(result.diagnostics.get('branch_cut_pixels', 0))
            residues += _owned_residue_count(p, q, mask, tile['core'], minimum_coherence)
            del result
            row, col = tile['row'], tile['column']
            for rr in range(max(0, row-reach_y), row+1):
                for cc in range(max(0, col-reach_x), min(columns, col+reach_x+1)):
                    previous = rr*columns+cc
                    if previous >= tile['index']:
                        continue
                    _overlap_constraints(layout[previous], tile, graph,
                        minimum_samples=minimum_overlap_samples, tolerance=tolerance,
                        counters=counters, maximum_pairs=max_overlap_pairs, cancelled=cancelled)
            if progress:
                progress({'stage': 'icu_tiles', 'completed_tiles': tile['index']+1, 'total_tiles': len(layout)})
        if not graph.parent:
            raise ProcessingError('UNWRAP_EMPTY', 'No tile contains a supported component')
        roots = np.empty(len(graph.parent), np.int64)
        offsets = np.empty(len(graph.parent), np.int64)
        for node in range(len(graph.parent)):
            if node % 4096 == 0:
                check_cancelled(cancelled)
            root_node, offset = graph.find(node)
            if abs(offset) > 2**52:
                raise ProcessingError('ICU_TILE_GAUGE_RANGE', 'Global integer offset exceeds exact cycle representation')
            roots[node], offsets[node] = root_node, offset
        root_ids = np.unique(roots)
        node_labels = (np.searchsorted(root_ids, roots)+1).astype(np.uint32)
        for name, dtype in (('phase', '<f8'), ('components', '<u4'), ('cuts', '?')):
            arrays[name] = np.lib.format.open_memmap(staging/(name+'.npy'), mode='w+', dtype=dtype, shape=p.shape)
        for tile in layout:
            check_cancelled(cancelled)
            cy0, cy1, cx0, cx1 = tile['core']
            ey0, _, ex0, _ = tile['extent']
            target = np.s_[cy0:cy1, cx0:cx1]
            local = np.s_[cy0-ey0:cy1-ey0, cx0-ex0:cx1-ex0]
            with _tile_maps(tile) as source:
                labels = np.asarray(source['components'][local])
                values = np.asarray(source['phase'][local])
                good = (labels != 0) & np.isfinite(values) & ~source['cuts'][local]
                phase_block = np.full(values.shape, np.nan, np.float64)
                component_block = np.zeros(labels.shape, np.uint32)
                if good.any():
                    nodes = tile['node_base']+labels[good].astype(np.int64)-1
                    phase_block[good] = values[good].astype(np.float64)+2*np.pi*offsets[nodes]
                    component_block[good] = node_labels[nodes]
                arrays['phase'][target] = phase_block
                arrays['components'][target] = component_block
                arrays['cuts'][target] = source['cuts'][local]
        streaming_budget = memory_bytes-256*len(graph.parent)-metadata_reserve
        if w*96 > streaming_budget:
            raise ProcessingError('UNWRAP_RESOURCE_LIMIT', 'A scene row exceeds the final verification working-memory budget')
        rows_per_chunk = max(1, min(256, int(streaming_budget/max(1, w*96))))
        seam_cuts, max_edge_error = _seams_and_edges(arrays['phase'], arrays['components'], arrays['cuts'],
            p, core_shape, tolerance=tolerance, rows_per_chunk=rows_per_chunk, cancelled=cancelled)
        used = set()
        output_valid = output_cuts = 0
        for y in range(0, h, rows_per_chunk):
            check_cancelled(cancelled)
            block = arrays['components'][y:y+rows_per_chunk]
            labels = np.unique(block)
            used.update(int(value) for value in labels if value)
            output_valid += int(np.count_nonzero(block))
            output_cuts += int(np.count_nonzero(arrays['cuts'][y:y+rows_per_chunk]))
        if not used:
            raise ProcessingError('UNWRAP_EMPTY', 'No supported owned pixels remain after seam verification')
        dense = np.zeros(root_ids.size+1, np.uint32)
        dense[np.asarray(sorted(used), np.int64)] = np.arange(1, len(used)+1, dtype=np.uint32)
        for y in range(0, h, rows_per_chunk):
            check_cancelled(cancelled)
            sl = np.s_[y:y+rows_per_chunk]
            arrays['components'][sl] = dense[arrays['components'][sl]]
        close_memmaps(arrays)
        diagnostics = dict(counters,
            method='icu_tiled_integer_gauges', native_version=native_version,
            tile_count=len(layout), empty_tiles=empty_tiles, tile_component_nodes=len(graph.parent),
            component_count=len(used), output_valid_pixels=output_valid, branch_cut_pixels=output_cuts,
            residue_count=residues, inconsistent_edges=0, seam_exclusion_pixels=seam_cuts,
            maximum_assembled_edge_error_rad=max_edge_error,
            tile_algorithm_residue_count_sum=algorithm_residues,
            tile_branch_cut_pixel_count_sum=native_branch_cuts,
            tile_shape=list(tile_shape), owned_core_shape=list(core_shape), overlap=overlap,
            minimum_overlap_samples=minimum_overlap_samples, overlap_tolerance_rad=tolerance,
            overlap_constraint_region='new_tile_owned_core_intersect_prior_tile_extent',
            phase_dtype='float64', per_tile_phase_dtype='float32',
            gauge='integer-aligned overlap-component graph; disconnected roots retain independent native tile anchors',
            component_semantics='gauge-connected tile components, possibly separated spatially by excluded ownership cuts',
            ownership='one tile core only; invalid core pixels are not filled from another halo',
            global_solver_equivalence=False, scientific_acceptance=False,
            working_memory_estimate_bytes=native_base+array_reserve+256*len(graph.parent),
            estimated_peak_disk_bytes=disk_bytes,
            parameters={key: value for key, value in options.items() if key != 'cancelled'})
        artifacts = {}
        for path in staging.glob('*.npy'):
            check_cancelled(cancelled)
            artifacts[path.name] = {'bytes': path.stat().st_size, 'sha256': sha256_file(path, cancelled=cancelled)}
        record.update(status='COMPLETED', diagnostics=diagnostics, artifacts=artifacts,
                      paths={name: 'products/'+name+'.npy' for name in ('phase', 'components', 'cuts')})
        write_json(staging/'manifest.json', record)
        check_cancelled(cancelled)
        staging.replace(published)
        write_json(root/'manifest.json', record)
        shutil.rmtree(tiles_directory)
        for name in ('phase', 'components', 'cuts'):
            returned[name] = track_memmap(np.load(published/(name+'.npy'), mmap_mode='r', allow_pickle=False))
        return TiledICUResult(returned['phase'], returned['components'], residues, 0, len(used),
            branch_cuts=returned['cuts'], diagnostics=diagnostics,
            paths={name: str(published/(name+'.npy')) for name in ('phase', 'components', 'cuts')})
    except BaseException as exc:
        close_memmaps(arrays)
        close_memmaps(returned)
        for directory in (tiles_directory, staging, published):
            if directory.is_dir():
                shutil.rmtree(directory)
        record.update(status='CANCELLED' if getattr(exc, 'code', None) == 'CANCELLED' or isinstance(exc, KeyboardInterrupt) else 'FAILED',
                      error={'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)})
        write_json(root/'manifest.json', record)
        raise
    finally:
        close_memmaps(arrays)
        (root/'run.lock').unlink(missing_ok=True)


__all__ = ['TiledICUResult', 'icu_unwrap_tiled']
