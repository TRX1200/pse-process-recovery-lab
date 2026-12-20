"""Run the fixed A/B receiver-strobe plan with the unmodified ATE snapshot."""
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
import uuid

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE/'source_snapshot'))
from fab_lab.ate import LANES, VELOCITY, line_response, simulate


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n', encoding='utf-8',newline='\n')


def csv_file(path, rows):
    with path.open('w',encoding='utf-8',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=HERE)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    data = out/'data'
    data.mkdir(exist_ok=False)
    plan = json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
    checks = {}
    exec_record = dict(execution_id=uuid.uuid4().hex,server_job_id=None,
        id_kind='Generated experiment ID from direct ATE function invocation',
        started_at_utc=now(),scheduled_at_kst=plan['scheduled_at_kst'],plan_sha256=sha(HERE/'plan.json'),
        historical_results_reused=False,state='RUNNING',runs={})
    dump(out/'execution.json',exec_record)

    def check(name,value):
        checks[name] = 'PASS' if value else 'FAIL'
        if not value:
            raise AssertionError(name)

    try:
        versions = {name:importlib.metadata.version(name) for name in plan['versions']}
        check('pinned_model_environment',versions==plan['versions'])
        exec_record['versions'] = dict(python=platform.python_version(),platform=platform.platform(),**versions)
        check('source_snapshot_hashes',all(sha(HERE/'source_snapshot'/f)==h for f,h in plan['source_sha256'].items()))
        a,b = (plan['conditions'][case] for case in ('A','B'))
        check('only_strobe_changed',[key for key in a if a[key]!=b[key]]==['strobe_ui'])
        conv = plan['numerics']
        sps,n_bits = conv['samples_per_ui'],conv['bit_count']
        ui_ns = 1/a['rate_gbps']
        dt_ns = ui_ns/sps
        delays = [round(length/VELOCITY/dt_ns) for length in LANES['DQ0']]
        offset = sum(delays)
        rng = np.random.default_rng(a['seed'])
        bits = rng.integers(0,2,n_bits)
        boundary = (np.arange(1,n_bits)+rng.uniform(-a['jitter_ui'],a['jitter_ui'],n_bits-1))*ui_ns
        idx = np.arange(16,(n_bits*sps-offset-2*sps-1)//sps+1)
        levels = bits[idx]
        changed_bit = levels!=bits[idx-1]
        check('time_grid_units',np.isclose(1000*dt_ns,conv['time_step_ps'],atol=1e-13,rtol=0))
        check('both_expected_levels',np.any(levels==0) and np.any(levels==1))
        captures,summary,samples = {},[],[]
        for case,cfg in plan['conditions'].items():
            start = now()
            capture = simulate(cfg)
            exec_record['runs'][case] = dict(started_at_utc=start,finished_at_utc=now(),
                capture_model=capture['model'],config_sha256=hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest())
            check(case+'_exact_replay',capture==simulate(cfg))
            captures[case] = capture
            x,rows = np.asarray(capture['x']),np.asarray(capture['traces'])
            check(case+'_axis_and_finite_traces',np.array_equal(x,np.arange(2*sps+1)/sps)
                and rows.shape==(len(idx),len(x)) and np.isfinite(rows).all() and capture['x_unit']=='UI' and capture['y_unit']=='V')
            phase_i = round(cfg['strobe_ui']*sps)
            volt = rows[:,phase_i]
            threshold = cfg['threshold_v']
            signed = np.where(levels==1,volt-threshold,threshold-volt)
            mismatch = (volt>=threshold)!=levels
            one_min,zero_max = float(volt[levels==1].min()),float(volt[levels==0].max())
            center = rows[:,sps//2]
            central = float(center[levels==1].min()-center[levels==0].max())
            reading = capture['reading']
            check(case+'_independent_model_readback',reading['판정 시각 (UI)']==x[phase_i]
                and reading['검사한 비트']==len(idx) and reading['패턴 불일치 (bit)']==int(mismatch.sum())
                and np.isclose(reading['중앙 수직 여유 (V)'],central,rtol=0,atol=1e-12)
                and np.isclose(reading['정렬 지연 (ps)'],offset*dt_ns*1000,rtol=0,atol=1e-12))
            summary.append(dict(case=case,requested_strobe_ui=cfg['strobe_ui'],actual_strobe_ui=float(x[phase_i]),
                actual_strobe_ps=float(x[phase_i])*ui_ns*1000,threshold_v=threshold,central_opening_v=central,
                opening_at_strobe_v=one_min-zero_max,min_one_v=one_min,max_zero_v=zero_max,
                worst_threshold_margin_v=float(signed.min()),finite_pattern_mismatches=int(mismatch.sum()),
                transition_mismatches=int((mismatch&changed_bit).sum()),evaluated_bits=len(idx)))
            for bit,w,transition,error,margin,v in zip(idx,levels,changed_bit,mismatch,signed,volt,strict=True):
                samples.append(dict(case=case,bit_index=int(bit),expected_bit=int(w),transition=bool(transition),
                    mismatch=bool(error),signed_margin_v=float(margin),sample_v=float(v)))
        check('identical_analog_traces_and_axis',captures['A']['x']==captures['B']['x'] and captures['A']['traces']==captures['B']['traces'])
        check('identical_central_eye_opening',summary[0]['central_opening_v']==summary[1]['central_opening_v'])

        rows = np.asarray(captures['A']['traces'])[:,:sps+1]
        min_one,max_zero = rows[levels==1].min(axis=0),rows[levels==0].max(axis=0)
        margin = np.minimum(min_one-a['threshold_v'],a['threshold_v']-max_zero)
        for item in summary:
            i = round(item['actual_strobe_ui']*sps)
            check(item['case']+'_margin_curve_agrees_with_samples',margin[i]==item['worst_threshold_margin_v'])
        phases = [dict(phase_ui=i/sps,phase_ps=i*dt_ns*1000,min_one_v=float(lo),max_zero_v=float(hi),
                       worst_threshold_margin_v=float(m)) for i,(lo,hi,m) in enumerate(zip(min_one,max_zero,margin,strict=True))]
        source = np.zeros(1000)
        source[20:310] = 2
        near,far,known_delays = line_response(source,dt_ns,(24,8),(50,50),50,50)
        shifted = np.zeros_like(source)
        shifted[sum(known_delays):] = source[:-sum(known_delays)]/2
        check('matched_line_known_gain_and_delay',np.allclose(near,source/2,rtol=0,atol=1e-12)
            and np.allclose(far,shifted,rtol=0,atol=1e-12) and list(known_delays)==delays)
        raw = json.dumps(captures,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        (data/'captures.json.gz').write_bytes(gzip.compress(raw,mtime=0))
        check('raw_capture_roundtrip',json.loads(gzip.decompress((data/'captures.json.gz').read_bytes()))==captures)
        exec_record['raw_capture_sha256'] = sha(data/'captures.json.gz')
        dump(data/'stimulus.json',dict(seed=a['seed'],bits=bits.tolist(),boundary_ns=boundary.tolist(),retained_bit_indices=idx.tolist(),
            delay_samples=delays,alignment_ps=offset*dt_ns*1000,nominal_flight_ps=200))
        dump(data/'summary.json',{item['case']:item for item in summary})
        csv_file(data/'summary.csv',summary)
        csv_file(data/'decision_samples.csv',samples)
        csv_file(data/'phase_margin.csv',phases)
        checks.update(seed_ensemble='NOT_RUN',sampling_convergence='NOT_RUN',physical_measurement='NOT_RUN',statistical_ber='NOT_ESTIMATED')
        exec_record.update(state='COMPLETE',finished_at_utc=now())
        print(json.dumps(dict(summary=summary,checks=sum(v=='PASS' for v in checks.values()))))
    except Exception as error:
        exec_record.update(state='FAILED',finished_at_utc=now(),error=f'{type(error).__name__}: {error}')
        raise
    finally:
        dump(data/'validation.json',checks)
        dump(out/'execution.json',exec_record)


if __name__=='__main__':
    main()
