"""Run the declared GAA comparison and export measured voxel quantities."""
import argparse
from copy import deepcopy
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

BUNDLE=Path(__file__).resolve().parent
sys.path.insert(0,str(BUNDLE/'source_snapshot'))
from fab_lab.engine import State, accessible, simulate
from fab_lab.schema import MATERIALS

IDS={m['name']:m['id'] for m in MATERIALS}


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path,value):
    raw=(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
    path.write_bytes(gzip.compress(raw,mtime=0) if path.suffix=='.gz' else raw)


def table(path,rows):
    with path.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def grid_from_frame(frame,shape):
    packed=np.asarray(frame['grid'],dtype=np.int64)
    assert len(packed)%2==0 and np.all(packed[1::2]>0) and packed[1::2].sum()==np.prod(shape)
    assert np.isin(packed[::2],list(IDS.values())).all()
    return np.repeat(packed[::2],packed[1::2]).astype(np.uint8).reshape(shape)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=BUNDLE)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    data=out/'data';data.mkdir(exist_ok=False)
    plan=json.loads((BUNDLE/'plan.json').read_text(encoding='utf-8'))
    versions={n:importlib.metadata.version(n) for n in plan['versions']}
    execution=dict(execution_id=uuid4().hex,server_job_id=None,id_kind='Generated direct-execution ID',
        plan_sha256=sha(BUNDLE/'plan.json'),started_at_utc=now(),scheduled_at_kst=plan['scheduled_at_kst'],
        versions={**versions,'python':platform.python_version(),'platform':platform.platform()},
        state='RUNNING',historical_results_reused=False,runs={})
    dump(out/'execution.json',execution)
    checks={}

    def check(name,ok):
        checks[name]='PASS' if bool(ok) else 'FAIL'
        if not ok:raise AssertionError(name)

    try:
        check('source_hashes',all(sha(BUNDLE/'source_snapshot'/rel)==h for rel,h in plan['source_sha256'].items()))
        check('pinned_environment',versions==plan['versions'])
        cases=plan['cases'];a,b=cases.values()
        oxide=plan['deposition_indices_zero_based']['hfo2'];metal=plan['deposition_indices_zero_based']['tin']
        reverted=deepcopy(b);reverted['steps'][2]['params']['thickness']=a['steps'][2]['params']['thickness']
        check('only_middle_sacrificial_thickness_changed',reverted==a and [a['steps'][2]['params']['thickness'],b['steps'][2]['params']['thickness']]==[12,20])
        domain=a['domain'];dx=domain['dx'];shape=tuple(domain[q] for q in ('nx','ny','nz'))
        check('declared_domain',dx==plan['numerics']['spatial_grid_nm'] and list(shape)==plan['numerics']['shape'])
        x,y,z=[(np.arange(n)+.5-offset)*dx for n,offset in zip(shape,[shape[0]/2,shape[1]/2,0])]
        roi=plan['roi']
        ix=int(np.flatnonzero(x==roi['center_column_xy_nm'][0])[0])
        iy=int(np.flatnonzero(y==roi['center_column_xy_nm'][1])[0])
        check('declared_center_column',[float(x[ix]),float(y[iy])]==roi['center_column_xy_nm'])
        xy=(np.abs(x[:,None])<roi['x_abs_lt_nm'])&(np.abs(y[None,:]-roi['y_center_nm'])<roi['y_abs_lt_nm'])
        regions={}
        runs={};sections={};summary={};roi_rows=[];stages=[]
        for case,request in cases.items():
            band_mask=[(z>=lo)&(z<hi) for lo,hi in roi['z_bands_by_case_nm'][case]]
            combined=np.any(band_mask,axis=0)
            region=xy[:,:,None]&combined[None,None,:]
            region_volume=int(region.sum())*dx**3
            regions[case]=region_volume
            case_dir=data/case;case_dir.mkdir()
            start=now();run=simulate(request,directory=case_dir);end=now()
            runs[case]=run
            raw=data/f'{case}.json.gz';dump(raw,run)
            execution['runs'][case]=dict(started_at_utc=start,finished_at_utc=end,
                config_run_hash=run['run_hash'],raw_sha256=sha(raw),frames=len(run['frames']))
            check(case+'_exact_replay',simulate(request)==run)
            check(case+'_normalized_input',run['request']==request)
            frames=run['frames'];selected={}
            for frame in frames:
                grid=grid_from_frame(frame,shape)
                check(f'{case}_frame_{frame["index"]}_volume_and_finiteness',
                      all(frame['volume_nm3'][name]==int(np.count_nonzero(grid==mid))*dx**3
                          for name,mid in IDS.items() if mid)
                      and np.isfinite(frame['doping_xz_cm3']).all() and grid.shape==shape)
                stages.append(dict(case=case,index=frame['index'],operation=frame['op'],label=frame['label'],
                    **{name+'_nm3':frame['volume_nm3'][name] for name in ('Si','SiGe','HfO2','TiN')}))
                if frame['index']==oxide:selected['released']=grid
                if frame['index']==oxide+1:selected['hfo2']=grid
                if frame['index']==metal+1:selected['tin']=grid
            with np.load(case_dir/'final_state.npz',allow_pickle=False) as saved:
                check(case+'_saved_final_matches',np.array_equal(saved['material'],selected['tin'])
                    and all(np.isfinite(saved[key]).all() for key in saved.files))
            reference=selected['released'];p=request['steps'][metal]['params']
            thickness=float(frames[metal+1]['notes']['analytic_deposit_nm'])
            check(case+'_known_coat_growth',np.isclose(thickness,p['cycles']*p['gpc']*(1-np.exp(-p['k']*p['exposure'])),atol=1e-14,rtol=0))
            rounds=int(np.floor(thickness/dx+.5))
            planar=State(domain)
            planar.apply(request['steps'][metal])
            local_column=planar.g[ix,iy,:]
            check(case+'_planar_grid_control',np.count_nonzero(local_column==IDS['TiN'])==rounds
                  and np.count_nonzero(local_column==IDS['Si'])==domain['substrate']/dx)
            check(case+'_sheet_geometry_at_release',all(
                np.count_nonzero(reference[ix,iy,(z>=lo)&(z<hi)]==IDS['Si'])==2
                for lo,hi in roi['si_sheets_by_case_nm'][case]))
            third_epi=grid_from_frame(frames[3],shape)
            band=band_mask[0]
            check(case+'_known_middle_epitaxy',np.all(third_epi[ix,iy,band]==IDS['SiGe'])
                  and third_epi[ix,iy,np.flatnonzero(band)[-1]+1]==IDS['Void'])
            for stage,old,material in [('hfo2',reference,'HfO2'),('tin',selected['hfo2'],'TiN')]:
                new=selected[stage]
                delta=old!=new
                check(case+'_'+stage+'_only_void_to_coating',
                      np.all(old[delta]==IDS['Void']) and np.all(new[delta]==IDS[material]))
            case_results={}
            for stage,grid in selected.items():
                open_void=accessible(grid)
                metrics={f'{name.lower()}_nm3':int(np.count_nonzero((grid==IDS[name])&region))*dx**3
                         for name in ('HfO2','TiN','Void','Si','SiGe')}
                check(case+'_'+stage+'_roi_volume',sum(metrics.values())==region_volume)
                metrics['top_accessible_void_nm3']=int(np.count_nonzero(open_void&region))*dx**3
                metrics['center_void_height_nm']=[int(np.count_nonzero(grid[ix,iy,band]==IDS['Void']))*dx for band in band_mask]
                metrics['center_accessible_void_height_nm']=[int(np.count_nonzero(open_void[ix,iy,band]))*dx for band in band_mask]
                metrics['center_tin_height_nm']=[int(np.count_nonzero(grid[ix,iy,band]==IDS['TiN']))*dx for band in band_mask]
                case_results[stage]=metrics
                sections[f'{case}_{stage}_yz']=grid[ix,:,:]
                roi_rows.append(dict(case=case,stage=stage,
                    **{key:value for key,value in metrics.items() if not isinstance(value,list)},
                    **{f'center_void_gap_{i+1}_nm':value for i,value in enumerate(metrics['center_void_height_nm'])},
                    **{f'center_accessible_void_gap_{i+1}_nm':value for i,value in enumerate(metrics['center_accessible_void_height_nm'])},
                    **{f'center_tin_gap_{i+1}_nm':value for i,value in enumerate(metrics['center_tin_height_nm'])}))
            total_tin=float(frames[metal+1]['volume_nm3']['TiN'])
            inside_tin=case_results['tin']['tin_nm3']
            outside_tin=int(np.count_nonzero((selected['tin']==IDS['TiN'])&~region))*dx**3
            check(case+'_TiN_partition',total_tin==inside_tin+outside_tin)
            summary[case]=dict(middle_sige_nm=request['steps'][2]['params']['thickness'],cycles=p['cycles'],nominal_tin_growth_nm=thickness,coating_rounds=rounds,
                total_tin_nm3=total_tin,tin_outside_roi_nm3=outside_tin,**case_results)
        check('identical_frames_before_middle_epitaxy',runs['A']['frames'][:3]==runs['B']['frames'][:3])
        check('source_after_execution',all(sha(BUNDLE/'source_snapshot'/rel)==h for rel,h in plan['source_sha256'].items()))
        summary['measurement']=dict(roi_volume_nm3_by_case=regions,center_slice_x_nm=float(x[ix]),center_y_nm=float(y[iy]),gap_bands_nm_by_case=roi['z_bands_by_case_nm'])
        np.savez_compressed(data/'sections.npz',**sections,x_nm=x,y_nm=y,z_nm=z)
        dump(data/'summary.json',summary)
        table(data/'roi_by_stage.csv',roi_rows)
        table(data/'stage_metrics.csv',stages)
        checks.update(physical_calibration='NOT_RUN',grid_convergence='NOT_RUN',device_electrical='NOT_MODELED',
                      precursor_transport='NOT_MODELED')
        dump(data/'validation.json',checks)
        execution.update(state='COMPLETE',finished_at_utc=now());dump(out/'execution.json',execution)
        print(json.dumps(dict(summary=summary,checks_passed=sum(v=='PASS' for v in checks.values())),indent=2))
    except Exception as error:
        execution.update(state='FAILED',finished_at_utc=now(),error=f'{type(error).__name__}: {error}')
        dump(out/'execution.json',execution);dump(data/'validation.json',checks)
        raise


if __name__=='__main__':
    main()
