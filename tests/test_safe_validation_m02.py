"""Synthetic archive/raster adversarial tests; NOT real Sentinel-1 pixels."""
import io
import json
import zipfile
from pathlib import Path
import pytest
from insar_monitor.download_config import DownloadSettings
from insar_monitor.safe_validation import (validate_safe, validate_multiburst_safe,
    validate_multiburst_pair, extract_and_validate, safe_member)
from insar_monitor.transfer import IntegrityError
from m02_helpers import scene, safe_files, safe_zip, write_safe, refresh_manifest


def cfg():return DownloadSettings(reserve_free_bytes=0,max_unpacked_bytes=1024**2)


def multi_fixture(tmp_path, day='2020-01-01', absolute_orbit=30000, platform='Sentinel-1A'):
    import numpy as np
    import tifffile
    from datetime import datetime, timezone
    first=scene()
    first_date=day.replace('-','')
    first=first.model_copy(update={
        'granule_id':first.granule_id.replace('20200101',first_date),
        'acquired_at':datetime.fromisoformat(f'{day}T01:01:01.500000+00:00'),
        'absolute_orbit':absolute_orbit,
        'platform':platform,
    })
    second=first.model_copy(update={
        'granule_id':first.granule_id.replace('123456','123457').replace('010101','010104'),
        'full_burst_id':'045_123457_IW2', 'burst_index':3,
        'acquired_at':datetime.fromisoformat(f'{day}T01:01:04.500000+00:00'),
    })
    files=safe_files()
    from xml.etree import ElementTree as ET
    annotation=ET.fromstring(files['annotation/synthetic.xml'])
    annotation.find('adsHeader/missionId').text='S1'+platform[-1]
    for node in annotation.iter():
        if node.text and '2020-01-01' in node.text:
            node.text=node.text.replace('2020-01-01',day)
    annotation.find('adsHeader/absoluteOrbitNumber').text=str(absolute_orbit)
    annotation.find('imageAnnotation/imageInformation/numberOfLines').text='12'
    annotation.find('adsHeader/stopTime').text=f'{day}T01:01:05.250000'
    burst_list=annotation.find('swathTiming/burstList')
    burst_list.attrib['count']='2'
    second_burst=ET.fromstring(ET.tostring(burst_list.find('burst')))
    second_burst.find('azimuthTime').text=f'{day}T01:01:04.000000'
    burst_list.append(second_burst)
    files['annotation/synthetic.xml']=ET.tostring(annotation)
    if platform != 'Sentinel-1A':
        files={name:data.replace(b'<missionId>S1A</missionId>',b'<missionId>S1B</missionId>')
               for name,data in files.items()}
    pixels=np.ones((12,8),dtype=np.complex64)*(1+2j)
    out=io.BytesIO();tifffile.imwrite(out,pixels,photometric='minisblack',metadata=None)
    files['measurement/synthetic.tiff']=out.getvalue()
    refresh_manifest(files)
    return write_safe(tmp_path,files),[first,second]


def test_valid_single_burst_iq_tiff_and_annotations(tmp_path):
    report=validate_safe(write_safe(tmp_path),scene(),settings=cfg())
    assert report['status']=='SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED'
    assert report['scientific_readiness']=='NOT_VALIDATED'
    assert report['tiff']['sample_format']==5 and report['tiff']['bits_per_complex_sample']==32
    assert report['tiff']['complex_samples_spot_read']==9
    assert report['manifest_checksums_checked']==4 and report['annotation']['valid_line_count']==5
    assert not report['tiff']['full_raster_decoded']


def test_valid_explicit_two_burst_assembled_safe(tmp_path):
    root,expected=multi_fixture(tmp_path)
    report=validate_multiburst_safe(root,expected,settings=cfg())
    assert report['status']=='MULTI_BURST_SAFE_STRUCTURALLY_VALIDATED'
    assert report['annotation']['burst_count']==2
    assert report['annotation']['height']==12
    assert report['annotation']['burst_overlap_diagnostics']['status']=='COMMON_VALID_SUPPORT_MISSING'
    assert [b['azimuth_start_utc'] for b in report['annotation']['bursts']]==[
        '2020-01-01T01:01:01+00:00','2020-01-01T01:01:04+00:00']
    assert report['tiff']['height']==12 and report['tiff']['complex_samples_spot_read']==18
    assert report['scientific_readiness']=='NOT_VALIDATED'


