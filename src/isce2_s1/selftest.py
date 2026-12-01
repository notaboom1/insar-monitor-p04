"""Small deterministic numerical/IO checks for an installed or frozen runtime."""
from __future__ import annotations

from pathlib import Path
import platform
import tempfile

import numpy as np

from ._native import backend_info, resample_complex, select_backend
from .errors import ProcessingError
from .orbit import Orbit


def self_test(*, require_native=False):
    """Check packaging and numerical identities, not real-scene InSAR accuracy."""
    backend='native' if require_native else 'auto'
    select_backend(backend)
    checks={}
    try:
        t=np.arange(5,dtype=float)
        p=np.column_stack((7e6+2*t,7500*t,20*t))
        v=np.tile((2.,7500.,20.),(len(t),1))
        position,velocity=Orbit(t,p,v,backend=backend).interpolate(np.array([1.25,2.5]))
        np.testing.assert_allclose(position,[[7000002.5,9375.,25.],[7000005.,18750.,50.]],atol=1e-7)
        np.testing.assert_allclose(velocity,[[2.,7500.,20.]]*2,atol=1e-7)
        checks['hermite_orbit']='passed'
        y,x=np.mgrid[:32,:32]
        source=np.exp(1j*(2.5*y+.03*x)).astype('complex64')
        rows,cols=np.array([9.3,18.2]),np.array([11.4,17.1])
        sampled,valid=resample_complex(source,rows,cols,doppler=2.5,backend=backend)
        expected=np.exp(1j*(2.5*rows+.03*cols))
        assert valid.all()
        assert np.max(np.abs(np.angle(sampled*np.conj(expected))))<.003
        checks['doppler_sinc']='passed'
        from scipy.fft import fft,ifft
        np.testing.assert_allclose(ifft(fft(np.arange(16.))).real,np.arange(16.),atol=1e-12)
        checks['fft_runtime']='passed'
        import erfa
        terrestrial=erfa.c2t06a(2400000.5,53736.,2400000.5,53736.,2.55060238e-7,1.860359247e-6)
        np.testing.assert_allclose(terrestrial@terrestrial.T,np.eye(3),atol=2e-14)
        assert abs(np.linalg.det(terrestrial)-1)<2e-14
        checks['erfa_terrestrial_rotation']='passed'
        from .isce2_compat import resample_complex_isce2,phase_only_coherence
        compatible,compatible_valid=resample_complex_isce2(source,np.array([10.]),np.array([12.]))
        assert compatible_valid.all()
        np.testing.assert_allclose(compatible,source[10,12],atol=2e-6)
        phase_coherence,phase_valid=phase_only_coherence(np.ones((8,8),np.complex64),window=3)
        np.testing.assert_allclose(phase_coherence[phase_valid],1.,atol=2e-7)
        checks['isce2_compatibility_profiles']='passed'
        if backend_info()['available']:
            from .icu import icu_unwrap
            measured=.31*y+.23*x+np.arctan2(y-15.5,x-15.5)
            unwrapped=icu_unwrap(measured,np.ones_like(measured),num_trees=3,
                                 max_branch_length=16,minimum_component_pixels=4)
            supported=np.isfinite(unwrapped.phase)
            assert supported.mean()>.7 and unwrapped.residue_count>0
            assert unwrapped.inconsistent_edges==0
            assert np.max(np.abs(np.angle(np.exp(1j*(unwrapped.phase[supported]-measured[supported])))))<5e-6
            checks['icu_residue_branch_cuts']='passed'
            from ._vendor.s1isp._huffman import decode
            values,used=decode(np.zeros(8,np.uint8),4,0,count=True)
            np.testing.assert_array_equal(values,np.zeros(4,np.uint8))
            assert used==8
            from ._vendor.s1isp.descriptors import PrimaryHeader
            PrimaryHeader.frombytes(bytes(6))
            checks['raw_huffman_bpack_bitstruct']='passed'
            from .focus import FocusConfig,backproject,chirp_replica,range_compress
            replica=chirp_replica(20e6,3e-6,-5e6,10e6/3e-6)
            echo=np.zeros(256,np.complex64);echo[100:100+len(replica)]=(2+3j)*replica
            compressed,good=range_compress(echo,replica)
            assert good[100] and np.argmax(np.abs(compressed))==100
            np.testing.assert_allclose(compressed[100],2+3j,atol=2e-6)
            count=16;target=np.array([[6378137.,0.,0.]])
            positions=np.column_stack((np.full(count,7000000.),np.linspace(-100,100,count),np.zeros(count)))
            delay=2*np.linalg.norm(positions-target,axis=1)/299792458.
            samples=(np.sinc(np.arange(256)[None,:]-100.25)*
                     np.exp(-2j*np.pi*5.405e9*delay[:,None]+.73j)).astype(np.complex64)
            focused,support,pulses=backproject(samples,np.ones(samples.shape,np.uint8),positions,
                np.zeros_like(positions),np.zeros_like(positions),delay-100.25/20e6,
                np.full(count,20e6),target,carrier_frequency_hz=5.405e9,
                config=FocusConfig(bistatic_motion=False,minimum_pulses=8))
            assert support.all() and np.all(pulses==count)
            assert abs(np.angle(focused[0])-.73)<3e-5 and abs(abs(focused[0])-1)<.015
            checks['raw_range_compression_backprojection']='passed'
            from .acceptance import _execute_raw_runtime_probe
            probes=_execute_raw_runtime_probe()
            np.testing.assert_allclose(probes['antenna_backprojection_samples'],[np.exp(.37j)],atol=2e-6)
            np.testing.assert_allclose(probes['antenna_backprojection_normalization'],[5.98],atol=2e-6)
            assert probes['antenna_backprojection_valid'].all()
            checks['calibrated_antenna_backprojection']='passed'
        from .geometry import ConstantDEM,llh_to_ecef
        from .visibility import classify_visibility
        ground=llh_to_ecef(0.,0.,0.)
        clock=np.array([-3.,-1.,1.,3.])
        sat=ground+np.array([700000.,-700000.,0.])+clock[:,None]*[0.,0.,7500.]
        geometry=Orbit(clock,sat,np.tile([0.,0.,7500.],(4,1)),backend=backend)
        visibility=classify_visibility(geometry,0.,ground,ConstantDEM(0.))
        assert visibility.usable and not visibility.unknown
        np.testing.assert_allclose(visibility.local_incidence_angle,45.,atol=1e-6)
        checks['terrain_visibility']='passed'
        import tifffile
        import h5py
        with tempfile.TemporaryDirectory(prefix='InSAR перевірка with spaces ') as directory:
            root=Path(directory)
            tifffile.imwrite(root/'signal.tif',source)
            np.testing.assert_array_equal(tifffile.imread(root/'signal.tif'),source)
            with h5py.File(root/'signal.h5','w') as stream:
                stream['signal']=source
            with h5py.File(root/'signal.h5','r') as stream:
                np.testing.assert_array_equal(stream['signal'][:],source)
        checks['tiff_hdf5_unicode_paths']='passed'
    except Exception as exc:
        raise ProcessingError('SELF_TEST_FAILED',str(exc)) from exc
    from .acceptance import engine_fingerprint
    return {'status':'passed','checks':checks,'platform':platform.platform(),
            'engine_fingerprint':engine_fingerprint(),
            'native':backend_info(),'synthetic_only':True,'scientific_acceptance':False,
            'scope':'Installed runtime and analytic numerical identities'}
