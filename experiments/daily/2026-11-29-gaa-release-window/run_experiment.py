"""Run the frozen release-window comparison without changing model code.

Replay: python run_experiment.py --out NEW_DIRECTORY
"""
from pathlib import Path
from datetime import datetime, timezone
from copy import deepcopy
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
from fab_lab.engine import simulate, State
from fab_lab.schema import step, MATERIALS

def now():return datetime.now(timezone.utc).isoformat()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,v):
    data=json.dumps(v,indent=2,ensure_ascii=False,allow_nan=False).encode('utf-8')
    p.write_bytes(gzip.compress(data,mtime=0) if p.suffix=='.gz' else data)
def csv_file(p,rows):
    with p.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def decode(frame,shape):
    a=np.array(frame['grid'],dtype=np.int64)
    assert len(a)%2==0 and np.all(a[1::2]>0) and a[1::2].sum()==np.prod(shape)
    values=np.repeat(a[::2],a[1::2]);assert np.all((values>=0)&(values<len(MATERIALS)))
    return values.astype(np.uint8).reshape(shape,order='C')

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,default=HERE)
    out=parser.parse_args().out.resolve();out.mkdir(parents=True,exist_ok=True)
    data=out/'data';data.mkdir(exist_ok=False)
    plan=json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
    versions={k:importlib.metadata.version(k) for k in plan['versions']};assert versions==plan['versions']
    for rel,h in plan['source_sha256'].items():assert sha(HERE/'source_snapshot'/rel)==h
    execution=dict(execution_id=uuid.uuid4().hex,server_job_id=None,id_kind='Generated experiment ID; direct engine calls, not a server job ID',
        scheduled_at_kst=plan['scheduled_at_kst'],started_at_utc=now(),state='RUNNING',plan_sha256=sha(HERE/'plan.json'),
        versions={**versions,'python':platform.python_version()},historical_results_reused=False,runs={})
    dump(out/'execution.json',execution);checks={}
    def check(name,condition):
        checks[name]='PASS' if bool(condition) else 'FAIL'
        if not condition:raise AssertionError(name)
    try:
        release=plan['release_index'];a,b=plan['cases']['A'],plan['cases']['B']
        mask_index=plan['mask_index']
        restored=deepcopy(b);restored['steps'][mask_index]['params']['width']=a['steps'][mask_index]['params']['width']
        check('only_release_window_width_changed',restored==a)
        runs={}
        for case,p in plan['cases'].items():
            target=data/case;target.mkdir();started=now()
            runs[case]=simulate(p,directory=target)
            check(case+'_exact_full_replay',runs[case]==simulate(p))
            check(case+'_request_preserved',runs[case]['request']==p)
            dump(data/f'{case}.json.gz',runs[case])
            execution['runs'][case]=dict(started_at_utc=started,finished_at_utc=now(),run_hash=runs[case]['run_hash'],
                raw_sha256=sha(data/f'{case}.json.gz'),exact_replay=True,frames=len(runs[case]['frames']))
        check('identical_frames_before_mask',runs['A']['frames'][:mask_index+1]==runs['B']['frames'][:mask_index+1])
        check('identical_pre_release_geometry',runs['A']['frames'][release]['grid']==runs['B']['frames'][release]['grid'])
        check('distinct_release_masks',runs['A']['frames'][release]['mask']!=runs['B']['frames'][release]['mask'])
        d=a['domain'];shape=tuple(d[k] for k in ['nx','ny','nz']);dx=d['dx'];cell=dx**3
        x=(np.arange(shape[0])+.5-shape[0]/2)*dx;y=(np.arange(shape[1])+.5-shape[1]/2)*dx;z=(np.arange(shape[2])+.5)*dx
        roi=np.broadcast_to((abs(x[:,None,None])<plan['roi']['x_abs_less_than_nm'])&(z[None,None,:]>=plan['roi']['z_min_nm']),shape)
        before=decode(runs['A']['frames'][release],shape);original_si=(before==1)&roi
        initial_sige=int(np.count_nonzero(before==2)*cell)
        check('nonempty_measurement_denominators',initial_sige>0 and original_si.any())
        ix=shape[0]//2;iy=int(np.argmin(abs(y-32)))
        sections=dict(before_yz=before[ix],before_xz=before[:,iy],x_nm=x,y_nm=y,z_nm=z)
        summary={};history=[];layer_rows=[];x_rows=[]
        for case,run in runs.items():
            for frame in run['frames']:
                g=decode(frame,shape)
                check(case+'_rle_volume_accounting',sum(frame['volume_nm3'].values())==np.count_nonzero(g)*cell and
                    all(frame['volume_nm3'][m['name']]==np.count_nonzero(g==m['id'])*cell for m in MATERIALS[1:]))
                check(case+'_solid_cell_accounting',frame['solid_cells']==np.count_nonzero(g))
                history.append(dict(case=case,index=frame['index'],operation=frame['op'],label=frame['label'],
                    sige_nm3=frame['volume_nm3']['SiGe'],si_nm3=frame['volume_nm3']['Si'],sio2_nm3=frame['volume_nm3']['SiO2'],
                    roi_sige_nm3=int(np.count_nonzero((g==2)&roi)*cell)))
            final=decode(run['frames'][-1],shape)
            with np.load(data/case/'final_state.npz') as saved:
                check(case+'_saved_material_matches',np.array_equal(saved['material'],final))
                check(case+'_finite_saved_arrays',all(np.isfinite(saved[k]).all() for k in saved.files))
                check(case+'_no_dopants_added',all(np.count_nonzero(saved[k])==0 for k in saved.files if k.endswith('_cm3')))
                mask=saved['mask'].astype(bool)
            removed=(before!=0)&(final==0)
            check(case+'_removal_only',np.all((final==before)|removed))
            check(case+'_mask_protection',not np.any((final!=before)&~mask[:,:,None]))
            check(case+'_metrology_does_not_change_grid',run['frames'][-1]['grid']==run['frames'][release+1]['grid'])
            p=run['request']['steps'][release]['params'];fronts=int(math.floor(p['rate']*p['time']/dx+.5))
            loss_steps=[i+1 for i in range(fronts) if (i+1)//p['selectivity']>i//p['selectivity']]
            retained=int(np.count_nonzero(original_si&(final==1))*cell)
            total=int(np.count_nonzero(final==2)*cell)
            summary[case]=dict(release_window_nm=run['request']['steps'][mask_index]['params']['width'],selectivity=p['selectivity'],time_s=p['time'],rate_nm_s=p['rate'],front_steps=fronts,
                non_target_eligible_fronts=loss_steps,nominal_non_target_distance_nm=p['rate']*p['time']/p['selectivity'],
                before_sige_nm3=initial_sige,remaining_sige_nm3=total,sige_removed_pct=100*(initial_sige-total)/initial_sige,
                roi_remaining_sige_nm3=int(np.count_nonzero((final==2)&roi)*cell),
                roi_original_si_nm3=int(original_si.sum()*cell),roi_retained_original_si_nm3=retained,
                roi_original_si_retained_pct=100*retained/(original_si.sum()*cell),
                total_si_loss_nm3=int((np.count_nonzero(before==1)-np.count_nonzero(final==1))*cell),
                total_sio2_loss_nm3=int((np.count_nonzero(before==3)-np.count_nonzero(final==3))*cell),
                removed_voxels=int(removed.sum()),release_warnings=run['frames'][release+1]['warnings'])
            for j,(lo,hi) in enumerate(plan['roi']['original_si_layer_z_edges_nm'],1):
                original=original_si&(z[None,None,:]>=lo)&(z[None,None,:]<hi)
                check(case+f'_layer_{j}_nonempty',original.any())
                layer_rows.append(dict(case=case,sheet=j,z_low_nm=lo,z_high_nm=hi,
                    original_si_nm3=int(original.sum()*cell),retained_si_nm3=int(np.count_nonzero(original&(final==1))*cell),
                    retained_pct=float(100*np.count_nonzero(original&(final==1))/original.sum())))
            sections[case+'_yz']=final[ix];sections[case+'_xz']=final[:,iy]
            for j,xc in enumerate(x):
                x_rows.append(dict(case=case,x_center_nm=float(xc),slab_width_nm=dx,before_sige_nm3=int(np.count_nonzero(before[j]==2)*cell),remaining_sige_nm3=int(np.count_nonzero(final[j]==2)*cell)))
        zero=deepcopy(a);zero['steps'][release]['params']['time']=0
        zerorun=simulate(zero);dump(data/'zero_time.json.gz',zerorun)
        check('zero_time_release',np.array_equal(decode(zerorun['frames'][-1],shape),before))
        flat=State(dict(nx=16,ny=16,nz=16,dx=4,substrate=0,box=0,active=0));flat.g[:,:,:6]=2
        flat.apply(step('etch',material='SiGe',mode='isotropic',rate=4,time=2,selectivity=100))
        check('planar_two_layer_removal',np.all(flat.g[:,:,:4]==2) and np.all(flat.g[:,:,4:]==0))
        dump(data/'controls.json',dict(zero_time_request=zero,zero_time_raw_sha256=sha(data/'zero_time.json.gz'),
            planar=dict(shape=[16,16,16],dx_nm=4,initial_sige_layers=6,rate_nm_s=4,time_s=2,selectivity=100,remaining_sige_layers=4)))
        check('source_snapshot_unchanged',all(sha(HERE/'source_snapshot'/r)==h for r,h in plan['source_sha256'].items()))
        checks.update(physical_calibration='NOT_RUN',grid_convergence='NOT_RUN',plasma_chemistry='NOT_MODELED',
            mechanical_stability='NOT_MODELED',device_electrical_prediction='NOT_RUN')
        dump(data/'summary.json',summary);dump(data/'layer_retention.json',layer_rows)
        dump(data/'section_definition.json',dict(yz_x_nm=float(x[ix]),xz_y_nm=float(y[iy]),yz_x_index=ix,xz_y_index=iy))
        np.savez_compressed(data/'sections.npz',**sections)
        csv_file(data/'stage_metrics.csv',history);csv_file(data/'layer_retention.csv',layer_rows);csv_file(data/'sige_by_x.csv',x_rows)
        csv_file(data/'summary.csv',[dict(case=c,**{k:v for k,v in s.items() if not isinstance(v,list)}) for c,s in summary.items()])
        dump(data/'validation.json',checks);execution.update(state='COMPLETE',finished_at_utc=now());dump(out/'execution.json',execution)
        print(json.dumps(dict(state=execution['state'],summary=summary,layers=layer_rows,validation=checks),indent=2,ensure_ascii=False))
    except Exception as exc:
        execution.update(state='FAILED',finished_at_utc=now(),error=f'{type(exc).__name__}: {exc}')
        dump(out/'execution.json',execution);dump(data/'validation.json',checks);raise

if __name__=='__main__':main()