def safe_with_final_grid_line(tmp_path, line):
    root,expected=multi_fixture(tmp_path/'source')
    files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}
    from xml.etree import ElementTree as ET
    annotation=ET.fromstring(files['annotation/synthetic.xml'])
    annotation.find('geolocationGrid/geolocationGridPointList/geolocationGridPoint/line').text=str(line)
    files['annotation/synthetic.xml']=ET.tostring(annotation)
    refresh_manifest(files)
    return write_safe(tmp_path/'updated',files),expected


def test_multiburst_geolocation_grid_accepts_last_burst_end_boundary(tmp_path):
    root,expected=safe_with_final_grid_line(tmp_path,12)
    report=validate_multiburst_safe(root,expected,settings=cfg())
    assert report['annotation']['height']==12


def test_multiburst_geolocation_grid_rejects_point_beyond_image(tmp_path):
    root,expected=safe_with_final_grid_line(tmp_path,13)
    with pytest.raises(IntegrityError,match='Geolocation grid point lies outside'):
        validate_multiburst_safe(root,expected,settings=cfg())


def test_multiburst_validator_refuses_missing_burst(tmp_path):
    root,expected=multi_fixture(tmp_path)
    files=safe_files()
    files['annotation/synthetic.xml']=files['annotation/synthetic.xml'].replace(b'<burstList count="1">',b'<burstList count="2">')
    refresh_manifest(files)
    broken=write_safe(tmp_path/'broken',files)
    with pytest.raises(IntegrityError,match='burst count'):
        validate_multiburst_safe(broken,expected,settings=cfg())


def test_multiburst_validator_refuses_reversed_expected_order(tmp_path):
    root,expected=multi_fixture(tmp_path)
    with pytest.raises(IntegrityError,match='time/order'):
        validate_multiburst_safe(root,list(reversed(expected)),settings=cfg())


def test_single_burst_entry_point_still_rejects_multi_burst_safe(tmp_path):
    root,expected=multi_fixture(tmp_path)
    with pytest.raises(IntegrityError,match='dimensions'):
        validate_safe(root,expected[0],settings=cfg())


def test_valid_pair_of_assembled_multiburst_safes(tmp_path):
    ref_root,reference=multi_fixture(tmp_path/'reference')
    sec_root,secondary=multi_fixture(tmp_path/'secondary',day='2020-01-13',platform='Sentinel-1B')
    report=validate_multiburst_pair(ref_root,sec_root,reference,secondary,settings=cfg())
    assert report['status']=='MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY'
    assert report['same_ordered_full_burst_ids']==['045_123456_IW2','045_123457_IW2']
    assert report['reference']['status']=='MULTI_BURST_SAFE_STRUCTURALLY_VALIDATED'
    assert report['secondary']['status']=='MULTI_BURST_SAFE_STRUCTURALLY_VALIDATED'
    assert report['reference_platform']=='Sentinel-1A'
    assert report['secondary_platform']=='Sentinel-1B'
    assert report['same_platform'] is False


def test_multiburst_pair_rejects_different_ordered_layout(tmp_path):
    ref_root,reference=multi_fixture(tmp_path/'reference')
    sec_root,secondary=multi_fixture(tmp_path/'secondary',day='2020-01-13')
    secondary[0]=secondary[0].model_copy(update={'full_burst_id':'045_123455_IW2'})
    with pytest.raises(IntegrityError,match='IDs/order'):
        validate_multiburst_pair(ref_root,sec_root,reference,secondary,settings=cfg())


