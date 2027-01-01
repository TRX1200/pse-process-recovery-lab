"""Run the fixed A/B eye data-rate plan with the unmodified ATE snapshot."""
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
        check('only_data_rate_changed',[key for key in a if a[key]!=b[key]]==['rate_gbps'])
        conv = plan['numerics']
        samples_per_ui = conv['samples_per_ui']
        bit_count = conv['bit_count']
        rng = np.random.default_rng(a['seed'])
        bits = rng.integers(0, 2, bit_count)
        shifts_ui = rng.uniform(-a['jitter_ui'], a['jitter_ui'], bit_count - 1)
        check('common_seed_pattern_and_UI_jitter',a['seed']==b['seed'] and a['jitter_ui']==b['jitter_ui']
              and len(bits)==256 and np.all(np.abs(shifts_ui)<=a['jitter_ui']))
        check('unchanged_decision_configuration',a['strobe_ui']==b['strobe_ui']==0.5 and a['threshold_v']==b['threshold_v'])
        timing = {}
        for case, cfg in plan['conditions'].items():
            ui_ns = 1 / cfg['rate_gbps']
            dt_ns = ui_ns / samples_per_ui
            lengths = LANES[cfg['port'].split('_')[0]]
            delays = [max(1, round(length / VELOCITY / dt_ns)) for length in lengths]
            offset = sum(delays)
            last = (bit_count * samples_per_ui - offset - 2 * samples_per_ui - 1) // samples_per_ui
            indices = np.arange(16, last + 1)
            timing[case] = dict(ui_ns=ui_ns,dt_ns=dt_ns,offset=offset,indices=indices,delays=delays,lengths=lengths)
            check(case+'_time_grid',np.isclose(1000*dt_ns,conv['time_step_ps'][case],rtol=0,atol=1e-13)
                  and np.isclose(1000*ui_ns,conv['unit_interval_ps'][case],rtol=0,atol=1e-13))
            check(case+'_fixture',list(lengths)==conv['line_lengths_mm'] and VELOCITY==conv['propagation_velocity_mm_per_ns'])
        shared_bits = np.intersect1d(timing['A']['indices'],timing['B']['indices'])
        shared_levels = bits[shared_bits]
        check('shared_bits_have_both_levels',len(shared_bits)>0 and set(shared_levels)=={0,1})
        check('fixed_edge_seconds_and_changed_UI',a['rise_ps']==b['rise_ps'] and timing['A']['ui_ns']==2*timing['B']['ui_ns'])
        captures, summaries, samples, phases, stimuli = {}, [], [], [], {}
        for case, cfg in plan['conditions'].items():
            moment=timing[case]
            ui_ns,dt_ns=moment['ui_ns'],moment['dt_ns']
            idx,delays=moment['indices'],moment['delays']
            phase_i=round(cfg['strobe_ui']*samples_per_ui)
            check(case+'_frozen_input_file',json.loads((HERE/'inputs'/f'{case}.json').read_bytes())==cfg)
            start=now()
            capture=simulate(cfg)
            exec_record['runs'][case]=dict(started_at_utc=start,finished_at_utc=now(),
                capture_model=capture['model'],config_sha256=hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest())
            check(case+'_exact_replay',capture==simulate(cfg))
            check(case+'_normalized_input',capture['config']==cfg)
            captures[case]=capture
            x=np.asarray(capture['x'])
            rows=np.asarray(capture['traces'])
            check(case+'_axis_and_finite',np.array_equal(x,np.arange(2*samples_per_ui+1)/samples_per_ui)
                  and rows.shape==(len(idx),x.size) and np.isfinite(rows).all() and capture['x_unit']=='UI' and capture['y_unit']=='V')
            threshold=cfg['threshold_v']
            levels=bits[idx]
            native_voltage=rows[:,phase_i]
            native_mismatch=int(np.count_nonzero((native_voltage>=threshold)!=levels))
            native_central=float(np.min(native_voltage[levels==1])-np.max(native_voltage[levels==0]))
            reading=capture['reading']
            check(case+'_native_readback',reading['판정 시각 (UI)']==x[phase_i]==0.5
                  and reading['검사한 비트']==len(idx)
                  and reading['패턴 불일치 (bit)']==native_mismatch
                  and reading['중앙 수직 여유 (V)']==native_central
                  and np.isclose(reading['정렬 지연 (ps)'],moment['offset']*dt_ns*1000,rtol=0,atol=1e-12))
            selected=np.searchsorted(idx,shared_bits)
            check(case+'_common_index_selection',np.array_equal(idx[selected],shared_bits))
            equal_rows=rows[selected,:]
            volt=equal_rows[:,phase_i]
            one=equal_rows[shared_levels==1,:samples_per_ui+1].min(axis=0)
            zero=equal_rows[shared_levels==0,:samples_per_ui+1].max(axis=0)
            margin=np.minimum(one-threshold,threshold-zero)
            signed=np.where(shared_levels==1,volt-threshold,threshold-volt)
            wrong=(volt>=threshold)!=shared_levels
            check(case+'_independent_shared_margin',float(signed.min())==float(margin[phase_i]))
            summaries.append(dict(case=case,rate_gbps=cfg['rate_gbps'],ui_ps=ui_ns*1000,dt_ps=dt_ns*1000,
                jitter_half_range_ps=cfg['jitter_ui']*ui_ns*1000,rise_time_ui=cfg['rise_ps']/(ui_ns*1000),
                actual_strobe_ui=float(x[phase_i]),actual_strobe_ps=float(x[phase_i])*ui_ns*1000,threshold_v=threshold,
                alignment_ps=moment['offset']*dt_ns*1000,min_one_v=float(one[phase_i]),max_zero_v=float(zero[phase_i]),
                central_opening_v=float(one[phase_i]-zero[phase_i]),worst_threshold_margin_v=float(margin[phase_i]),
                finite_pattern_mismatches=int(wrong.sum()),evaluated_bits=len(shared_bits),
                native_central_opening_v=native_central,native_mismatches=native_mismatch,native_evaluated_bits=len(idx)))
            for bit,level,error,gap,value in zip(shared_bits,shared_levels,wrong,signed,volt,strict=True):
                samples.append(dict(case=case,bit_index=int(bit),expected_bit=int(level),mismatch=bool(error),
                                    signed_margin_v=float(gap),sample_v=float(value)))
            for i,(low,high,m) in enumerate(zip(one,zero,margin,strict=True)):
                phases.append(dict(case=case,phase_ui=i/samples_per_ui,phase_ps=i*dt_ns*1000,
                                   min_one_v=float(low),max_zero_v=float(high),worst_threshold_margin_v=float(m)))
            stimulus=np.zeros(1000)
            stimulus[20:310]=2
            near,far,known_delays=line_response(stimulus,dt_ns,moment['lengths'],(50,50),50,50)
            shifted=np.zeros_like(stimulus)
            shifted[sum(known_delays):]=stimulus[:-sum(known_delays)]/2
            check(case+'_matched_line_known_gain_delay',np.array_equal(near,stimulus/2)
                  and np.array_equal(far,shifted) and list(known_delays)==delays)
            stimuli[case]=dict(retained_bit_indices=idx.tolist(),delay_samples=delays,
                boundary_ns=((np.arange(1,bit_count)+shifts_ui)*ui_ns).tolist())
        check('shared_UI_axis',captures['A']['x']==captures['B']['x'])
        raw=json.dumps(captures,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        (data/'captures.json.gz').write_bytes(gzip.compress(raw,mtime=0))
        check('raw_capture_roundtrip',json.loads(gzip.decompress((data/'captures.json.gz').read_bytes()))==captures)
        exec_record['raw_capture_sha256']=sha(data/'captures.json.gz')
        dump(data/'stimulus.json',dict(seed=a['seed'],bits=bits.tolist(),boundary_shift_ui=shifts_ui.tolist(),
            common_bit_indices=shared_bits.tolist(),by_case=stimuli))
        dump(data/'summary.json',{row['case']:row for row in summaries})
        csv_file(data/'summary.csv',summaries)
        csv_file(data/'decision_samples.csv',samples)
        csv_file(data/'phase_margin.csv',phases)
        checks.update(seed_ensemble='NOT_RUN',sampling_convergence='NOT_RUN',physical_measurement='NOT_RUN',
                      statistical_ber='NOT_ESTIMATED',channel_frequency_loss='NOT_MODELED')
        exec_record.update(state='COMPLETE',finished_at_utc=now())
        print(json.dumps(dict(summary=summaries,checks=sum(v=='PASS' for v in checks.values()))))
    except Exception as error:
        exec_record.update(state='FAILED',finished_at_utc=now(),error=f'{type(error).__name__}: {error}')
        raise
    finally:
        dump(data/'validation.json',checks)
        dump(out/'execution.json',exec_record)


if __name__=='__main__':
    main()
