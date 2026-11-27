"""Single-swath deburst row-copy diagnostics, not geometric or seam-phase QA."""
import math
import numpy as np


def deburst_row_candidates(burst_start_seconds, lines_per_burst, interval_seconds,
                           target_rows, *, end_policy=None, target_start_seconds=0.0,
                           timing_uncertainty_seconds=0.0):
    """Predict stored rows under an explicit terminal-sample time-domain policy."""
    starts = list(burst_start_seconds)
    rows = list(target_rows)
    dt = interval_seconds
    uncertainty = timing_uncertainty_seconds
    if (end_policy not in ('sample_center_inclusive', 'half_open')
            or not starts or len(starts) > 64 or type(lines_per_burst) is not int or lines_per_burst < 2
            or len(rows) > 100000 or any(type(y) is not int or y < 0 for y in rows)
            or rows != sorted(set(rows)) or not math.isfinite(dt) or dt <= 0
            or not math.isfinite(target_start_seconds) or not math.isfinite(uncertainty)
            or uncertainty < 0 or uncertainty >= dt / 2
            or any(not math.isfinite(v) for v in starts)
            or any(a >= b for a,b in zip(starts, starts[1:]))):
        raise ValueError('Invalid or unbounded deburst timing inputs')
    ends = [v + (lines_per_burst - 1) * dt for v in starts]
    mapping = []
    for y in rows:
        time = target_start_seconds + y * dt
        available = [j for j in range(len(starts))
                     if starts[j] <= time and (time <= ends[j] if end_policy == 'sample_center_inclusive'
                                                else time < ends[j])]
        if len(available) > 2:
            raise ValueError('More than two overlapping bursts are unsupported')
        ambiguous = False
        if len(available) == 2:
            left, right = available
            if right != left + 1:
                raise ValueError('Nonadjacent overlap is unsupported')
            midpoint = (ends[left] + starts[right]) / 2
            ambiguous = uncertainty > 0 and abs(time - midpoint) <= uncertainty
            if not ambiguous:
                available = [right if time > midpoint else left]
        indices = [j * lines_per_burst + math.floor((time - starts[j]) / dt + .5) for j in available]
        if any(index < j * lines_per_burst or index >= (j + 1) * lines_per_burst
               for index,j in zip(indices, available)):
            raise ValueError('Nearest row would leave burst bounds')
        mapping.append({'target_row': y, 'source_rows': indices, 'timing_ambiguous': ambiguous,
                        'terminal_sample_time_policy': end_policy})
    return mapping


def compare_deburst_components(source_i, source_q, target_i, target_q, row_mapping,
                               *, column_start, column_stop):
    """Compare exact components in a declared interior rectangle, one row at a time."""
    si,sq,ti,tq = [np.asarray(v) for v in (source_i,source_q,target_i,target_q)]
    if (any(v.ndim != 2 or v.dtype.kind not in 'if' for v in (si,sq,ti,tq))
            or si.shape != sq.shape or ti.shape != tq.shape or si.shape[1] != ti.shape[1]
            or type(column_start) is not int or type(column_stop) is not int
            or not 0 <= column_start < column_stop <= si.shape[1]
            or column_stop-column_start > 131072 or not row_mapping or len(row_mapping) > 100000
            or len(row_mapping)*(column_stop-column_start) > 512_000_000):
        raise ValueError('Invalid or unbounded component comparison')
    mismatch = unsupported = ambiguous = nonfinite = zero = phase_support = 0
    first = None
    selections = []
    seen = set()
    policies = {entry.get('terminal_sample_time_policy') for entry in row_mapping}
    if len(policies) != 1 or next(iter(policies)) not in ('sample_center_inclusive', 'half_open'):
        raise ValueError('Row mapping must carry one explicit terminal sample time policy')
    terminal_policy = next(iter(policies))
    width = column_stop-column_start
    for entry in row_mapping:
        y = entry['target_row']; candidates = entry['source_rows']
        flag = entry['timing_ambiguous']
        if (entry.get('terminal_sample_time_policy') != terminal_policy
                or type(y) is not int or y in seen or not 0 <= y < ti.shape[0]
                or type(flag) is not bool or len(candidates) > 2
                or len(set(candidates)) != len(candidates)
                or len(candidates) == 2 and not flag
                or any(type(row) is not int or not 0 <= row < si.shape[0] for row in candidates)):
            raise ValueError('Invalid row mapping; alternatives require explicit timing ambiguity')
        seen.add(y)
        ambiguous += int(flag)
        if not candidates:
            unsupported += 1
            continue
        oi,oq = ti[y,column_start:column_stop],tq[y,column_start:column_stop]
        comparisons = []
        for row in candidates:
            ri,rq = si[row,column_start:column_stop],sq[row,column_start:column_stop]
            finite = np.isfinite(ri)&np.isfinite(rq)&np.isfinite(oi)&np.isfinite(oq)
            unequal = (ri != oi)|(rq != oq)|~finite
            comparisons.append((int(np.count_nonzero(unequal)),row,unequal,finite,ri,rq))
        count,row,unequal,finite,ri,rq = min(comparisons,key=lambda item:item[0])
        mismatch += count
        nonfinite += int(np.count_nonzero(~finite))
        zero += int(np.count_nonzero(finite & (ri == 0)&(rq == 0)&(oi == 0)&(oq == 0)))
        phase_support += int(np.count_nonzero(finite & ((ri != 0)|(rq != 0)) & ((oi != 0)|(oq != 0))))
        if count and first is None:
            first = {'target_row':y,'source_row':row,'sample':column_start+int(np.flatnonzero(unequal)[0])}
        selections.append({'target_row':y,'source_row':row,'timing_ambiguous':flag})
    compared = (len(row_mapping)-unsupported)*width
    return {
        'status': 'DEBURST_COPY_COMPONENT_MISMATCH' if mismatch else
                  'DEBURST_COPY_COMPONENTS_INCOMPLETE' if unsupported else
                  'DEBURST_COPY_COMPONENTS_EQUAL_NOT_INSAR_READY',
        'scientific_validation':'NOT_VALIDATED',
        'terminal_sample_time_policy': terminal_policy,
        'column_interval_half_open':[column_start,column_stop],
        'target_rows_requested':len(row_mapping),'unsupported_target_rows':unsupported,
        'complex_samples_compared':compared,'mismatching_complex_samples':mismatch,
        'nonfinite_compared_samples':nonfinite,'equal_zero_complex_samples':zero,
        'nonzero_phase_support_samples':phase_support,
        'timing_ambiguous_target_rows':ambiguous,'first_mismatch_zero_based':first,
        'row_selections':selections,
        'limitations':[
            'Exact copies are checked only in the declared rectangle and supplied row mapping.',
            'Terminal sample policy is explicit caller input and remains unverified against native processor output.',
            'At explicitly timing-ambiguous seams, either declared candidate may match; this is not a uniquely predicted row.',
            'Equal zero samples do not provide phase evidence; nonfinite values count as mismatches.',
            'No independent geometric accuracy, burst seam continuity or original parent-SLC equality is established.',
        ],
    }