def test_cli_validates_both_safes_against_prepared_pair_plan(tmp_path, monkeypatch):
    import sys
    from insar_monitor.cli import main
    from test_multiburst import two_epoch_two_burst_plan
    plan=two_epoch_two_burst_plan()
    plan_path=tmp_path/'subset.json';plan_path.write_text(json.dumps(plan),encoding='utf-8')
    reference,_=multi_fixture(tmp_path/'reference')
    secondary,_=multi_fixture(tmp_path/'secondary',day='2020-01-13',absolute_orbit=30001)
    report_path=tmp_path/'pair-validation.json'
    monkeypatch.setattr(sys,'argv',[
        'insar-monitor','validate-multiburst-pair',str(reference),str(secondary),str(plan_path),
        '--reference-epoch','0','--secondary-epoch','1','--output',str(report_path),
    ])
    main()
    report=json.loads(report_path.read_text(encoding='utf-8'))
    assert report['status']=='MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY'
    assert report['reference']['annotation']['identity']['absoluteOrbitNumber']=='30000'
    assert report['secondary']['annotation']['identity']['absoluteOrbitNumber']=='30001'


def test_assemble_pair_runs_exact_stack_worker_and_validates_structural_outputs(tmp_path, monkeypatch):
    from insar_monitor import multiburst_runner
    from test_multiburst import two_epoch_two_burst_plan
    from asf_stack_runner_fakes import install_stack_fakes

    plan=two_epoch_two_burst_plan()
    state=install_stack_fakes(monkeypatch,tmp_path)
    out=tmp_path/'assembled-pair'
    report_path=tmp_path/'assembled-report.json'
    settings=cfg().model_copy(update={'cache_dir':tmp_path/'burst-cache'})
    report=multiburst_runner.assemble_multiburst_pair(
        plan,0,0,1,out,report_path,keep_files=True,confirm_download=True,settings=settings)

    assert report['acquisition_status']=='MULTIBURST_PAIR_RECEIVED_AND_STRUCTURALLY_VALIDATED'
    assert report['scientific_readiness']=='NOT_VALIDATED'
    assert len(state['stack_plan_calls'])==1
    worker_plan=state['stack_plan_calls'][0]
    assert [epoch['epoch_index'] for epoch in worker_plan['epochs']]==[0,1]
    assert state['worker_calls']==['epoch-0000','epoch-0001']
    assert report['keep_files_in_output'] is True
    stack_manifest=json.loads((out/'stack-manifest.json').read_text(encoding='utf-8'))
    assert stack_manifest['upstream']['assembly_api']=='burst2safe.burst2stack.burst2stack'
    assert report_path.is_file()


def test_assemble_pair_refuses_existing_output_before_execution(tmp_path, monkeypatch):
    from insar_monitor import multiburst_runner
    from test_multiburst import two_epoch_two_burst_plan

    out=tmp_path/'already-here';out.mkdir()
    monkeypatch.setattr(multiburst_runner.shutil,'which',lambda name:pytest.fail('must not start'))
    with pytest.raises(multiburst_runner.MultiBurstExecutionError,match='already exists'):
        multiburst_runner.assemble_multiburst_pair(
            two_epoch_two_burst_plan(),0,0,1,out,tmp_path/'report.json',
            confirm_download=True,settings=cfg())
    assert not (tmp_path/'report.json').exists()


def test_burst2safe_subprocess_is_shell_free_and_retains_bounded_logs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from insar_monitor import multiburst_runner

    captured={}
    class Process:
        codes=iter([None,0])
        def poll(self): return next(self.codes)
        def terminate(self): raise AssertionError('successful command should not be terminated')
        def wait(self,timeout=None): return 0
        def kill(self): raise AssertionError('successful command should not be killed')

    def fake_popen(argv, **kwargs):
        captured.update(kwargs)
        return Process()

    monkeypatch.setattr(multiburst_runner.subprocess,'Popen',fake_popen)
    monkeypatch.setattr(multiburst_runner.time,'sleep',lambda seconds:None)
    monkeypatch.setattr(multiburst_runner.shutil,'disk_usage',lambda path:SimpleNamespace(free=10**9))
    result=multiburst_runner._run_burst2safe(
        ['burst2safe','--output-dir',str(tmp_path/'safe'),'S1_123456_IW2_20200101T010101_VV_ABCD-BURST'],
        tmp_path,cfg(),multiburst_runner.time.monotonic()+10)

    assert result['exit_code']==0
    assert captured['shell'] is False
    assert captured['stdin'] is multiburst_runner.subprocess.DEVNULL
    assert Path(captured['stdout'].name).parent == tmp_path
    assert Path(captured['stderr'].name).parent == tmp_path
    assert result['stdout_sha256'] == result['stderr_sha256']
    assert result['stdout_log'].endswith('.stdout.log')


