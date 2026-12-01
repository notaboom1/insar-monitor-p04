"""Embedded Sentinel-1 scene processing, ICU unwrapping and RAW focusing.

No runtime tool discovery, automatic download or subprocess processing occurs.
"""
__version__ = "0.4.0"


def process_pair(*args, **kwargs):
    from .pipeline import process_pair as implementation
    return implementation(*args, **kwargs)


def process_stack(*args, **kwargs):
    from .stack import process_stack as implementation
    return implementation(*args, **kwargs)


def process_scene_pair(*args, **kwargs):
    from .scene import process_scene_pair as implementation
    return implementation(*args, **kwargs)


def process_scene_stack(*args, **kwargs):
    from .scene import process_scene_stack as implementation
    return implementation(*args, **kwargs)


def focus_raw(*args, **kwargs):
    from .focus import focus_raw as implementation
    return implementation(*args, **kwargs)


def inspect_raw(*args, **kwargs):
    from .raw import inspect_raw as implementation
    return implementation(*args, **kwargs)


def unwrap_phase(*args, **kwargs):
    from .unwrap import unwrap_phase as implementation
    return implementation(*args, **kwargs)


def resolve_processor_aux_manifest(*args, **kwargs):
    from .aux_selection import resolve_processor_aux_manifest as implementation
    return implementation(*args, **kwargs)


def __getattr__(name):
    from importlib import import_module
    types = {'AuxCandidate':'aux_selection', 'PairConfig': 'pipeline', 'GeoGrid': 'mosaic', 'MosaicConfig': 'mosaic',
             'FocusConfig': 'focus', 'RawSelection': 'raw', 'CancellationToken': 'runtime',
             'InternalCalibrationConfig':'raw_calibration','AntennaConfig':'raw_models',
             'AuxRadiometricConfig':'radiometry','AttitudeSeries':'antenna',
             'BeamPattern':'antenna','AntennaIllumination':'antenna',
             'EarthOrientationSeries':'attitude','AntennaMount':'attitude',
             'AtmosphericDelayGrid': 'atmosphere', 'AtmosphericWeatherVolume': 'atmosphere'}
    if name in types:
        return getattr(import_module('.' + types[name], __name__), name)
    raise AttributeError(name)


def capabilities():
    from ._native import backend_info
    return {
        "engine": "isce2-s1", "version": __version__,
        "upstream": "ISCE2 2.6.5", "upstream_commit": "b7702cfbd571681a133ebc5c3b23a10c78d52706",
        "scope": "Sentinel-1 IW SLC common-grid scene pairs/stacks; selected RAW pulse apertures",
        "native": backend_info(),
        "runtime_external_processes": False,
        "features": ["SAFE/EOF streaming", "ISCE2 Hermite orbit and TOPS carrier",
                     "range-Doppler coregistration with ESD", "IW1/IW2/IW3 and burst mosaics",
                     "joint epoch/swath phase ties", "ISCE3 ICU branch-cut unwrapping",
                     "shadow/layover/unknown terrain masks", "supplied atmospheric delay grids",
                     "3-D weather refractivity integration", "Sentinel-1 Level-0 packet decoding",
                     "linear range compression and native backprojection", "MintPy geographic HDF5",
                     "S1A/B and S1C/D measured internal calibration from RAW and original AUX files",
                     "strict local mission/ICID/AUX LatestValCover selection",
                     "measured EAP/AAP illumination with attitude and steering",
                     "original CPOD/RAW measured attitude and offline IAU Earth-frame conversion",
                     "AUX-derived backprojection RCS and beta0/sigma0/gamma0",
                     "optional ISCE2 table sinc and phase-only coherence profiles"],
        "scientific_acceptance_policy": "Computed per run from predeclared, hash-bound qualification evidence",
        "windows_validation": "Requires recorded native Windows CI execution",
        "not_implemented": ["EW/SM/GRD SAFE workflows", "unverified IPF ExtendedFlat/ExtendedTapered exact filter generation",
                            "complete published S1C/D IPF radiometry parity",
                            "SNAPHU backend", "full ISCE2 API and all-sensor equivalence"],
    }


__all__ = ['__version__', 'capabilities', 'process_pair', 'process_stack',
           'process_scene_pair', 'process_scene_stack', 'focus_raw', 'inspect_raw',
           'unwrap_phase', 'resolve_processor_aux_manifest', 'AuxCandidate', 'PairConfig', 'GeoGrid', 'MosaicConfig', 'FocusConfig',
           'RawSelection', 'CancellationToken', 'AtmosphericDelayGrid', 'AtmosphericWeatherVolume']
__all__ += ['InternalCalibrationConfig','AntennaConfig','AuxRadiometricConfig',
            'AttitudeSeries','BeamPattern','AntennaIllumination','EarthOrientationSeries','AntennaMount']
