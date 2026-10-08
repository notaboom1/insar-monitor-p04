"""Explicit SYNTHETIC TEST-ONLY SAFE. No simulated scenes/pixels enter runtime."""
import hashlib
import io
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as E

from insar_monitor.models import Scene
from insar_monitor.planning import canonical_hash

PARENT='S1A_IW_SLC__1SDV_20200101T010050_20200101T010117_030000_037AAA_ABCD'
GRANULE='S1_123456_IW2_20200101T010101_VV_ABCD-BURST'
URL=f'https://sentinel1-burst.asf.alaska.edu/{PARENT}/IW2/VV/2.zip'


def scene():
    return Scene(granule_id=GRANULE,platform='Sentinel-1A',direction='DESCENDING',relative_orbit=45,
        absolute_orbit=30000,polarization='VV',acquired_at='2020-01-01T01:01:01.5Z',
        product_type='BURST',footprint={'type':'Polygon','coordinates':[[[10,45],[11,45],[11,46],[10,46],[10,45]]]},
        full_burst_id='045_123456_IW2',subswath='IW2',parent_slc_id=PARENT,burst_index=2,
        samples_per_burst=8,size_bytes=192,url=URL.removesuffix('.zip')+'.tiff',
        additional_urls=[URL.removesuffix('.zip')+'.xml'])


def plan():
    s=scene()
    p={'schema_version':'0.2','kind':'acquisition_plan_not_deformation','provider':'ASF',
       'subset_status':'PREPARED_METADATA_ONLY','preparation_errors':[], 'full_slc_fallback_allowed':False,
       'stacks':[{'stack_key':s.stack_key,'subswath':s.subswath,'required_full_burst_ids':[s.full_burst_id],
                  'epochs':[{'acquisition_id':s.acquisition_id,'complete_burst_set':True,
                             'missing_full_burst_ids':[],'granule_ids':[s.granule_id]}]}],
       'burst_products':[s.model_dump(mode='json')]}
    return rehash(p)


def rehash(p):
    p.pop('manifest_hash',None);p['manifest_hash']=canonical_hash(p);return p


def complex_int16_tiff(width=8,height=6):
    # Classic, little-endian, uncompressed, single-strip, complex signed int16 TIFF.
    tags=[(256,4,width),(257,4,height),(258,3,32),(259,3,1),(262,3,1),
          (273,4,0),(277,3,1),(278,4,height),(279,4,width*height*4),(339,3,5)]
    offset=8+2+len(tags)*12+4
    result=bytearray(struct.pack('<2sHIH',b'II',42,8,len(tags)))
    for tag,kind,value in tags:
        if tag==273:value=offset
        result.extend(struct.pack('<HHII',tag,kind,1,value))
    result.extend(struct.pack('<I',0))
    for row in range(height):
        for col in range(width):
            result.extend(struct.pack('<hh',row+col+1,3-col))
    return bytes(result)


def safe_files():
    header='''<adsHeader><missionId>S1A</missionId><productType>SLC</productType><polarisation>VV</polarisation>
    <mode>IW</mode><swath>IW2</swath><absoluteOrbitNumber>30000</absoluteOrbitNumber>
    <startTime>2020-01-01T01:01:01.000000</startTime><stopTime>2020-01-01T01:01:02.250000</stopTime></adsHeader>'''
    annotation=f'''<product>{header}<imageAnnotation><imageInformation>
    <numberOfSamples>8</numberOfSamples><numberOfLines>6</numberOfLines>
    <azimuthTimeInterval>0.25</azimuthTimeInterval></imageInformation></imageAnnotation>
    <swathTiming><linesPerBurst>6</linesPerBurst><samplesPerBurst>8</samplesPerBurst><burstList count="1">
    <burst><azimuthTime>2020-01-01T01:01:01.000000</azimuthTime>
    <firstValidSample count="6">0 0 -1 1 1 0</firstValidSample><lastValidSample count="6">7 7 -1 6 7 7</lastValidSample>
    </burst></burstList></swathTiming><geolocationGrid><geolocationGridPointList count="1"><geolocationGridPoint>
    <line>0</line><pixel>0</pixel><latitude>45</latitude><longitude>10</longitude><height>100</height>
    </geolocationGridPoint></geolocationGridPointList></geolocationGrid></product>'''
    files={'measurement/synthetic.tiff':complex_int16_tiff(), 'annotation/synthetic.xml':annotation.encode(),
           'annotation/calibration/calibration-synthetic.xml':f'<calibration>{header}</calibration>'.encode(),
           'annotation/calibration/noise-synthetic.xml':f'<noise>{header}</noise>'.encode()}
    return refresh_manifest(files)


def refresh_manifest(files):
    objects=[]
    for i,(path,data) in enumerate(sorted(files.items())):
        if path=='manifest.safe':continue
        digest=hashlib.md5(data).hexdigest()
        objects.append(f'<dataObject ID="f{i}"><byteStream size="{len(data)}"><fileLocation href="./{path}"/>'
                       f'<checksum checksumName="MD5">{digest}</checksum></byteStream></dataObject>')
    files['manifest.safe']=('''<xfdu:XFDU xmlns:xfdu="urn:ccsds:schema:xfdu:1"><metadataSection><orbit>
    <pass>DESCENDING</pass><relativeOrbitNumber>45</relativeOrbitNumber></orbit></metadataSection>
    <dataObjectSection>'''+''.join(objects)+'</dataObjectSection></xfdu:XFDU>').encode()
    return files


def safe_zip(files=None,extra=None):
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        for name,data in (files or safe_files()).items():z.writestr('SYNTHETIC_TEST_ONLY.SAFE/'+name,data)
        for name,data in (extra or {}).items():z.writestr(name,data)
    return b.getvalue()


def write_safe(tmp_path,files=None):
    root=tmp_path/'SYNTHETIC_TEST_ONLY.SAFE';root.mkdir(parents=True)
    for name,data in (files or safe_files()).items():
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    return root
