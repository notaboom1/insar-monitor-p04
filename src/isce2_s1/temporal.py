"""Bounded fundamental-cycle diagnostics on actual common-grid interferograms.

Unwrapped edge gauges are retained. No component offset is fitted to make a
closure vanish. Wrapped diagnostics test only modulo 2*pi and are labeled so.
"""
from __future__ import annotations

from collections import deque
from pathlib import Path
import math
import shutil

import numpy as np

from .errors import ProcessingError
from .runtime import (check_cancelled, close_memmaps, input_fingerprints,
                      assert_inputs_unchanged, reserve_output, write_json, sha256_file)


def fundamental_cycles(dates, pairs):
    if not isinstance(dates, (list, tuple)) or len(dates) < 2 or len(set(dates)) != len(dates):
        raise ProcessingError('CLOSURE_NETWORK', 'Supply distinct acquisition dates')
    if len(dates)>10_000 or len(pairs)>100_000:
        raise ProcessingError('CLOSURE_RESOURCE_LIMIT', 'Network exceeds the explicit closure graph limit')
    adjacent = {date: [] for date in dates}
    seen = set()
    for index, pair in enumerate(pairs):
        if len(pair) != 2 or pair[0] == pair[1] or any(date not in adjacent for date in pair):
            raise ProcessingError('CLOSURE_NETWORK', 'Invalid temporal edge')
        key = frozenset(pair)
        if key in seen:
            raise ProcessingError('CLOSURE_NETWORK', 'Duplicate undirected edge')
        seen.add(key)
        first, second = pair
        adjacent[first].append((second, index, 1))
        adjacent[second].append((first, index, -1))
    visited = {dates[0]}
    tree = {date: [] for date in dates}
    tree_edges = set()
    queue = deque([dates[0]])
    while queue:
        node = queue.popleft()
        for other, edge, sign in adjacent[node]:
            if other not in visited:
                visited.add(other)
                queue.append(other)
                tree_edges.add(edge)
                tree[node].append((other, edge, sign))
                tree[other].append((node, edge, -sign))
    if len(visited) != len(dates):
        raise ProcessingError('CLOSURE_NETWORK', 'Temporal graph must be connected')
    cycles = []
    for index, (first, second) in enumerate(pairs):
        if index in tree_edges:
            continue
        # Traverse the non-tree edge first->second, then the unique tree path
        # second->first. Signs refer to each stored interferogram orientation.
        parent = {second: None}
        queue = deque([second])
        while first not in parent:
            node = queue.popleft()
            for other, edge, sign in tree[node]:
                if other not in parent:
                    parent[other] = (node, edge, sign)
                    queue.append(other)
        path = []
        node = first
        while parent[node] is not None:
            previous, edge, sign = parent[node]
            path.append((edge, sign))
            node = previous
        cycles.append([(index, 1), *reversed(path)])
    return cycles


