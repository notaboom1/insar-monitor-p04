"""Optional developer CLI; a bundled application calls the same in-process API."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import __version__, capabilities
from .errors import ProcessingError
from .pipeline import PairConfig, process_pair
from .runtime import write_json
from .selftest import self_test
from .stack import process_stack


def _configuration(data):
    if not isinstance(data, dict):
        raise ProcessingError('CONFIG_TYPE', 'config must be a JSON object')
    data = dict(data)
    for key in ('looks', 'coherence_window', 'selected_bursts','unwrap_tile_shape'):
        if key in data and data[key] is not None:
            if not isinstance(data[key], (list, tuple)):
                raise ProcessingError('CONFIG_TYPE', key + ' must be an array')
            data[key] = tuple(data[key])
    try:
        result = PairConfig(**data)
    except TypeError as exc:
        raise ProcessingError('CONFIG_INVALID', str(exc)) from exc
    result.validate()
    return result


def _request(path):
    path = Path(path).resolve(strict=True)
    if path.stat().st_size > 4 * 1024**2:
        raise ProcessingError('REQUEST_SIZE', 'Request JSON exceeds 4 MiB')
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ProcessingError('REQUEST_FORMAT', 'Request must be a JSON object')
    return value, path.parent


def _path(base, value):
    if not isinstance(value, str) or not value:
        raise ProcessingError('REQUEST_PATH', 'Paths must be nonempty strings')
    path = Path(value)
    return path if path.is_absolute() else base / path


def _path_map(base, value, name):
    if value is None:
        return None
    if not isinstance(value, dict) or not value:
        raise ProcessingError('REQUEST_FIELDS', name + ' must be a nonempty epoch/path object')
    return {key: _path(base, path) for key, path in value.items()}


def _acquisitions(base, value, *, by_swath=False):
    if by_swath and isinstance(value, dict):
        return {swath: _acquisitions(base, items) for swath, items in value.items()}
    if not isinstance(value, list):
        raise ProcessingError('REQUEST_FIELDS', 'acquisitions must be an array or a scene swath/array mapping')
    result = []
    for item in value:
        if not isinstance(item, dict) or set(item) - {'safe', 'orbit'} or 'safe' not in item:
            raise ProcessingError('REQUEST_FIELDS', 'Each acquisition requires safe and optional orbit')
        result.append({key: _path(base, path) for key, path in item.items()})
    return result


def _grid(value):
    from .mosaic import GeoGrid
    if not isinstance(value, dict):
        raise ProcessingError('REQUEST_GRID', 'grid must specify geographic pixel centres')
    try:
        grid = GeoGrid(**value)
    except TypeError as exc:
        raise ProcessingError('REQUEST_GRID', str(exc)) from exc
    grid.validate()
    return grid


def _calibration(path, memory_limit_mb):
    """Load only numeric arrays plus a scalar provenance string, never pickle."""
    import numpy as np
    import zipfile
    allowed = {'provenance', 'replica', 'sample_rate_hz', 'instrument_gain',
               'range_delay_bias_seconds', 'transmit_time_bias_seconds', 'range_carrier_hz'}
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > memory_limit_mb * 1024**2 // 4:
            raise ProcessingError('RAW_CALIBRATION_SIZE', 'Calibration archive exceeds one quarter of the memory budget')
    with np.load(path, allow_pickle=False) as archive:
        if set(archive.files) - allowed or 'provenance' not in archive.files:
            raise ProcessingError('RAW_CALIBRATION', 'Unexpected calibration keys or missing provenance')
        result = {name: archive[name] for name in archive.files}
    for key, value in result.items():
        if value.ndim == 0:
            result[key] = value.item()
    return result


def _run_request(command, request, base, progress):
    if not {'dem', 'output'}.issubset(request):
        raise ProcessingError('REQUEST_FIELDS', 'Request requires dem and output')
    dem, output = (_path(base, request[key]) for key in ('dem', 'output'))
    if command == 'raw-focus':
        import numpy as np
        from .focus import FocusConfig, focus_raw
        from .raw import RawSelection
        allowed = {'dem', 'output', 'raw', 'orbit', 'platform', 'grid', 'selection', 'config', 'calibration_file',
                   'qualification_policy','qualification_evidence','internal_calibration',
                   'calibration_raw_paths','antenna','radiometry'}
        if set(request) - allowed or not {'raw', 'orbit', 'platform', 'grid'}.issubset(request):
            raise ProcessingError('REQUEST_FIELDS', 'Unexpected/missing RAW focus fields')
        grid = _grid(request['grid'])
        config = FocusConfig(**request.get('config', {}))
        config.validate()
        selection = RawSelection(**request.get('selection', {}))
        selection.validate()
        calibration = (_calibration(_path(base, request['calibration_file']), config.memory_limit_mb)
                       if request.get('calibration_file') else None)
        qualification={key:_path(base,request[key]) for key in ('qualification_policy','qualification_evidence') if request.get(key) is not None}
        models={}
        for name,fields in [('internal_calibration',('aux_ins','aux_pp1')),
                            ('antenna',('aux_cal','aux_ins','attitude_file','steering_file','earth_orientation_file','antenna_to_body_file')),
                            ('radiometry',('aux_pp1','reference_filter_file','absolute_scale_file'))]:
            if request.get(name) is not None:
                if not isinstance(request[name],dict):
                    raise ProcessingError('REQUEST_FIELDS',name+' must be a configuration object')
                models[name]=dict(request[name])
                for key in fields:
                    if models[name].get(key) is not None:models[name][key]=_path(base,models[name][key])
                if name=='antenna' and models[name].get('attitude_raw_paths') is not None:
                    values=models[name]['attitude_raw_paths']
                    if not isinstance(values,list) or not values:
                        raise ProcessingError('REQUEST_FIELDS','attitude_raw_paths must be a nonempty path array')
                    models[name]['attitude_raw_paths']=[_path(base,value) for value in values]
        if request.get('calibration_raw_paths') is not None:
            values=request['calibration_raw_paths']
            if not isinstance(values,list) or not values:
                raise ProcessingError('REQUEST_FIELDS','calibration_raw_paths must be a nonempty path array')
            models['calibration_raw_paths']=[_path(base,value) for value in values]
        return focus_raw(_path(base, request['raw']), _path(base, request['orbit']), dem, output,
                         platform=request['platform'], latitudes=grid.north + np.arange(grid.height) * grid.y_step,
                         longitudes=grid.west + np.arange(grid.width) * grid.x_step, config=config,
                         selection=selection, calibration=calibration, progress=progress,**models,**qualification)
    config = _configuration(request.get('config', {}))
    common = {'config': config, 'progress': progress,
              'atmospheric_files': _path_map(base, request.get('atmospheric_files'), 'atmospheric_files')}
    for key in ('qualification_policy','qualification_evidence'):
        if request.get(key) is not None:
            common[key]=_path(base,request[key])
    common_fields = {'dem', 'output', 'config', 'atmospheric_files','qualification_policy','qualification_evidence'}
    scene = command in {'scene', 'scene-stack'}
    if scene:
        from .mosaic import MosaicConfig
        common.update(grid=_grid(request.get('grid')),
                      swaths=tuple(request.get('swaths', ('IW1', 'IW2', 'IW3'))),
                      mosaic_config=MosaicConfig(**request.get('mosaic_config', {})))
        common_fields |= {'grid', 'swaths', 'mosaic_config'}
    if command in {'process', 'scene'}:
        allowed = common_fields | {'reference_safe', 'secondary_safe', 'reference_orbit', 'secondary_orbit'}
        if scene:
            allowed.add('export_mintpy')
        if set(request) - allowed or not {'reference_safe', 'secondary_safe'}.issubset(request):
            raise ProcessingError('REQUEST_FIELDS', 'Unexpected/missing pair request fields')
        orbit = {key: _path(base, request[key]) for key in ('reference_orbit', 'secondary_orbit') if request.get(key)}
        implementation = process_pair
        if scene:
            from .scene import process_scene_pair
            implementation = process_scene_pair
            common['export_mintpy'] = request.get('export_mintpy', False)
            if not isinstance(common['export_mintpy'], bool):
                raise ProcessingError('REQUEST_FIELDS', 'export_mintpy must be Boolean')
        return implementation(_path(base, request['reference_safe']), _path(base, request['secondary_safe']),
                              dem, output, **common, **orbit)
    allowed = common_fields | {'acquisitions', 'reference_date', 'pairs', 'connections', 'export_mintpy'}
    if set(request) - allowed or 'acquisitions' not in request:
        raise ProcessingError('REQUEST_FIELDS', 'Unexpected/missing stack request fields')
    acquisitions = _acquisitions(base, request['acquisitions'], by_swath=scene)
    export = request.get('export_mintpy', False)
    if not isinstance(export, bool):
        raise ProcessingError('REQUEST_FIELDS', 'export_mintpy must be Boolean')
    implementation = process_stack
    if scene:
        from .scene import process_scene_stack
        implementation = process_scene_stack
    return implementation(acquisitions, dem, output, reference_date=request.get('reference_date'),
                          pairs=request.get('pairs'), connections=request.get('connections', 2),
                          export_mintpy=export, **common)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Embedded Sentinel-1 scene and RAW processor')
    parser.add_argument('--version', action='version', version=__version__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('capabilities')
    smoke = sub.add_parser('self-test')
    smoke.add_argument('--require-native', action='store_true')
    smoke.add_argument('--output', type=Path)
    for name in ('process', 'stack', 'scene', 'scene-stack', 'raw-focus'):
        command = sub.add_parser(name)
        command.add_argument('request', type=Path)
        command.add_argument('--json-lines', action='store_true', help='Write progress JSON to stderr')
    inventory = sub.add_parser('raw-inspect')
    inventory.add_argument('path', type=Path)
    inventory.add_argument('--platform', required=True, choices=('S1A', 'S1B', 'S1C', 'S1D'))
    inventory.add_argument('--maximum-packets', type=int, default=2_000_000)
    qualify=sub.add_parser('qualify',help='Evaluate predefined, exact-run numerical reference evidence')
    qualify.add_argument('run_directory',type=Path)
    qualify.add_argument('--policy',required=True,type=Path)
    qualify.add_argument('--evidence',required=True,type=Path)
    windows=sub.add_parser('windows-evidence',help='Collect actual native Windows execution probes')
    windows.add_argument('output_directory',type=Path)
    windows.add_argument('--junit',required=True,type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'capabilities':
            result = capabilities()
        elif args.command == 'self-test':
            result = self_test(require_native=args.require_native)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                write_json(args.output, result)
        elif args.command == 'raw-inspect':
            from .raw import inspect_raw
            result = inspect_raw(args.path, platform=args.platform, maximum_packets=args.maximum_packets)
        elif args.command == 'qualify':
            from .acceptance import apply_qualification_sidecar
            result=apply_qualification_sidecar(args.run_directory,policy_path=args.policy,evidence_path=args.evidence)
        elif args.command == 'windows-evidence':
            from .acceptance import record_windows_execution
            result={'receipt':str(record_windows_execution(args.output_directory,junit_report=args.junit))}
        else:
            request, base = _request(args.request)
            progress = ((lambda event: print(json.dumps(event, ensure_ascii=False, allow_nan=False),
                                             file=sys.stderr, flush=True)) if args.json_lines else None)
            result = _run_request(args.command, request, base, progress)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 3 if args.command=='qualify' and not result['report']['scientific_acceptance'] else 0
    except KeyboardInterrupt:
        print(json.dumps({'status': 'cancelled', 'code': 'CANCELLED'}), file=sys.stderr)
        return 130
    except (ProcessingError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({'status': 'failed', 'code': getattr(exc, 'code', type(exc).__name__),
                          'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
