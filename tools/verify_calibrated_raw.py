"""Developer verification using independently encoded SYNTHETIC radar echoes.

This script needs the source distribution, its tests and development runtime.
It is never part of production data preparation or scientific qualification.
"""
from pathlib import Path
import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]


def main():
    import numpy as np
    from isce2_s1.acceptance import engine_fingerprint
    from tests.test_raw_models import focus_physical_case
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'reports/RAW_CALIBRATED_VALIDATION.json')
    args=parser.parse_args()
    cases=[]
    with tempfile.TemporaryDirectory(prefix='SYNTHETIC_calibrated_RAW_') as directory:
      for absolute_scale in (False,True):
        case_dir=Path(directory)/('known_rcs_scale' if absolute_scale else 'explicit_relative_model')
        case_dir.mkdir()
        f,antenna,radiometry,output,record=focus_physical_case(case_dir,absolute_scale=absolute_scale)
        relative=np.load(output/'slc.npy')[1,1]/f['case']['amplitude']
        gain=np.load(output/'calibration_gain.npy')[:,0]
        phase_error=float(abs(np.angle(relative)))
        amplitude_error=float(abs(abs(relative)-1.))
        limits={'maximum_relative_amplitude_error':.015,'maximum_phase_error_rad':.01}
        limits['maximum_relative_rcs_error']=.03
        rcs=float(np.load(output/'rcs.npy')[1,1])
        result={
            'name':case_dir.name,
            'data_kind':'synthetic_physical_echoes_and_original_schema_synthetic_auxiliaries',
            'chain':['real_packet_decoder','PCC_RF_replica_reconstruction','PG_drift_compensation',
                     'internal_delay_correction','range_compression','complex_antenna_backprojection',
                     'independent_known_RCS_scale' if absolute_scale else 'explicit_relative_radiometry'],
            'target_relative_amplitude':float(abs(relative)),
            'target_phase_error_rad':phase_error,
            'instrument_gain_maximum_relative_error':float(np.max(abs(gain/f['expected_gain']-1))),
            'peak_flat_index':int(np.argmax(abs(np.load(output/'slc.npy')))),
            'antenna_applied':record['antenna_illumination']['applied'],
            'radiometry_applied':record['radiometric_calibration']['applied'],
            'absolute_backscatter_units':record['radiometric_calibration']['absolute_backscatter_units'],
            'radiometric_status':record['radiometric_calibration'].get('radiometric_status'),
            'radiometry_valid_pixels':int(np.load(output/'radiometry_valid.npy').sum()),
            'target_rcs_m2':rcs if absolute_scale else None,
            'known_rcs_m2':100. if absolute_scale else None,
            'target_relative_rcs_error':abs(rcs/100.-1.) if absolute_scale else None,
            'replica_count':len(record['calibration']['replica_artifacts']),
            'limits':limits,'passed':bool(amplitude_error<limits['maximum_relative_amplitude_error']
                and phase_error<limits['maximum_phase_error_rad']
                and (not absolute_scale or abs(rcs/100.-1.)<limits['maximum_relative_rcs_error'])
                and record['radiometric_calibration']['absolute_backscatter_units']==absolute_scale),
            'scientific_acceptance':False,'real_raw_to_ipf_comparison':False,
            'scope':'Encoded synthetic chain and operator consistency; does not certify absolute physical calibration or whole IPF parity',
            'input_sha256':{Path(item['path']).name:item['sha256'] for item in record['inputs']},
            'outputs_sha256':record['artifacts'],
        }
        cases.append(result)
    result={
        'kind':'INDEPENDENT_SYNTHETIC_ENCODED_RAW_CALIBRATION_VERIFICATION',
        'created_utc':datetime.now(timezone.utc).isoformat(),
        'engine_fingerprint':engine_fingerprint(),
        'cases':cases,'passed':all(case['passed'] for case in cases),
        'scientific_acceptance':False,'real_raw_to_ipf_comparison':False,
        'scope':'Synthetic independent forward echoes and declared known-RCS observations; not real-scene qualification',
    }
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')
    print(json.dumps({'passed':result['passed'],'scientific_acceptance':False,
        'cases':[{key:case[key] for key in ('name','passed','target_relative_amplitude',
        'target_phase_error_rad','target_relative_rcs_error','absolute_backscatter_units')} for case in cases]}))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
