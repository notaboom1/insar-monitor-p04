"""Wrong-channel antenna objects must fail the actual encoded RAW workflow."""
from copy import copy

import pytest

from isce2_s1.errors import ProcessingError
from isce2_s1.focus import FocusConfig, focus_raw
from isce2_s1.raw import RawSelection
from tests.test_raw_models import models_fixture


@pytest.mark.parametrize('field,value',[('polarization','VH'),('swath','IW2')])
def test_bound_antenna_rejects_wrong_pattern_channel(tmp_path,field,value):
    fixture,configuration,_ = models_fixture(tmp_path)
    case=fixture['case'];times=case['expected_times']
    positions,_=case['orbit'].interpolate(times)
    model=configuration.build(fixture['pulses'],times,positions,case['orbit'],platform='S1A')
    # Same real test packet times/states, but a pattern for a different channel.
    model.pattern=copy(model.pattern)
    setattr(model.pattern,field,value)
    with pytest.raises(ProcessingError,match='RAW_ANTENNA_BINDING'):
        focus_raw(case['path'],case['orbit'],case['dem'],tmp_path/'rejected',platform='S1A',
            latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
            selection=RawSelection(swath_number=2),config=FocusConfig(minimum_pulses=20),
            internal_calibration=fixture['config'],calibration_raw_paths=fixture['raw_paths'],antenna=model)
    assert not (tmp_path/'rejected'/'slc.npy').exists()


def test_bound_antenna_cannot_guess_instrument_swath_mapping(tmp_path):
    fixture,configuration,_ = models_fixture(tmp_path)
    case=fixture['case'];times=case['expected_times']
    positions,_=case['orbit'].interpolate(times)
    model=configuration.build(fixture['pulses'],times,positions,case['orbit'],platform='S1A')
    with pytest.raises(ProcessingError,match='RAW_ANTENNA_IDENTITY_REQUIRED'):
        focus_raw(case['path'],case['orbit'],case['dem'],tmp_path/'rejected',platform='S1A',
            latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
            selection=RawSelection(swath_number=2),config=FocusConfig(minimum_pulses=20),antenna=model)
    assert not (tmp_path/'rejected'/'slc.npy').exists()


def test_bound_antenna_uses_original_map_and_substage_honors_host_memory(tmp_path):
    fixture,configuration,_ = models_fixture(tmp_path)
    case=fixture['case'];times=case['expected_times']
    positions,_=case['orbit'].interpolate(times)
    model=configuration.build(fixture['pulses'],times,positions,case['orbit'],platform='S1A')
    result=focus_raw(case['path'],case['orbit'],case['dem'],tmp_path/'focused',platform='S1A',
        latitudes=[-4.01,-4.,-3.99],longitudes=[-.01,0.,.01],
        selection=RawSelection(swath_number=2),config=FocusConfig(minimum_pulses=20,memory_limit_mb=64),
        internal_calibration=fixture['config'],calibration_raw_paths=fixture['raw_paths'],antenna=model)
    assert result['status']=='COMPLETED' and result['scientific_acceptance'] is False
    assert result['calibration']['limits']['memory_limit_mb']==64
    assert fixture['config'].memory_limit_mb==1024
    identity=result['antenna_illumination']['raw_channel_identity']
    assert identity['swath']=='IW1' and identity['polarization']=='VV'
    assert len(identity['aux_ins_sha256'])==64 and identity['channels']
