"""Run validated, fixed-input RF point solves without calling tune/simulate.

Python 3.12 + requirements.txt. Replay: python run_experiment.py --out NEW_DIR
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import csv
import gzip
import hashlib
import importlib.metadata
import json
import math
import platform
import sys
import uuid

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'source_snapshot'))
import numpy as np
from rf_lab.model import E, EPS0, ME, validate, point

def now(): return datetime.now(timezone.utc).isoformat()
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):
    raw=json.dumps(v,indent=2,ensure_ascii=False,allow_nan=False).encode('utf-8')
    p.write_bytes(gzip.compress(raw,mtime=0) if p.suffix=='.gz' else raw)
def csv_file(p,rows):
    with p.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
def flatten(case,result):
    row=dict(case=case)
    for key,value in result.items():
        if isinstance(value,list):
            row[key+'_real']=value[0];row[key+'_imag']=value[1]
        else: row[key]=value
    return row

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,default=HERE)
    out=parser.parse_args().out.resolve();out.mkdir(parents=True,exist_ok=True)
    data=out/'data';data.mkdir(exist_ok=False)
    plan=json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
    for rel,expected in plan['source_sha256'].items(): assert sha(HERE/'source_snapshot'/rel)==expected
    versions={k:importlib.metadata.version(k) for k in plan['versions']};assert versions==plan['versions']
    config=plan['frequency_grid']
    freq=config['center_mhz']+config['offset_step_mhz']*np.arange(config['offset_integer_min'],config['offset_integer_max']+1)
    execution=dict(execution_id=uuid.uuid4().hex,server_job_id=None,
        id_kind='Generated experiment ID; direct point() calls, not a server job ID',
        scheduled_at_kst=plan['scheduled_at_kst'],started_at_utc=now(),plan_sha256=sha(HERE/'plan.json'),
        versions={**versions,'python':platform.python_version(),'platform':platform.platform()},historical_results_reused=False,state='RUNNING',runs={})
    dump(out/'execution.json',execution);checks={}
    def check(name,condition):
        checks[name]='PASS' if bool(condition) else 'FAIL'
        if not condition: raise AssertionError(name)
    try:
        a,b=plan['cases']['A'],plan['cases']['B']
        check('only_effective_bulk_length_changed',[k for k in a if a[k]!=b[k]]==['bulk_mm'])
        check('frequency_grid',len(freq)==201 and np.allclose(np.diff(freq),.05,rtol=0,atol=1e-12) and freq[100]==13.56)
        runs={};summary={};all_rows=[];operating_rows=[];controls={};max_residual=0
        for case,p in plan['cases'].items():
            started=now();p=validate(p)
            check(case+'_frozen_input_file',json.loads((HERE/'inputs'/f'{case}.json').read_bytes())==p)
            band=[point(validate({**p,'frequency_mhz':float(f)})) for f in freq]
            op=point(p)
            check(case+'_operating_point_in_band',op==band[100])
            replay=[point(validate({**p,'frequency_mhz':float(f)})) for f in freq]
            check(case+'_exact_replay',band==replay)
            for r in band:
                values=[v for v in flatten(case,r).values() if isinstance(v,(int,float))]
                check(case+'_finite_values',np.isfinite(values).all())
                check(case+'_passivity',r['z_generator'][0]>0 and 0<=r['reflected_pct']<=100+1e-10 and
                      all(r[k]>=0 for k in ['reflected_w','bulk_w','coil_loss_w','capacitor_loss_w']))
                check(case+'_power_balance',abs(r['power_residual_w'])<1e-8)
                gamma=complex(*r['gamma'])
                check(case+'_amplitude_power_conversion',abs(r['reflected_w']-p['forward_w']*abs(gamma)**2)<1e-9)
                max_residual=max(max_residual,abs(r['power_residual_w']))
                all_rows.append(flatten(case,r))
            diagnostic=min(band,key=lambda r:r['reflected_pct'])
            coil_r=2*math.pi*p['frequency_mhz']*1e6*p['coil_uh']*1e-6/p['coil_q']
            summary[case]=dict(bulk_mm=p['bulk_mm'],operating_point=op,coil_r_ohm_at_operating_point=coil_r,
                sampled_band_minimum=dict(frequency_mhz=diagnostic['frequency_mhz'],reflected_pct=diagnostic['reflected_pct'],
                    s11_db=diagnostic['s11_db'],note='Minimum among 201 predeclared samples; diagnostic only'))
            operating_rows.append(dict(bulk_mm=p['bulk_mm'],coil_r_ohm=coil_r,**flatten(case,op)))
            runs[case]=dict(inputs=p,operating_point=op,frequency_sweep=band)
            dump(data/f'{case}.json.gz',runs[case])
            execution['runs'][case]=dict(started_at_utc=started,finished_at_utc=now(),
                config_sha256=hashlib.sha256(json.dumps(p,sort_keys=True).encode()).hexdigest(),raw_sha256=sha(data/f'{case}.json.gz'),
                frequency_points=len(band),exact_replay=True)
            zero=point(validate({**p,'forward_w':0}));half=point(validate({**p,'forward_w':p['forward_w']/2}));no_line=point(validate({**p,'cable_m':0}))
            powers=['reflected_w','accepted_w','bulk_w','coil_loss_w','capacitor_loss_w']
            check(case+'_zero_power',all(zero[k]==0 for k in powers) and zero['bulk_efficiency_pct'] is None)
            check(case+'_power_scaling',all(np.isclose(half[k],op[k]/2,rtol=1e-12,atol=1e-10) for k in powers) and
                  np.isclose(half['coil_current_rms_a'],op['coil_current_rms_a']/math.sqrt(2),rtol=1e-12))
            check(case+'_lossless_line_invariance',all(np.isclose(no_line[k],op[k],rtol=1e-12,atol=1e-9) for k in powers))
            controls[case]=dict(zero_power=zero,half_power=half,zero_length_feed=no_line)
        length_ratio=b['bulk_mm']/a['bulk_mm']
        pairs=list(zip(runs['A']['frequency_sweep'],runs['B']['frequency_sweep'],strict=True))
        check('bulk_R_L_scale_at_every_frequency',all(
            np.isclose(rb[key],ra[key]*length_ratio,rtol=1e-12,atol=0)
            for ra,rb in pairs for key in ('bulk_r_ohm','bulk_l_nh')))
        check('sheath_C_fixed_at_every_frequency',all(
            rb['sheath_c_pf']==ra['sheath_c_pf'] for ra,rb in pairs))
        for case,run in runs.items():
            p=run['inputs']
            area_m2=p['area_cm2']*1e-4
            density_m3=p['density_1e15_m3']*1e15
            inductance_h=ME*(p['bulk_mm']*1e-3)/(density_m3*E**2*area_m2)
            resistance_ohm=p['collision_1e8_s']*1e8*inductance_h
            check(case+'_absolute_bulk_R_L_from_SI_inputs',all(
                np.isclose(r['bulk_l_nh']*1e-9,inductance_h,rtol=1e-12,atol=0)
                and np.isclose(r['bulk_r_ohm'],resistance_ohm,rtol=1e-12,atol=0) for r in run['frequency_sweep']))
            c_expected=EPS0*(p['area_cm2']*1e-4)/(p['sheath_total_mm']*1e-3)
            check(case+'_capacitance_si_units',all(
                np.isclose(r['sheath_c_pf']*1e-12,c_expected,rtol=1e-12,atol=0)
                for r in run['frequency_sweep']))
            for r in run['frequency_sweep']:
                w=2*math.pi*r['frequency_mhz']*1e6
                z_expected=complex(r['bulk_r_ohm'],w*r['bulk_l_nh']*1e-9-1/(w*c_expected))
                check(case+'_complex_load_from_RLC',abs(complex(*r['z_load'])-z_expected)<1e-10)
                v_expected=abs(complex(*r['load_current']))/(w*c_expected)
                check(case+'_sheath_voltage_from_complex_current',abs(r['sheath_rms_v']-v_expected)<1e-9)
                q=p['capacitor_q']
                x_cs=1/(w*p['cs_pf']*1e-12)
                x_cp=1/(w*p['cp_pf']*1e-12)
                z_cs,z_cp=complex(x_cs/q,-x_cs),complex(x_cp/q,-x_cp)
                x_coil=w*p['coil_uh']*1e-6
                branch=complex(x_coil/p['coil_q'],x_coil)+z_cs+z_expected
                match=(branch*z_cp)/(branch+z_cp)
                check(case+'_independent_match_plane_impedance',abs(complex(*r['z_match'])-match)<1e-9)
                current=complex(*r['load_current'])
                check(case+'_series_cap_voltage_from_complex_current',abs(r['series_cap_rms_v']-abs(current*z_cs))<1e-9)
                parallel_current=current*branch/z_cp
                cap_loss=abs(current)**2*z_cs.real+abs(parallel_current)**2*z_cp.real
                check(case+'_independent_capacitor_losses',abs(r['capacitor_loss_w']-cap_loss)<1e-9)
        for case,run in runs.items():
            p=run['inputs']
            def series_resistance(r):
                return 2*math.pi*r['frequency_mhz']*p['coil_uh']/p['coil_q']
            check(case+'_coil_loss_from_complex_rms_current_and_omega_L_over_Q',all(
                np.isclose(r['coil_loss_w'],abs(complex(*r['load_current']))**2*series_resistance(r),
                           rtol=1e-12,atol=0) for r in run['frequency_sweep']))
            check(case+'_bulk_power_from_current',all(np.isclose(r['bulk_w'],
                abs(complex(*r['load_current']))**2*r['bulk_r_ohm'],rtol=1e-12,atol=0)
                for r in run['frequency_sweep']))
        check('lossless_feed_preserves_reflection_magnitude',all(
            abs(abs(complex(*r['gamma']))-abs(complex(*r['gamma_match'])))<1e-12
            for run in runs.values() for r in run['frequency_sweep']))
        check('snapshot_hashes_unchanged',all(sha(HERE/'source_snapshot'/rel)==v for rel,v in plan['source_sha256'].items()))
        checks.update(max_abs_power_residual_w=max_residual,physical_calibration='NOT_RUN',frequency_grid_refinement='NOT_RUN',
            plasma_self_consistency='NOT_MODELED',component_parasitics_and_temperature='NOT_MODELED',process_outcome='NOT_MODELED')
        csv_file(data/'frequency_sweep.csv',all_rows);csv_file(data/'operating_points.csv',operating_rows)
        dump(data/'summary.json',summary);dump(data/'controls.json',controls);dump(data/'validation.json',checks)
        execution.update(state='COMPLETE',finished_at_utc=now());dump(out/'execution.json',execution)
        print(json.dumps(dict(state=execution['state'],summary=summary,validation=checks),indent=2),flush=True)
    except Exception as exc:
        execution.update(state='FAILED',finished_at_utc=now(),error=f'{type(exc).__name__}: {exc}')
        dump(out/'execution.json',execution);dump(data/'validation.json',checks);raise

if __name__=='__main__': main()