def test_burst2safe_subprocess_stops_at_output_size_limit(tmp_path, monkeypatch):
    from insar_monitor import multiburst_runner

    (tmp_path/'oversize').write_bytes(b'x'*2048)
    class Process:
        stopped=False
        def poll(self): return None if not self.stopped else -15
        def terminate(self): self.stopped=True
        def wait(self,timeout=None): return -15
        def kill(self): self.stopped=True

    process=Process()
    monkeypatch.setattr(multiburst_runner.subprocess,'Popen',lambda *args,**kwargs:process)
    small=cfg().model_copy(update={'max_unpacked_bytes':1024})
    with pytest.raises(multiburst_runner.MultiBurstExecutionError,match='exceeded max_unpacked_bytes'):
        multiburst_runner._run_burst2safe(
            ['burst2safe'],tmp_path,small,multiburst_runner.time.monotonic()+10)
    assert process.stopped


def test_extract_verified_safe(tmp_path,monkeypatch):
    import insar_monitor.safe_validation as validation
    checked=[]
    check_disk=validation.check_disk
    def record_disk_check(path,required,reserve):
        checked.append(Path(path))
        return check_disk(path,required,reserve)
    monkeypatch.setattr(validation,'check_disk',record_disk_check)
    archive=tmp_path/'x.zip';archive.write_bytes(safe_zip())
    result=extract_and_validate(archive,tmp_path/'out',scene(),cfg())
    assert Path(result['safe_path']).is_dir() and archive.exists()
    assert checked and set(checked)=={tmp_path}
    assert not list(tmp_path.glob('b-*'))
    with pytest.raises(IntegrityError,match='already exists'):extract_and_validate(archive,tmp_path/'out',scene(),cfg())


def test_extract_rejects_windows_path_overflow_before_publishing(tmp_path,monkeypatch):
    import insar_monitor.safe_validation as validation
    archive=tmp_path/'a.zip';archive.write_bytes(safe_zip())
    monkeypatch.setattr(validation,'_windows_max_path_chars',lambda:1)
    with pytest.raises(IntegrityError,match='shorter output folder'):
        extract_and_validate(archive,tmp_path/'out',scene(),cfg())
    assert not (tmp_path/'out').exists()
    assert not list(tmp_path.glob('b-*'))


def test_path_guard_checks_published_safe_paths_too(tmp_path,monkeypatch):
    import insar_monitor.safe_validation as validation
    rel=safe_member('SYNTHETIC_TEST_ONLY.SAFE/measurement/sample.tiff')
    staging=tmp_path/'b-1234567890abcdef'
    output=tmp_path/('published-'+'x'*24)
    staging_limit=len(str(staging/str(rel)))+1
    monkeypatch.setattr(validation,'_windows_max_path_chars',lambda:staging_limit)
    with pytest.raises(IntegrityError,match='shorter output folder'):
        validation._check_extraction_path_lengths(staging,[rel],output)


@pytest.mark.parametrize('path',['../evil','/absolute','a/../../evil','C:/x','a\\evil','a//evil','a/./evil','a/COM1','a/file.','a/file '])
def test_path_traversal_windows_names_and_ambiguities(path):
    with pytest.raises(IntegrityError):safe_member(path)


