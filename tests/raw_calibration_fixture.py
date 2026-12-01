"""Explicitly SYNTHETIC, encoded CCSDS calibration data for numerical tests.

The XML has the original AUX_INS/AUX_PP1 element layout. All constants in this
file are artificial test values. It is not a mission auxiliary release.
"""
from pathlib import Path
import xml.etree.ElementTree as E
import math

import numpy as np

from isce2_s1.raw import RawSelection, iter_resolved_pulses
from isce2_s1.raw_calibration import InternalCalibrationConfig
from tests.test_raw_focus_integration import (
    header, serialize, set_bits, synthetic_stream, independent_chirp_parameters,
    FREF, GPS_EPOCH, ORIGIN, FC, inertial_delay,
)


def _put(parent,name,value,**attributes):
    e=E.SubElement(parent,name,{k:str(v) for k,v in attributes.items()})
    e.text=str(value)
    return e


def write_auxiliary(directory, *, waveform=(0x8000|400,1250,800), fs=4*FREF*3/26,
                    replica_source='Extracted', pg_reference=1., cross_pol=False,
                    transmit='V', swst_bias=0., thresholds=None, preprocessing_flags=None,
                    receiver_trend=(0.,0.,0.,0.,0.,1.,0.,0.),
                    receiver_overshoot=(0.,0.,0.,0.,0.), platform='S1A',
                    azimuth_time_bias=0.):
    root=E.Element('auxiliaryInstrument')
    rate,start,duration=independent_chirp_parameters(*waveform)
    # Chirp phase f0*t + .5*k*t² rewritten on the centred AUX polynomial axis.
    phi=[start*duration/2+rate*duration**2/8,start+rate*duration/2,rate/2,0.]
    for name,value in [('radarFrequency',FC),('deltaTGuard1',4/fs),('deltaTSuppr',0.),('deltaTXLatch',1.439e-6)]:
        _put(root,name,value)
    swaths=E.SubElement(root,'swathParamsList',count='1')
    sw=E.SubElement(swaths,'swathParams');_put(sw,'swath','IW1')
    polarizations=[transmit*2]+([transmit+('H' if transmit=='V' else 'V')] if cross_pol else [])
    rx_channels=sorted({p[1] for p in polarizations})
    rv=E.SubElement(sw,'rxVariationCorrectionParamsList',count=str(len(rx_channels)))
    for rx in rx_channels:
        r=E.SubElement(rv,'rxVariationCorrectionParams');_put(r,'rxPolarisation',rx)
        _put(r,'gainTrendCoefficients',' '.join(map(str,receiver_trend)),count=len(receiver_trend))
        _put(r,'gainOvershootCoefficients',' '.join(map(str,receiver_overshoot)),count=len(receiver_overshoot))
    pulse=E.SubElement(sw,'pulseParamsList',count=str(len(polarizations)))
    for pol in polarizations:
        p=E.SubElement(pulse,'pulseParams');_put(p,'polarisation',pol)
        _put(p,'amplitudeCoefficients','1 0 0 0',count=4)
        _put(p,'phaseCoefficients',' '.join(map(str,phi)),count=4)
        _put(p,'nominalTxPulseLength',0)
    channels=E.SubElement(root,'internalCalibrationParamsList',count=str(len(polarizations)))
    for pol in polarizations:
        c=E.SubElement(channels,'internalCalibrationParams');_put(c,'swath','IW1');_put(c,'polarisation',pol)
        for name,value in [('timeDelay',0),('swstBias',swst_bias),('azimuthTimeBias',azimuth_time_bias),('noise',0)]:_put(c,name,value)
        for name,value in [('nominalGain',1),('extractedGain',1),('pgReference',pg_reference)]:
            z=E.SubElement(c,name);_put(z,'re',complex(value).real);_put(z,'im',complex(value).imag)
        model=E.SubElement(c,'pgProductModel');_put(model,'pgModelInterval',1000)
        _put(model,'values','1 0 1 0',count=2)
        for kind,count in [('replica',4),('pg',2)]:
            signals= (['TxCal','RxCal','EpdnCal'] + (['TxCalIso'] if transmit=='H' else [])
                      if platform in {'S1C','S1D'} else
                      ['TxCal','RxCal','EpdnCal','TaCal','ApdnCal']+(['TxHCalIso'] if transmit=='H' else []))
            listing=E.SubElement(c,kind+'PccParamsList',count=str(len(signals)))
            for signal in signals:
                p=E.SubElement(listing,'pccParams');_put(p,'signal',signal)
                if platform in {'S1C','S1D'} and kind=='pg':
                    # 2025 S1C/D calibration plan, §9.2.1: the Tx block
                    # contains 12 TxCal followed by 8 TxCalIso packets.
                    if transmit=='H' and signal=='TxCal':
                        order=[12];method='Isolation Subtraction'
                    elif transmit=='H' and signal=='TxCalIso':
                        order=[8];method='Isolation Subtraction'
                    elif transmit=='V' and signal=='TxCal':
                        order=[12,11];method='PCC2'
                    elif signal in {'RxCal','EpdnCal'}:
                        order=[20,19];method='PCC2'
                    else:
                        order=[count,count-1];method='PCC2'
                elif transmit=='H' and signal in {'TxCal','TxHCalIso','TxCalIso'}:
                    order=[count];method='Isolation Subtraction'
                else:
                    order=[count,count-1];method='Average' if signal=='ApdnCal' else 'PCC2'
                _put(p,'order',' '.join(map(str,order)),count=len(order));_put(p,'method',method)
    timelines=E.SubElement(root,'timelineList',count='1');timeline=E.SubElement(timelines,'timeline')
    _put(timeline,'eccNumber',8);_put(timeline,'mode','IW')
    mapping=E.SubElement(timeline,'swathMapList',count='2')
    for number in (1,2):
        m=E.SubElement(mapping,'swathMap');_put(m,'swathNumber',number);_put(m,'swath','IW1')
    sequences=E.SubElement(timeline,'sequenceList',count='2')
    for index in range(2):
        seq=E.SubElement(sequences,'sequence');_put(seq,'name','SYNTHETIC test sequence');_put(seq,'repeat','true' if index else 'false')
        specs=[('Echo','Image',64)] if index else []
        for band,count in [('Image',4),('Full',2)]:
            specs += [(signal,band,(12 if signal=='TxCal' else 8 if signal=='TxCalIso' else 20)
                      if platform in {'S1C','S1D'} and band=='Full' else count) for signal in
                (['TxCal','RxCal','EpdnCal']+(['TxCalIso'] if transmit=='H' else []) if platform in {'S1C','S1D'}
                 else ['TxCal','RxCal','EpdnCal','TaCal','ApdnCal']+(['TxHCalIso'] if transmit=='H' else []))]
        listing=E.SubElement(seq,'ispList',count=str(len(specs)))
        for signal,band,count in specs:
            isp=E.SubElement(listing,'isp');_put(isp,'swath','IW1');_put(isp,'signal',signal);_put(isp,'bandwidth',band);_put(isp,'numPri',count)
    directory=Path(directory);directory.mkdir(exist_ok=True)
    ins=directory/'SYNTHETIC-aux-ins.xml';E.ElementTree(root).write(ins,encoding='utf-8',xml_declaration=True)
    root=E.Element('l1AuxiliaryProcessorParameters')
    listing=E.SubElement(root,'productList',count='1');product=E.SubElement(listing,'product')
    _put(product,'productId','IW_SLC__1')
    common=E.SubElement(product,'commonProcParams')
    flags={'correctIQBiasFlag':False,'correctIQGainImbalanceFlag':False,
        'correctIQOrthogonalityFlag':False,'correctRxVariationFlag':False}
    flags.update(preprocessing_flags or {})
    for name,value in flags.items():_put(common,name,str(bool(value)).lower())
    pre=E.SubElement(product,'preProcParams')
    for name,value in [('inputMeanExpected',0),('inputMeanThreshold',9e99),
                       ('inputStdDevExpected',0),('inputStdDevThreshold',9e99)]:_put(pre,name,value)
    _put(pre,'performInternalCalibrationFlag','true');_put(pre,'chirpReplicaSource',replica_source);_put(pre,'pgSource','Extracted')
    t=E.SubElement(pre,'replicaThresholds')
    values={'maxXCorrPulseIrw':20.,'maxXCorrPulsePslr':5.,'maxXCorrPulseIslr':5.,
        'maxPgAmpStdFraction':10.,'maxPgPhaseStdFraction':10.,'maxPgAmpError':100.,
        'maxPgPhaseError':6.28,'maxNumInvalidPgValFraction':1.}
    values.update(thresholds or {})
    for name,value in values.items():_put(t,name,value)
    pp1=directory/'SYNTHETIC-aux-pp1.xml';E.ElementTree(root).write(pp1,encoding='utf-8',xml_declaration=True)
    return ins,pp1