def build_closure_products(root, dates, pairs, product_paths, *, tile_rows=256, cancelled=None):
    """Write one actual closure raster per independent temporal graph cycle.

    Product paths must provide matching `valid` and `unwrapped` (all edges), or
    matching `valid` and complex `wrapped`. Unwrapped products also require
    `connect_component`, with positive integer labels on supported pixels.
    Returned paths are absolute. Callers may relativize them in their manifest.
    """
    if type(tile_rows) is not int or tile_rows < 1:
        raise ProcessingError('CLOSURE_CONFIG', 'tile_rows must be a positive integer')
    if len(pairs) != len(product_paths):
        raise ProcessingError('CLOSURE_INPUTS', 'One product is required for every edge')
    cycles = fundamental_cycles(dates, pairs)
    if not cycles:
        return {'status': 'NO_CYCLES', 'cycle_count': 0, 'cycles': [],
                'reason': 'The selected connected network is a tree; temporal closure is unobservable'}
    unwrapped = all('unwrapped' in product for product in product_paths)
    field = 'unwrapped' if unwrapped else 'wrapped'
    required = {'valid', field} | ({'connect_component'} if unwrapped else set())
    if any(not required.issubset(product) for product in product_paths):
        raise ProcessingError('CLOSURE_INPUTS', 'All edges must have matching required phase/mask products')
    files = [Path(product[key]) for product in product_paths for key in required]
    destination = reserve_output(root, files)
    record = {'kind': 'FUNDAMENTAL_TEMPORAL_CLOSURE', 'status': 'IN_PROGRESS',
              'dates': list(dates), 'pairs': [list(pair) for pair in pairs],
              'cycle_count': len(cycles), 'phase_representation': 'unwrapped' if unwrapped else 'wrapped_modulo_2pi',
              'phase_units': 'radian', 'gauge_adjustment_applied': False,
              'gauge_status': 'Independent edge component gauges are retained; an integer-cycle residual is not removed',
              'cycles': []}
    arrays = []
    try:
        record['inputs'] = input_fingerprints(files, cancelled=cancelled)
        write_json(destination/'manifest.json', record)
        shape = None
        for cycle_index, cycle in enumerate(cycles):
            check_cancelled(cancelled)
            blocks = {}
            arrays = []
            for edge, _ in cycle:
                product = product_paths[edge]
                loaded = {}
                for key in sorted(required):
                    loaded[key] = np.load(product[key], mmap_mode='r', allow_pickle=False)
                    arrays.append(loaded[key])
                local = loaded[field].shape
                if len(local) != 2 or min(local) < 1 or any(value.shape != local for value in loaded.values()):
                    raise ProcessingError('CLOSURE_GRID', 'Phase, validity and component grids differ')
                if shape is None:
                    shape = local
                    needed = math.prod(shape) * 9 * len(cycles)
                    if shutil.disk_usage(destination).free < needed + 64*1024**2:
                        raise ProcessingError('DISK_BUDGET', 'Insufficient disk for explicit closure rasters')
                if local != shape or np.iscomplexobj(loaded[field]) == unwrapped:
                    raise ProcessingError('CLOSURE_GRID', 'Edges must share a grid and the declared real/complex phase representation')
                if unwrapped and loaded['connect_component'].dtype.kind not in 'iu':
                    raise ProcessingError('CLOSURE_COMPONENTS', 'Unwrapped components must use integer labels')
                blocks[edge] = loaded
            name = f'cycle_{cycle_index:04d}'
            phase_path, valid_path = destination/(name+'_closure.npy'), destination/(name+'_valid.npy')
            phase = np.lib.format.open_memmap(phase_path, mode='w+', dtype='<f8', shape=shape)
            valid = np.lib.format.open_memmap(valid_path, mode='w+', dtype='?', shape=shape)
            arrays.extend((phase, valid))
            count, sum_squares, maximum = 0, 0., 0.
            for start in range(0, shape[0], tile_rows):
                check_cancelled(cancelled)
                stop = min(shape[0], start+tile_rows)
                values = np.zeros((stop-start, shape[1]), dtype=np.float64)
                support = np.ones(values.shape, bool)
                for edge, sign in cycle:
                    block = blocks[edge]
                    data = np.asarray(block[field][start:stop])
                    good = np.asarray(block['valid'][start:stop], bool) & np.isfinite(data)
                    if unwrapped:
                        good &= block['connect_component'][start:stop] > 0
                        measured = data.astype(np.float64)
                    else:
                        good &= np.abs(data) > 0
                        measured = np.angle(data.astype(np.complex128))
                    support &= good
                    values += sign*np.where(good, measured, 0.)
                if not unwrapped:
                    values = np.remainder(values+np.pi, 2*np.pi)-np.pi
                support &= np.isfinite(values)
                phase[start:stop] = np.where(support, values, np.nan)
                valid[start:stop] = support
                finite = values[support]
                count += finite.size
                sum_squares += float(np.dot(finite, finite))
                if finite.size:
                    maximum = max(maximum, float(np.max(np.abs(finite))))
            close_memmaps(arrays)
            arrays = []
            record['cycles'].append({'id': name,
                'edges': [{'index': edge, 'pair': list(pairs[edge]), 'sign': sign,
                           'source_paths': {key: str(product_paths[edge][key]) for key in sorted(required)}}
                          for edge, sign in cycle],
                'valid_pixels': count, 'rmse_rad': math.sqrt(sum_squares/count) if count else None,
                'max_abs_rad': maximum if count else None,
                'paths': {'closure': str(phase_path), 'valid': str(valid_path)},
                'sha256': {'closure': sha256_file(phase_path, cancelled=cancelled),
                           'valid': sha256_file(valid_path, cancelled=cancelled)}})
            write_json(destination/'manifest.json', record)
        assert_inputs_unchanged(record['inputs'])
        record['status'] = 'COMPLETED'
        write_json(destination/'manifest.json', record)
        return record
    except BaseException as exc:
        record['status'] = 'CANCELLED' if getattr(exc, 'code', None) == 'CANCELLED' or isinstance(exc, KeyboardInterrupt) else 'FAILED'
        record['error'] = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)}
        write_json(destination/'manifest.json', record)
        raise
    finally:
        close_memmaps(arrays)
        (destination/'run.lock').unlink(missing_ok=True)