def test_traversal_archive_cannot_escape(tmp_path):
    archive=tmp_path/'a.zip';archive.write_bytes(safe_zip(extra={'../../escaped':b'bad'}))
    with pytest.raises(IntegrityError):extract_and_validate(archive,tmp_path/'out',scene(),cfg())
    assert not (tmp_path/'escaped').exists() and not (tmp_path/'out').exists()
    assert not list(tmp_path.glob('b-*'))


def test_zip_symlink_refused(tmp_path):
    archive=tmp_path/'a.zip'
    info=zipfile.ZipInfo('SYNTHETIC_TEST_ONLY.SAFE/link');info.create_system=3;info.external_attr=0o120777<<16
    archive.write_bytes(safe_zip())
    with zipfile.ZipFile(archive,'a') as z:z.writestr(info,'/etc/passwd')
    with pytest.raises(IntegrityError,match='symlink'):extract_and_validate(archive,tmp_path/'out',scene(),cfg())


def test_zip_bomb_size_bound(tmp_path):
    archive=tmp_path/'a.zip';archive.write_bytes(safe_zip(extra={'SYNTHETIC_TEST_ONLY.SAFE/big':b'0'*(1024**2+1)}))
    with pytest.raises(IntegrityError,match='uncompressed'):extract_and_validate(archive,tmp_path/'out',scene(),cfg())


def test_case_colliding_member(tmp_path):
    archive=tmp_path/'a.zip';archive.write_bytes(safe_zip(extra={'SYNTHETIC_TEST_ONLY.SAFE/MANIFEST.SAFE':b'x'}))
    with pytest.raises(IntegrityError,match='colliding'):extract_and_validate(archive,tmp_path/'out',scene(),cfg())