def inspect_deburst_border_support(target_i, target_q, *, row_start, row_stop,
                                   column_start, column_stop):
    """Count the entire target raster against a caller-declared half-open copy rectangle."""
    i,q = np.asarray(target_i),np.asarray(target_q)
    if (i.ndim != 2 or q.shape != i.shape or i.dtype.kind not in 'if' or q.dtype.kind not in 'if'
            or i.size == 0 or i.size > 512_000_000 or i.shape[1] > 131072
            or any(type(v) is not int for v in (row_start,row_stop,column_start,column_stop))
            or not 0 <= row_start < row_stop <= i.shape[0]
            or not 0 <= column_start < column_stop <= i.shape[1]):
        raise ValueError('Invalid raster or declared deburst copy bounds')
    counts = {key:dict(samples=0,finite_nonzero=0,finite_zero=0,nonfinite=0)
              for key in ('inside_declared_copy_rectangle','outside_declared_copy_rectangle')}
    first_outside = None
    for y in range(i.shape[0]):
        segments = ([(0,i.shape[1],False)] if y < row_start or y >= row_stop else
                    [(0,column_start,False),(column_start,column_stop,True),(column_stop,i.shape[1],False)])
        for left,right,inside in segments:
            a,b = i[y,left:right],q[y,left:right]
            finite = np.isfinite(a)&np.isfinite(b)
            nonzero = finite & ((a != 0)|(b != 0))
            group = counts['inside_declared_copy_rectangle' if inside else 'outside_declared_copy_rectangle']
            group['samples'] += int(a.size)
            group['finite_nonzero'] += int(np.count_nonzero(nonzero))
            group['finite_zero'] += int(np.count_nonzero(finite & ~nonzero))
            group['nonfinite'] += int(np.count_nonzero(~finite))
            unexpected = nonzero | ~finite
            if not inside and first_outside is None and np.any(unexpected):
                first_outside = {'line':y,'sample':left+int(np.flatnonzero(unexpected)[0])}
    outside = counts['outside_declared_copy_rectangle']
    return {
        'status':'DEBURST_OUTSIDE_PADDING_ZERO_NOT_INSAR_READY' if outside['finite_nonzero']==0 and outside['nonfinite']==0
                 else 'DEBURST_OUTSIDE_DECLARED_BOUNDS_HAS_DATA_OR_NONFINITE',
        'scientific_validation':'NOT_VALIDATED',
        'shape_lines_samples':list(i.shape),'total_target_samples':int(i.size),
        'declared_copy_row_interval_half_open':[row_start,row_stop],
        'declared_copy_column_interval_half_open':[column_start,column_stop],
        **counts,'first_unexpected_outside_sample_zero_based':first_outside,
        'limitations':[
            'The rectangle is supplied by the caller; this function does not establish valid physical support.',
            'Zero padding has no measurable complex phase and is not phase agreement.',
            'Finite nonzero inside values do not prove geometric accuracy or burst seam continuity.',
        ],
    }
