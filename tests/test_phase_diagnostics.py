import numpy as np
import pytest
from insar_monitor.phase_diagnostics import interferogram_algebra_diagnostics as inspect
from insar_monitor.phase_diagnostics import paired_overlap_phase_diagnostics


def test_overlap_phase_preserves_sign_and_wraps_branch_cut():
    a=np.exp(1j*np.array([[3.1,-3.1]]));b=a*np.exp(.2j)
    before=a.copy()
    report=paired_overlap_phase_diagnostics(a,b,np.ones(a.shape,dtype=bool))
    assert report['phase_difference_rad']['circular_mean_signed']==pytest.approx(.2)
    assert report['unit_phasor_concentration']==pytest.approx(1)
    np.testing.assert_array_equal(a,before)
    assert report['scientific_validation']=='NOT_VALIDATED'


def test_overlap_exclusions_are_disjoint_and_account_for_all_pairs():
    a=np.array([[1,0],[complex('nan'),1]],dtype=complex)
    b=np.ones((2,2),dtype=complex)
    report=paired_overlap_phase_diagnostics(a,b,np.array([[True,True],[True,False]]))
    assert [report[key] for key in ['compared_pairs','excluded_by_support',
        'excluded_supported_nonfinite','excluded_supported_finite_zero']]==[1,1,1,1]


def test_overlap_cannot_report_success_without_valid_pairs():
    with pytest.raises(ValueError,match='No finite'):
        paired_overlap_phase_diagnostics(np.zeros((2,2)),np.ones((2,2)),np.ones((2,2),bool))
    with pytest.raises(ValueError,match='boolean'):
        paired_overlap_phase_diagnostics(np.ones((2,2)),np.ones((2,2)),np.ones((2,2)))


def arrays():
    r=np.array([[1+2j, -3+4j],[2-1j, -1-2j]])
    s=np.array([[2-3j, 1+2j],[-4-2j, 3-1j]])
    f=np.array([[.4,-.7],[3.1,-3.1]])
    return r,s,f


def test_expected_sign_conjugation_and_immutable_inputs():
    r,s,f=arrays();copies=[a.copy() for a in (r,s,f)]
    z=r*np.conj(s)*np.exp(-1j*f)
    report=inspect(r,s,z,f)
    assert report['circular_phase_error_rad']['max_absolute'] < 1e-14
    for a,b in zip((r,s,f),copies):np.testing.assert_array_equal(a,b)
    assert report['scientific_validation']=='NOT_VALIDATED'


@pytest.mark.parametrize('defect',['conjugate','flat_sign'])
def test_wrong_phase_convention_is_visible(defect):
    r,s,f=arrays()
    z=(np.conj(r)*s if defect=='conjugate' else r*np.conj(s))*np.exp(1j*f)
    assert inspect(r,s,z,f)['circular_phase_error_rad']['rms'] > .1


def test_zero_and_nonfinite_do_not_become_fake_phase_agreement():
    r,s,f=arrays();z=r*np.conj(s)*np.exp(-1j*f)
    r[0,0]=0;s[0,1]=np.nan
    report=inspect(r,s,z,f)
    assert report['compared_finite_nonzero_samples']==2
    assert report['excluded_nonfinite_samples']==1
    assert report['excluded_finite_zero_samples']==1


def test_empty_support_fails():
    with pytest.raises(ValueError):inspect(np.zeros((2,2)),np.ones((2,2)),np.ones((2,2)),np.zeros((2,2)))


def test_dimension_mismatch_fails():
    r,s,f=arrays()
    with pytest.raises(ValueError):inspect(r,s,r,f[:1])


def test_circular_difference_handles_pi_branch():
    r=np.ones((1,1),dtype=complex);z=np.exp(1j*np.array([[-np.pi+1e-5]]))
    report=inspect(r,r,z,np.array([[-np.pi+1e-5]]))
    assert report['circular_phase_error_rad']['max_absolute']==pytest.approx(2e-5)


def test_circular_mean_does_not_cancel_across_wrapped_branch_cut():
    reference = np.ones((1, 2), dtype=complex)
    observed = np.exp(1j * np.deg2rad(np.array([[179.0, -179.0]])))
    report = inspect(reference, reference, observed, np.zeros((1, 2)))
    mean = report['circular_phase_error_rad']['mean_signed']
    assert abs(mean) == pytest.approx(np.pi, abs=1e-12)
    assert report['circular_phase_error_rad']['mean_signed_defined']
    assert report['phase_error_unit_phasor_concentration'] > 0.99


@pytest.mark.parametrize('angles', [[0.0, np.pi], [0.0, np.pi / 2, np.pi, -np.pi / 2]])
def test_circular_mean_is_undefined_for_antipodal_or_uniform_phases(angles):
    reference = np.ones((1, len(angles)), dtype=complex)
    observed = np.exp(1j * np.asarray(angles).reshape(1, -1))
    report = inspect(reference, reference, observed, np.zeros(reference.shape))
    phase = report['circular_phase_error_rad']
    assert phase['mean_signed'] is None
    assert not phase['mean_signed_defined']
    assert report['phase_error_unit_phasor_concentration'] <= 16 * np.finfo(float).eps


def test_complex_arithmetic_overflow_fails_without_success_report():
    with pytest.raises(ValueError):
        inspect(np.full((1,1),1e200),np.full((1,1),1e200),np.ones((1,1)),np.zeros((1,1)))
