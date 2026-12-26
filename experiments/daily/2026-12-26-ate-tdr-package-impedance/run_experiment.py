"""Replay a frozen TDR comparison and cross-check it with a separate echo series."""
import argparse
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
from uuid import uuid4

import numpy as np

BUNDLE = Path(__file__).resolve().parent
sys.path.insert(0,str(BUNDLE/'source_snapshot'))
from fab_lab.ate import LANES, VELOCITY, simulate


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, data):
    raw = (json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
    path.write_bytes(gzip.compress(raw,mtime=0) if path.suffix=='.gz' else raw)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=BUNDLE)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    data=out/'data'
    data.mkdir(exist_ok=False)
    plan=json.loads((BUNDLE/'plan.json').read_text(encoding='utf-8'))
    environment={name:importlib.metadata.version(name) for name in plan['versions']}
    execution=dict(execution_id=uuid4().hex,server_job_id=None,id_kind='Generated direct-execution ID',
        started_at_utc=now(),scheduled_at_kst=plan['scheduled_at_kst'],plan_sha256=sha(BUNDLE/'plan.json'),
        versions={**environment,'python':platform.python_version(),'platform':platform.platform()},
        historical_results_reused=False,runs={},state='RUNNING')
    dump(out/'execution.json',execution)
    checks={}

    def check(name,passed):
        checks[name]='PASS' if bool(passed) else 'FAIL'
        if not passed:
            raise AssertionError(name)

    try:
        check('source_hashes',all(sha(BUNDLE/'source_snapshot'/rel)==digest for rel,digest in plan['source_sha256'].items()))
        check('environment',environment==plan['versions'])
        a,b=plan['cases'].values()
        check('only_package_impedance_changed',[key for key in a if a[key]!=b[key]]==['package_z'])
        check('fixed_termination',a['load_ohm']==b['load_ohm']==plan['fixture']['termination_ohm'])
        dt=plan['numerics']['dt_ns']
        sample_count=plan['numerics']['samples']
        fixture=plan['fixture']
        check('fixture_declared_dimensions',list(LANES['DQ0'])==fixture['length_mm'] and VELOCITY==fixture['velocity_mm_ns'])
        d1,d2=[round(mm/fixture['velocity_mm_ns']/dt) for mm in fixture['length_mm']]
        junction_tick,end_tick=2*d1,2*(d1+d2)
        times=np.arange(sample_count)*dt
        z1=fixture['board_impedance_ohm']
        reference=fixture['source_resistance_ohm']
        check('source_matched_to_first_line',reference==z1 and fixture['incident_step_v']==fixture['source_step_v']/2)
        results={}
        summary={}
        rows=[]
        for case,request in plan['cases'].items():
            z2=request['package_z']
            gj=(z2-z1)/(z2+z1)
            started=now()
            run=simulate(request)
            finished=now()
            raw=data/f'{case}.json.gz'
            dump(raw,run)
            execution['runs'][case]=dict(started_at_utc=started,finished_at_utc=finished,
                 config_sha256=hashlib.sha256(json.dumps(run['config'],sort_keys=True).encode()).hexdigest(),raw_sha256=sha(raw))
            check(case+'_exact_replay',simulate(request)==run)
            check(case+'_normalized_input',run['config']==request)
            check(case+'_axis',run['x_unit']=='ns' and run['y_unit']=='Ω' and np.array_equal(run['x'],times))
            check(case+'_reported_events',run['reading']['첫 접합 왕복 (ns)']==times[junction_tick]
                  and run['reading']['종단 왕복 (ns)']==times[end_tick])
            z=np.array(run['traces'][0])
            rho=(z-reference)/(z+reference)
            gl=(request['load_ohm']-z2)/(request['load_ohm']+z2)
            # The matched source absorbs returns. After transmission through the junction,
            # each further package round trip multiplies the echo by -gj*gl.
            analytic=np.zeros(sample_count)
            analytic[junction_tick:]+=gj
            amplitude=(1-gj*gj)*gl
            for tick in range(end_tick,sample_count,2*d2):
                analytic[tick:]+=amplitude
                amplitude*=-gj*gl
            check(case+'_finite_and_passive',np.isfinite(z).all() and np.all(np.abs(rho)<1))
            check(case+'_independent_echo_series',np.allclose(rho,analytic,rtol=0,atol=2e-14))
            check(case+'_last_sample_matches_dc_load',abs(z[-1]-request['load_ohm'])<1e-9)
            results[case]=z
            check(case+'_junction_plateau_matches_package_z',np.allclose(z[junction_tick:end_tick],z2,atol=1e-11,rtol=0))
            summary[case]=dict(package_ohm=z2,junction_rho=float(rho[junction_tick]),load_ohm=request['load_ohm'],local_load_gamma=gl,initial_ohm=float(z[0]),
               junction_round_trip_ns=float(times[junction_tick]),junction_ohm=float(z[junction_tick]),
               load_round_trip_ns=float(times[end_tick]),before_first_end_echo_ohm=float(z[end_tick-1]),
               first_end_echo_ohm=float(z[end_tick]),first_end_echo_delta_rho=float(rho[end_tick]-rho[end_tick-1]),
               last_sample_ohm=float(z[-1]),max_abs_rho_error=float(np.max(np.abs(rho-analytic))))
            rows.extend(dict(case=case,package_ohm=z2,load_ohm=request['load_ohm'],time_ns=t,
                 apparent_ohm=value,rho=reflection,analytic_rho=reference_rho)
                 for t,value,reflection,reference_rho in zip(times,z,rho,analytic))
        check('flat_50_ohm_control',np.allclose(simulate({**a,'package_z':50})['traces'][0],50,rtol=0,atol=1e-12))
        alternate=simulate({**a,'seed':43})
        check('seed_invariance',alternate['x']==times.tolist() and alternate['traces']==[results['A'].tolist()])
        differences=np.flatnonzero(np.abs(results['B']-results['A'])>1e-9)
        check('no_difference_before_first_junction_return',np.array_equal(results['B'][:junction_tick],results['A'][:junction_tick])
              and len(differences)>0 and differences[0]==junction_tick)
        check('both_first_termination_echoes_negative',all(summary[case]['first_end_echo_delta_rho']<0 for case in ('A','B')))
        summary['comparison']=dict(first_difference_ns=float(times[differences[0]]),
            gap_in_apparent_ohm_at_first_junction=float(results['B'][junction_tick]-results['A'][junction_tick]),
            gap_in_apparent_ohm_at_first_end_echo=float(results['B'][end_tick]-results['A'][end_tick]),
            last_sample_difference_ohm=float(results['B'][-1]-results['A'][-1]))
        with (data/'traces.csv').open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        dump(data/'summary.json',summary)
        checks.update(physical_calibration='NOT_RUN',sample_spacing_sensitivity='NOT_RUN',
                      extracted_channel='NOT_MODELED',instrument_bandwidth='NOT_MODELED')
        dump(data/'validation.json',checks)
        execution.update(state='COMPLETE',finished_at_utc=now())
        dump(out/'execution.json',execution)
        print(json.dumps(dict(summary=summary,checks=checks),indent=2,ensure_ascii=False))
    except Exception as error:
        execution.update(state='FAILED',finished_at_utc=now(),error=f'{type(error).__name__}: {error}')
        dump(out/'execution.json',execution)
        dump(data/'validation.json',checks)
        raise


if __name__=='__main__':
    main()
