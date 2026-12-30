"""Replay the frozen TSV comparison using the included unmodified Fab Flow modules."""
import argparse
from collections import deque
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
import uuid

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'source_snapshot'))
from fab_lab.engine import State, simulate
from fab_lab.electrical import copper_path
from fab_lab.schema import MATERIALS

IDS = {m['name']: m['id'] for m in MATERIALS}
NEIGHBORS = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8', newline='\n')


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def decode(frame, shape):
    encoded = np.asarray(frame['grid'], dtype=np.int64)
    assert encoded.size % 2 == 0 and np.all(encoded[1::2] > 0)
    assert encoded[1::2].sum() == np.prod(shape)
    assert np.isin(encoded[::2], list(IDS.values())).all()
    return np.repeat(encoded[::2], encoded[1::2]).reshape(shape, order='C').astype(np.uint8)


def flood(metal, face):
    nx, ny, nz = metal.shape
    seen = np.zeros_like(metal)
    seeds = [(int(x), int(y), face) for x, y in np.argwhere(metal[:, :, face])]
    queue = deque(seeds)
    seen[:, :, face] = metal[:, :, face]
    while queue:
        x, y, z = queue.popleft()
        for dx, dy, dz in NEIGHBORS:
            i, j, k = x+dx, y+dy, z+dz
            if 0 <= i < nx and 0 <= j < ny and 0 <= k < nz and metal[i, j, k] and not seen[i, j, k]:
                seen[i, j, k] = True
                queue.append((i, j, k))
    return seen


