import xml.etree.ElementTree as ET

import pytest

from insar_monitor.snap_diagnostics import inspect_snap_esd, snap_run_diagnostic_status
from insar_monitor.transfer import IntegrityError


def document():
    root = ET.Element('Dimap_Document')
    parent = ET.SubElement(root, 'Dataset_Sources')
    for name in ('metadata', 'Abstracted_Metadata', 'ESD Measurement', 'test_pair'):
        parent = ET.SubElement(parent, 'MDElem', name=name)
    specs = {
        'Overall_Range_Azimuth_Shift': {'rangeShift': .02, 'azimuthShift': .001},
        'Range_Shift_Per_Burst': {'rangeShift': .02, 'burstIndex': 0},
        'Azimuth_Shift_Per_Burst': {'azimuthShift': -.03, 'burstIndex': 0},
        'Azimuth_Shift_Per_Overlap': {'azimuthShift': -.001, 'overlapIndex': 0},
        'Azimuth_Shift_Per_Block': {'azimuthShift': -.002, 'overlapIndex': 0, 'blockIndex': 0},
    }
    for name, fields in specs.items():
        swath = ET.SubElement(ET.SubElement(parent, 'MDElem', name=name), 'MDElem', name='IW2')
        if name != 'Overall_Range_Azimuth_Shift':
            ET.SubElement(swath, 'MDATTR', name='count').text = '1'
            swath = ET.SubElement(swath, 'MDElem', name='list.0')
        for field, value in fields.items():
            node = ET.SubElement(swath, 'MDATTR', name=field)
            if field.endswith('Shift'):
                node.set('unit', 'pixel')
            node.text = str(value)
    return root


def save(tmp_path, root):
    path = tmp_path / 'sample.dim'
    ET.ElementTree(root).write(path)
    return path


def test_preserves_signed_estimates_without_scientific_gate(tmp_path):
    root = document()
    ET.SubElement(root.find(".//MDElem[@name='ESD Measurement']"), 'MDElem', name='Network')
    report = inspect_snap_esd(save(tmp_path, root))
    sections = report['pairs'][0]['sections']
    assert sections['Overall_Range_Azimuth_Shift']['IW2']['azimuthShift'] == .001
    assert sections['Azimuth_Shift_Per_Overlap']['IW2'][0]['azimuthShift'] == -.001
    assert report['scientific_validation'] == 'NOT_VALIDATED'
    assert len(report['source']['sha256']) == 64


@pytest.mark.parametrize('defect', ['nonfinite', 'unit', 'count', 'duplicate', 'missing', 'negative_index', 'swath'])
def test_rejects_unreliable_metadata(tmp_path, defect):
    root = document()
    if defect == 'nonfinite':
        root.find(".//MDATTR[@name='azimuthShift']").text = 'NaN'
    elif defect == 'unit':
        root.find(".//MDATTR[@name='rangeShift']").set('unit', 'metre')
    elif defect == 'count':
        root.find(".//MDATTR[@name='count']").text = '2'
    elif defect == 'duplicate':
        swath = root.find(".//MDElem[@name='Overall_Range_Azimuth_Shift']/MDElem")
        ET.SubElement(swath, 'MDATTR', name='rangeShift', unit='pixel').text = '0'
    elif defect == 'missing':
        root.find(".//MDElem[@name='ESD Measurement']").clear()
    elif defect == 'negative_index':
        root.find(".//MDATTR[@name='burstIndex']").text = '-1'
    else:
        root.find(".//MDElem[@name='IW2']").set('name', 'IW1')
    with pytest.raises(IntegrityError):
        inspect_snap_esd(save(tmp_path, root))


def test_rejects_external_entity(tmp_path):
    path = tmp_path / 'unsafe.dim'
    path.write_text('<!DOCTYPE x [<!ENTITY e SYSTEM "file:///secret">]><Dimap_Document>&e;</Dimap_Document>')
    with pytest.raises(IntegrityError):
        inspect_snap_esd(path)


def test_zero_exit_with_complete_evidence_is_diagnostic_only():
    status = snap_run_diagnostic_status(dict(exit_code=0, timed_out=False,
                                            outputs_fresh=True, source_dimap_unchanged=True))
    assert status == 'POST_CORRECTION_ESD_ESTIMATED_NOT_INDEPENDENTLY_VALIDATED'


@pytest.mark.parametrize('change', [dict(exit_code=1), dict(exit_code=None),
    dict(timed_out=True), dict(outputs_fresh=False), dict(source_dimap_unchanged=False)])
def test_partial_outputs_cannot_be_promoted(change):
    evidence = dict(exit_code=0, timed_out=False, outputs_fresh=True, source_dimap_unchanged=True)
    evidence.update(change)
    assert snap_run_diagnostic_status(evidence).startswith('PARTIAL_')


def test_legacy_zero_exit_without_freshness_is_partial():
    assert snap_run_diagnostic_status(dict(exit_code=0, timed_out=False)).startswith('PARTIAL_')


@pytest.mark.parametrize('change', [dict(exit_code=False), dict(exit_code='0'),
    dict(timed_out='false'), dict(outputs_fresh=1), dict(source_dimap_unchanged='true')])
def test_status_does_not_coerce_strings_or_booleans(change):
    evidence = dict(exit_code=0, timed_out=False, outputs_fresh=True, source_dimap_unchanged=True)
    evidence.update(change)
    with pytest.raises(IntegrityError):
        snap_run_diagnostic_status(evidence)
