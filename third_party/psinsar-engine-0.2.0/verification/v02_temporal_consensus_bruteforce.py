"""Independent integer enumeration audit of the optional temporal LP solver.

This is a development audit, not part of the production numerical engine.
Every optimum is enumerated independently of scipy.linprog and its dual.
"""
from __future__ import annotations

import argparse
import itertools
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from psinsar.temporal_consensus import reconcile_temporal_cycles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cases', type=int, default=100)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rng = np.random.default_rng(314159)
    n = 5
    pairs = np.array(list(itertools.combinations(range(n), 2)), dtype=np.int64)
    free_values = np.array(list(itertools.product(range(-5, 6), repeat=n - 1)), dtype=np.int64)
    report = {'kind': 'independent_small_graph_integer_enumeration', 'seed': 314159,
              'cases': args.cases, 'nodes': n, 'edges': len(pairs), 'integer_range': [-5, 5],
              'false_successes': [], 'accepted': 0, 'conservative_rejections': 0,
              'ambiguous_rejections': 0, 'exceptions': [], 'module_sha256_start': hashlib.sha256((ROOT / 'src/psinsar/temporal_consensus.py').read_bytes()).hexdigest()}
    started = time.perf_counter()
    for case in range(args.cases):
        reference = case % n
        vertices = np.array([v for v in range(n) if v != reference])
        labels = np.zeros((len(free_values), n), dtype=np.int64)
        labels[:, vertices] = free_values
        true = rng.integers(-1, 2, size=n)
        true[reference] = 0
        base = rng.uniform(-np.pi, np.pi, n)
        base[reference] = 0
        z = true[pairs[:, 1]] - true[pairs[:, 0]]
        corrupt = rng.choice(len(pairs), size=case % 4, replace=False)
        z[corrupt] += rng.choice([-1, 1], size=len(corrupt))
        weights = rng.choice([.25, .5, 1.0, 2.0], size=len(pairs))
        objective = np.sum(np.abs(labels[:, pairs[:, 1]] - labels[:, pairs[:, 0]] - z) * weights, axis=1)
        minimum = float(np.min(objective))
        winners = labels[objective == minimum]
        increments = base[pairs[:, 1]] - base[pairs[:, 0]] + 2 * np.pi * z
        try:
            answer = reconcile_temporal_cycles(base, pairs, increments, weights, reference,
                max_rejected_fraction=.5, min_dual_margin=.02)
            recovered = np.rint((answer.phase_rad - base) / (2 * np.pi))
            observed = np.isfinite(answer.phase_rad)
            observed[reference] = False
            if np.any(observed):
                report['accepted'] += 1
                # A partial result is valid only when every accepted node's
                # label is the same in every globally optimal integer solution.
                if not np.all(winners[:, observed] == recovered[observed]):
                    report['false_successes'].append({'case': case, 'optimum_count': len(winners),
                        'minimum_objective': minimum, 'reported_labels': {str(i): int(recovered[i]) for i in np.flatnonzero(observed)},
                        'integer_edges': z.tolist(), 'weights': weights.tolist()})
            elif len(winners) == 1:
                report['conservative_rejections'] += 1
            else:
                report['ambiguous_rejections'] += 1
        except Exception as exc:
            report['exceptions'].append({'case': case, 'type': type(exc).__name__, 'error': str(exc)})
    report['seconds'] = time.perf_counter() - started
    report['module_sha256_end'] = hashlib.sha256((ROOT / 'src/psinsar/temporal_consensus.py').read_bytes()).hexdigest()
    report['source_changed_during_audit'] = report['module_sha256_start'] != report['module_sha256_end']
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    return int(bool(report['false_successes'] or report['exceptions'] or report['source_changed_during_audit']))


if __name__ == '__main__':
    raise SystemExit(main())