def collect(name, run, plan, directory, check):
    request = run['request']
    dom = request['domain']
    shape = tuple(dom[k] for k in ('nx','ny','nz'))
    dx = dom['dx']
    x, y = ((np.arange(n) + .5 - n/2) * dx for n in shape[:2])
    z = (np.arange(shape[2])+.5)*dx
    frames = run['frames']
    grids = [decode(frame, shape) for frame in frames]
    ix, iy = shape[0]//2, shape[1]//2
    check(name+'_stage_order', [f['op'] for f in frames] == ['wafer']+[s['op'] for s in request['steps']])
    check(name+'_frame_volumes', all(
        all(f['volume_nm3'][key] == int((g==material).sum())*dx**3 for key,material in IDS.items() if material)
        and f['solid_cells']==int(np.count_nonzero(g)) for f,g in zip(frames,grids,strict=True)))
    indices = plan['stage_indices']
    etched = grids[indices['post_etch_frame']]
    initial = grids[0]
    mask = request['steps'][0]['params']
    circle = (x[:,None]-mask['cx'])**2+(y[None,:]-mask['cy'])**2 < (mask['width']/2)**2
    etch = request['steps'][indices['etch_step']]['params']
    ideal_depth = min(etch['rate']*etch['time'], dom['substrate'])
    expected = initial.copy()
    expected[circle[:,:,None] & (z[None,None,:] >= dom['substrate']-ideal_depth) & (expected == IDS['Si'])] = IDS['Void']
    check(name+'_independent_etch_geometry', np.array_equal(etched, expected))
    residual = int(np.count_nonzero(etched[ix,iy,:] == IDS['Si']))*dx
    check(name+'_floor_units', residual == dom['substrate']-ideal_depth)

    liner_step=request['steps'][3]
    liner_params=liner_step['params']
    liner=grids[indices['post_liner_frame']]
    changed=liner!=etched
    check(name+'_liner_only_coats_void',np.any(changed) and np.all(etched[changed]==IDS['Void']) and np.all(liner[changed]==IDS['SiO2']))
    nominal=liner_params['cycles']*liner_params['gpc']*(-np.expm1(-liner_params['k']*liner_params['exposure']))
    check(name+'_liner_thickness_from_inputs',np.isclose(nominal,frames[indices['post_liner_frame']]['notes']['analytic_deposit_nm'],rtol=1e-14,atol=0))
    flat=State(dom)
    flat.apply(liner_step)
    rounded=int(np.floor(nominal/dx+.5))
    check(name+'_flat_liner_cell_count',int(np.count_nonzero(flat.g[ix,iy,:]==IDS['SiO2']))==rounded)
    mid,=np.flatnonzero(z==plan['midplane_z_um']*1000)
    opening=etched[:,:,mid]==IDS['Void']
    check(name+'_etch_opening_slice',np.array_equal(opening,circle))
    prebond, final = grids[indices['prebond_frame']], grids[-1]
    fill_mask=request['steps'][4]['params']
    fill_circle=(x[:,None]-fill_mask['cx'])**2+(y[None,:]-fill_mask['cy'])**2<(fill_mask['width']/2)**2
    expect_cu=opening & (liner[:,:,mid]==IDS['Void']) & fill_circle
    check(name+'_mid_via_cu_matches_liner_and_fill_masks',np.array_equal(prebond[:,:,mid]==IDS['Cu'],expect_cu))
    check(name+'_liner_and_void_area_balance',np.array_equal(liner[:,:,mid][~opening],etched[:,:,mid][~opening])
          and np.all(np.isin(liner[:,:,mid][opening],[IDS['Void'],IDS['SiO2']])))
    fill_top = request['steps'][5]['params']['height']
    expected_filled = np.where((liner == IDS['Void']) & fill_circle[:,:,None] &
                               (z[None,None,:] < fill_top), IDS['Cu'], liner)
    check(name+'_independent_full_fill_geometry', np.array_equal(expected_filled, prebond))
    prebond_cu = prebond == IDS['Cu']
    cu_top = int(np.flatnonzero(prebond_cu.any(axis=(0,1)))[-1])+1
    height = int(np.argwhere(prebond != IDS['Void'])[:,2].max())+1
    gap = int(request['steps'][7]['params']['gap']/dx)
    upper_start = height+gap
    check(name+'_lower_and_upper_copies', np.array_equal(final[:,:,:height],prebond[:,:,:height])
          and np.array_equal(final[:,:,upper_start:upper_start+height],prebond[:,:,:height]))
    metal = final == IDS['Cu']
    bottom, top = map(int, np.flatnonzero(np.any(final != IDS['Void'],axis=(0,1)))[[0,-1]])
    check(name+'_vertical_domain_clearance', top+1 < shape[2])
    lower_pad = prebond_cu[:,:,height-1]
    expected_bridge = np.broadcast_to(np.where(lower_pad,IDS['Cu'],IDS['SiO2'])[:,:,None],
                                      (shape[0],shape[1],gap))
    check(name+'_bond_bridge_matches_lower_pad',np.array_equal(final[:,:,height:upper_start],expected_bridge))
    overlap = metal[:,:,upper_start-1] & metal[:,:,upper_start]
    through = flood(metal,bottom) & flood(metal,top)
    area_cells = through[:,:,bottom:top+1].sum(axis=(0,1))
    connected = bool(np.any(through))
    result = frames[-1]['test']['copper']
    check(name+'_independent_connectivity', connected == result['connected'])
    if connected:
        rho = request['steps'][-1]['params']['rho']
        independent_r = float(np.sum(rho*(dx*1e-9)/(area_cells*(dx*1e-9)**2)))
        check(name+'_independent_series_resistance', np.isclose(independent_r,result['resistance_ohm'],rtol=1e-12,atol=0))
    else:
        independent_r = None
        check(name+'_open_reported_as_null', result['resistance_ohm'] is None)
    with np.load(directory/'final_state.npz',allow_pickle=False) as saved:
        check(name+'_saved_grid_and_finite_arrays', np.array_equal(saved['material'],final)
              and all(np.isfinite(saved[k]).all() for k in saved.files))

    area_per_cell=(dx/1000)**2
    row = dict(case=name,fill_top_z_um=fill_top/1000,prebond_cu_top_face_z_um=cu_top*dx/1000,liner_cycles=liner_params['cycles'],nominal_liner_um=float(nominal/1000),liner_rounds=rounded,
        mid_via_void_after_liner_um2=int(np.count_nonzero(opening&(liner[:,:,mid]==IDS['Void'])))*area_per_cell,
        mid_via_cu_after_fill_um2=int(np.count_nonzero(prebond[:,:,mid]==IDS['Cu']))*area_per_cell,
        min_through_area_um2=float(area_cells.min())*area_per_cell if connected else None,
        etch_time_s=etch['time'],etch_removed_um=ideal_depth/1000,
        residual_si_floor_um=residual/1000,bond_lower_z_um=height*dx/1000,bond_upper_z_um=upper_start*dx/1000,
        lower_pad_um2=float(lower_pad.sum())*area_per_cell,
        upper_interface_overlap_um2=float(overlap.sum())*(dx/1000)**2,
        through_connected=connected,path_length_um=result['length_nm']/1000 if connected else None,
        bulk_resistance_mohm=result['resistance_ohm']*1000 if connected else None,
        independent_resistance_mohm=independent_r*1000 if independent_r is not None else None)
    arrays = dict(etched_xz=etched[:,iy,:],liner_xz=liner[:,iy,:],prebond_xz=prebond[:,iy,:],final_xz=final[:,iy,:],bond_overlap_xy=overlap)
    profile = [dict(case=name,z_center_um=z[k]/1000,cu_area_um2=int(metal[:,:,k].sum())*(dx/1000)**2,
                    spanning_cu_area_um2=int(through[:,:,k].sum())*(dx/1000)**2) for k in range(top+1)]
    stages = [dict(case=name,index=f['index'],operation=f['op'],silicon_um3=f['volume_nm3']['Si']/1e9,
                   oxide_um3=f['volume_nm3']['SiO2']/1e9,copper_um3=f['volume_nm3']['Cu']/1e9) for f in frames]
    return row,arrays,profile,stages


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path,default=HERE)
    out = cli.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    data = out/'data'
    data.mkdir(exist_ok=False)
    plan = json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
    checks = {}
    execution = dict(execution_id=uuid.uuid4().hex,id_kind='Generated experiment ID from direct engine invocation',
        scheduled_at_kst=plan['scheduled_at_kst'],started_at_utc=now(),plan_sha256=sha(HERE/'plan.json'),
        historical_results_reused=False,state='RUNNING',runs={})
    dump(out/'execution.json',execution)

    def check(key,value):
        checks[key] = 'PASS' if value else 'FAIL'
        if not value:
            raise AssertionError(key)

    try:
        versions = {name:importlib.metadata.version(name) for name in plan['versions']}
        check('pinned_environment',versions == plan['versions'])
        execution['versions'] = dict(python=platform.python_version(),platform=platform.platform(),**versions)
        check('source_snapshot_hashes', all(sha(HERE/'source_snapshot'/key)==value for key,value in plan['source_sha256'].items()))
        a,b = plan['cases']['A'],deepcopy(plan['cases']['B'])
        b['steps'][5]['params']['height'] = a['steps'][5]['params']['height']
        check('single_parameter_change', a==b and a != plan['cases']['B'])
        rho = a['steps'][-1]['params']['rho']
        prism = np.full((5,5,8),IDS['Si'],dtype=np.uint8)
        prism[1:3,1:3,:] = IDS['Cu']
        analytic = rho*8e-6/(4e-12)
        known = copper_path(prism,1000,rho)
        check('known_uniform_prism',known['connected'] and np.isclose(known['resistance_ohm'],analytic,rtol=1e-12,atol=0))
        prism[:,:,4] = IDS['Si']
        opened = copper_path(prism,1000,rho)
        check('known_severed_prism',not opened['connected'] and opened['resistance_ohm'] is None)
        runs, rows, arrays, profiles, stages = {}, [], {}, [], []
        for name,request in plan['cases'].items():
            directory = data/name
            directory.mkdir()
            start = now()
            run = simulate(request,directory=directory)
            raw = data/f'{name}.json.gz'
            raw.write_bytes(gzip.compress(json.dumps(run,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode(),mtime=0))
            execution['runs'][name] = dict(started_at_utc=start,finished_at_utc=now(),run_hash=run['run_hash'],
                frames=len(run['frames']),raw_sha256=sha(raw))
            dump(out/'execution.json',execution)
            check(name+'_input_file',json.loads((HERE/'inputs'/f'{name}.json').read_bytes())==request)
            check(name+'_exact_replay',simulate(request)==run)
            runs[name] = run
            row,sections,profile,stage = collect(name,run,plan,directory,check)
            rows.append(row)
            arrays.update({f'{name}_{key}':value for key,value in sections.items()})
            profiles.extend(profile)
            stages.extend(stage)
        check('identical_pre_fill_frames', runs['A']['frames'][:6]==runs['B']['frames'][:6])
        check('source_snapshot_remains_unchanged', all(sha(HERE/'source_snapshot'/key)==value for key,value in plan['source_sha256'].items()))
        checks.update(physical_calibration='NOT_RUN', grid_convergence='NOT_RUN',contact_resistance='NOT_MODELED',
                      stress_thermal_and_SI_PI='NOT_MODELED')
        dump(data/'controls.json',dict(analytic_resistance_ohm=analytic,uniform=known,severed=opened))
        dump(data/'summary.json',{row['case']:row for row in rows})
        write_csv(data/'summary.csv',rows)
        write_csv(data/'cu_profile.csv',profiles)
        write_csv(data/'stage_metrics.csv',stages)
        np.savez_compressed(data/'sections.npz',**arrays)
        execution.update(state='COMPLETE',finished_at_utc=now())
        print(json.dumps(dict(summary=rows,checks=sum(v=='PASS' for v in checks.values()))))
    except Exception as exc:
        execution.update(state='FAILED',finished_at_utc=now(),error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        dump(data/'validation.json',checks)
        dump(out/'execution.json',execution)


if __name__ == '__main__':
    main()