def test_entity_xml_never_resolved(tmp_path):
    files=safe_files();files['annotation/synthetic.xml']=b'<!DOCTYPE product [<!ENTITY x SYSTEM "file:///etc/passwd">]><product>&x;</product>'
    refresh_manifest(files)
    with pytest.raises(IntegrityError,match='unsafe XML'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_checksum_mismatch_refused(tmp_path):
    files=safe_files();files['measurement/synthetic.tiff']+=b'bad'
    with pytest.raises(IntegrityError,match='size mismatch'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_manifest_external_reference_never_fetched(tmp_path):
    files=safe_files();files['manifest.safe']=files['manifest.safe'].replace(b'./measurement/synthetic.tiff',b'https://evil.example/x')
    with pytest.raises(IntegrityError,match='External'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_manifest_repeated_current_directory_prefix_is_normalized(tmp_path):
    files=safe_files();files['manifest.safe']=files['manifest.safe'].replace(
        b'./measurement/synthetic.tiff',b'././measurement/synthetic.tiff')
    result = validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())
    assert result['status']=='SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED'
    assert result['scientific_readiness']=='NOT_VALIDATED'


@pytest.mark.parametrize('old,new,match',[
 (b'<productType>SLC</productType>',b'<productType>GRD</productType>','Not IW SLC'),
 (b'<missionId>S1A</missionId>',b'<missionId>S1B</missionId>','identity'),
 (b'<numberOfSamples>8</numberOfSamples>',b'<numberOfSamples>9</numberOfSamples>','dimensions'),
 (b'<burstList count="1">',b'<burstList count="2">','exactly one'),
 (b'0 0 -1 1 1 0',b'0 0 -1 1 1','vector count'),
 (b'0 0 -1 1 1 0',b'0 0 -1 99 1 0','bounds'),
 (b'<azimuthTimeInterval>0.25</azimuthTimeInterval>',b'<azimuthTimeInterval>nan</azimuthTimeInterval>','Non-finite'),
 (b'<latitude>45</latitude>',b'<latitude>100</latitude>','geographic'),
])
def test_bad_annotations_fail(tmp_path,old,new,match):
    files=safe_files();files['annotation/synthetic.xml']=files['annotation/synthetic.xml'].replace(old,new)
    refresh_manifest(files)
    with pytest.raises(IntegrityError,match=match):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_relative_orbit_mismatch(tmp_path):
    files=safe_files();files['manifest.safe']=files['manifest.safe'].replace(b'>45<',b'>46<')
    with pytest.raises(IntegrityError,match='relative orbit'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_truncated_tiff_not_passing_on_presence_of_manifest(tmp_path):
    files=safe_files();files['measurement/synthetic.tiff']=files['measurement/synthetic.tiff'][:-10];refresh_manifest(files)
    with pytest.raises(IntegrityError,match='Truncated'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_detected_tiff_cannot_pass_for_complex(tmp_path):
    import struct
    files=safe_files();b=bytearray(files['measurement/synthetic.tiff'])
    # Last IFD tag is SampleFormat=5; replace with unsigned integer=1.
    struct.pack_into('<I',b,8+2+9*12+8,1)
    files['measurement/synthetic.tiff']=bytes(b);refresh_manifest(files)
    with pytest.raises(IntegrityError,match='complex I/Q'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_local_safe_symlink_refused(tmp_path):
    root=write_safe(tmp_path)
    target=tmp_path/'outside.txt';target.write_text('TEST ONLY')
    try:
        (root/'unsafe').symlink_to(target)
    except OSError as exc:
        if getattr(exc, 'winerror', None) == 1314:
            pytest.skip('Windows account lacks permission to create real symlinks')
        raise
    with pytest.raises(IntegrityError,match='Symlinks'):validate_safe(root,scene(),settings=cfg())


def test_local_safe_symlink_guard_without_os_privilege(tmp_path, monkeypatch):
    root=write_safe(tmp_path)
    unsafe=root/'unsafe';unsafe.write_text('TEST ONLY')
    original=Path.is_symlink
    monkeypatch.setattr(Path, 'is_symlink', lambda p: p == unsafe or original(p))
    with pytest.raises(IntegrityError,match='Symlinks'):
        validate_safe(root,scene(),settings=cfg())


@pytest.mark.parametrize('missing', ['measurement/synthetic.tiff', 'annotation/synthetic.xml',
                                     'annotation/calibration/calibration-synthetic.xml'])
def test_unreferenced_safe_file_still_refused(tmp_path, missing):
    from xml.etree import ElementTree as ET
    files=safe_files()
    manifest=ET.fromstring(files['manifest.safe'])
    for parent in manifest.iter():
        for obj in list(parent):
            location=obj.find('byteStream/fileLocation')
            if location is not None and location.attrib['href'].removeprefix('./') == missing:
                parent.remove(obj)
    files['manifest.safe']=ET.tostring(manifest)
    with pytest.raises(IntegrityError,match='not referenced|Missing manifest reference'):
        validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())


def test_complex_float_and_nonfinite_sample(tmp_path):
    import numpy as np
    import tifffile
    b=io.BytesIO();pixels=np.ones((6,8),dtype=np.complex64)*(1+2j)
    tifffile.imwrite(b,pixels,photometric='minisblack',metadata=None)
    files=safe_files();files['measurement/synthetic.tiff']=b.getvalue();refresh_manifest(files)
    good=validate_safe(write_safe(tmp_path/'good',files),scene(),settings=cfg())
    assert good['tiff']['sample_format']==6
    pixels[0,0]=np.nan+1j
    b=io.BytesIO();tifffile.imwrite(b,pixels,photometric='minisblack',metadata=None)
    files['measurement/synthetic.tiff']=b.getvalue();refresh_manifest(files)
    with pytest.raises(IntegrityError,match='Non-finite complex'):validate_safe(write_safe(tmp_path/'bad',files),scene(),settings=cfg())


def test_crc_error_does_not_publish(tmp_path):
    import struct
    data=bytearray(safe_zip());offset=data.find(b'PK\x01\x02')
    old=struct.unpack_from('<I',data,offset+16)[0];struct.pack_into('<I',data,offset+16,old^1)
    archive=tmp_path/'a.zip';archive.write_bytes(data)
    with pytest.raises(IntegrityError,match='extraction failed'):extract_and_validate(archive,tmp_path/'out',scene(),cfg())
    assert not (tmp_path/'out').exists()