def make_calibration_case(tmp_path, *, cross_pol=False, transmit='V', attenuation_code=0,
                          drift=True, replica_source='Extracted', measured_delay_samples=2.,
                          platform='S1A', azimuth_time_bias=0.):
    """Encoded synthetic calibration pulses and actual packet decoding.

    S1A/B uses five RF paths. S1C/D follows the published 20-packet
    block layout: 12 TxCal + 8 TxCalIso, 20 RxCal, 20 EPDNCal.
    Both have bracketing PG cycles and a synthetic image reference.
    """
    case=synthetic_stream(tmp_path)
    fs=4*FREF*3/26
    waveform=(0x8000|400,1250,800)
    rate,start,duration=independent_chirp_parameters(*waveform)
    n=math.ceil(fs*duration);samples=512
    t=np.arange(n)/fs
    chirp=np.exp(2j*np.pi*(start*t+.5*rate*t*t))
    delay=4+measured_delay_samples
    padded=np.zeros(samples,dtype=complex);padded[:n]=60*chirp
    base=np.fft.ifft(np.fft.fft(padded)*np.exp(-2j*np.pi*np.fft.fftfreq(samples)*delay))
    co_channel=0 if transmit=='V' else 1
    target_channel=1-co_channel if cross_pol else co_channel
    pol_code=(7 if cross_pol else 6) if transmit=='V' else (3 if cross_pol else 1)
    signals=([('TxCal',8),('RxCal',9),('EpdnCal',10)]+([('TxCalIso',11)] if transmit=='H' else [])
             if platform in {'S1C','S1D'} else
             [('TxCal',8),('RxCal',9),('EpdnCal',10),('TaCal',11),('ApdnCal',12)]+([('TxHCalIso',15)] if transmit=='H' else []))
    stream=[];packet_index=0;pri_count=10000
    # Constant initial phase is removed by the extracted image reference.
    first_gain=1.+0j
    last_gain=1.15*np.exp(.18j) if drift else first_gain
    pg_times=[]
    for band,begin,gain in [('Image',ORIGIN-.30,first_gain),('Full',ORIGIN-.20,first_gain),('Full',ORIGIN+.12,last_gain)]:
        count=4 if band=='Image' else 2
        times=[]
        for signal,number in signals:
            sequence_count=(12 if signal=='TxCal' else 8 if signal=='TxCalIso' else 20) \
                if platform in {'S1C','S1D'} and band=='Full' else count
            for position in range(1,sequence_count+1):
                utc=begin+(pri_count%10000)*.001
                # Start each block with its own monotonically increasing PRI.
                for channel in ([co_channel,target_channel] if cross_pol and signal=='RxCal' else [co_channel]):
                    head,tag=header(packet_index,utc-GPS_EPOCH+18.,pri_count=pri_count,
                        pri_code=37535,swst_code=0,rank=0,signal=number,count=samples,
                        ramp_code=waveform[0],start_code=waveform[1],duration_code=waveform[2])
                    set_bits(head,59*8,1,1);set_bits(head,59*8+1,3,pol_code)
                    set_bits(head,60*8,1,1);set_bits(head,60*8+1,3,number-8)
                    set_bits(head,62*8,2,1 if band=='Image' else 0)
                    set_bits(head,21*8+4,4,channel)
                    waveform_samples=base*gain if signal=='TxCal' else base
                    leakage=3.+2j
                    if transmit=='H' and signal=='TxCal':
                        values=waveform_samples+leakage
                    elif signal in {'TxHCalIso','TxCalIso'}:
                        values=np.full(samples,leakage,dtype=complex)
                    elif signal=='ApdnCal':
                        values=waveform_samples
                    else:
                        values=(1 if position%2==0 else -1)*waveform_samples+leakage
                    stream.append(serialize(head,values));packet_index+=1;times.append(tag)
                pri_count+=1
        if band=='Full':pg_times.append((min(times)+max(times))/2)
    cal_path=Path(tmp_path)/'SYNTHETIC_internal_calibration.dat';cal_path.write_bytes(b''.join(stream))
    # Re-encode physical echoes with this measured instrument delay and the
    # drift field implied by the two calibration measurements.
    new_echo=[]
    old=case['packet_bytes']
    selected=len(old)-case['rank']
    gains=[]
    correction_values=np.array([1.,1/last_gain])
    for i,data in enumerate(old):
        head=bytearray(data[:68]);set_bits(head,59*8+1,3,pol_code);set_bits(head,21*8+4,4,target_channel)
        if i<case['rank']:
            new_echo.append(bytes(head)+data[68:]);continue
        k=i-case['rank'];tx_time=case['expected_times'][k]
        receive_time=GPS_EPOCH+int.from_bytes(head[6:10],'big')+(int.from_bytes(head[10:12],'big')+.5)/65536-18.
        f=(receive_time-pg_times[0])/(pg_times[1]-pg_times[0])
        correction=correction_values[0]+f*(correction_values[1]-correction_values[0])
        gain=1/correction
        set_bits(head,41*8,8,attenuation_code)
        gain*=10**(-.5*attenuation_code/20)
        gains.append(gain)
        # Use independent physical point geometry already used by the RAW
        # fixture, not the focuser's calibration or propagation routines.
        from tests.test_raw_focus_integration import POINT
        propagation=inertial_delay(POINT,tx_time)
        fast=case['expected_delays'][k]+np.arange(1024)/fs-propagation-measured_delay_samples/fs
        valid=(fast>=0)&(fast<duration)
        values=np.zeros(1024,dtype=complex)
        values[valid]=gain*case['amplitude']*np.exp(-2j*np.pi*FC*propagation)*np.exp(2j*np.pi*(start*fast[valid]+.5*rate*fast[valid]**2))
        new_echo.append(serialize(head,values))
    case['path'].write_bytes(b''.join(new_echo));case['packet_bytes']=new_echo
    # With identical paths in the first PG cycle, the reference correlation
    # is its measured energy. This independently encoded integer waveform is
    # the actual reference delivered to the decoder, not an oracle generated
    # by the implementation under test.
    reference=np.rint(base.real)+1j*np.rint(base.imag)
    pg_reference=float(np.vdot(reference,reference).real)
    ins,pp1=write_auxiliary(Path(tmp_path)/'auxiliary',waveform=waveform,fs=fs,
        replica_source=replica_source,pg_reference=pg_reference,cross_pol=cross_pol,transmit=transmit,
        platform=platform,azimuth_time_bias=azimuth_time_bias)
    config=InternalCalibrationConfig(ins,pp1,'IW_SLC__1',ORIGIN-100.,maximum_sequence_seconds=2.,
        maximum_interpolation_gap_seconds=2.,maximum_internal_delay_seconds=10e-6,
        maximum_fit_phase_residual_rad=.2,maximum_fit_amplitude_fraction=.2)
    pulses=list(iter_resolved_pulses(case['path'],platform=platform,selection=RawSelection(swath_number=2),
        instrument_latch_to_tx_seconds=1.439e-6))
    return {'case':case,'raw_paths':[case['path'],cal_path],'config':config,'pulses':pulses,
            'fs':fs,'expected_gain':np.asarray(gains),'delay_seconds':measured_delay_samples/fs,
            'calibration_path':cal_path,'calibration_packets':stream,'platform':platform}
