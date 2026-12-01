#!/usr/bin/env python3
"""Compare full laps and fixed nominal-centerline straight-sector crossings."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src/f1tenth'),str(ROOT/'tools')]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--generation',required=True);p.add_argument('--evaluation',required=True)
    p.add_argument('--sector-definitions',help='Optional same-source-map report supplying fixed straight sectors for a joint NLP report')
    p.add_argument('--output',required=True);cli=p.parse_args()
    import numpy as np
    from scipy.spatial import cKDTree
    from utils.raceline import resample_closed
    from analyze_sector_traces_1126 import sector_times
    generation=json.loads(Path(cli.generation).read_text());evaluation=json.loads(Path(cli.evaluation).read_text())
    assert evaluation['status']=='complete'
    assert evaluation['source_report_sha256']==hashlib.sha256(Path(cli.generation).read_bytes()).hexdigest()
    sources={Path(r['source']).name:r for r in generation['tracks']}
    definitions_sources=sources
    if cli.sector_definitions:
        definitions_sources={Path(r['source']).name:r for r in json.loads(Path(cli.sector_definitions).read_text())['tracks']}
    runs=[]
    for run in evaluation['runs']:
        source=sources[run['source']]
        definitions_source=definitions_sources[run['source']]
        if source.get('source_sha256'):
            assert hashlib.sha256(Path(source['source']).read_bytes()).hexdigest()==source['source_sha256']
            assert definitions_source['source_sha256']==source['source_sha256']
        with np.load(source['source'],allow_pickle=False) as z:xy,L=resample_closed(z['centerline'].astype(float),.1)
        with np.load(run['trace'],allow_pickle=False) as z:data=z['trace']
        tree=cKDTree(xy);_,nearest=tree.query(data[:,1:3]);segments=np.roll(xy,-1,axis=0)-xy
        seg=np.linalg.norm(segments,axis=1)
        distances=[];positions=[]
        for offset in (-1,0):
            j=(nearest+offset)%len(xy);d=segments[j]
            u=np.clip(np.sum((data[:,1:3]-xy[j])*d,axis=1)/(seg[j]**2),0,1)
            projected=xy[j]+u[:,None]*d
            distances.append(np.sum((data[:,1:3]-projected)**2,axis=1))
            positions.append(((j+u)*L/len(xy))%L)
        choose=np.argmin(distances,axis=0);s=np.asarray(positions)[choose,np.arange(len(data))]
        ds=(np.diff(s)+L/2)%L-L/2;progress=np.r_[s[0],s[0]+np.cumsum(ds)]
        definitions=[dict(r,kind='fixed_nominal_straight') for r in definitions_source['straight_sectors']]
        passes=sector_times(data[:,0],progress,L,definitions,bad_steps=np.abs(ds)>1.)
        for record in passes:
            mask=(data[:,0]>=record['entry_time'])&(data[:,0]<=record['exit_time'])
            st=data[mask]
            record['mean_speed_mps']=float(st[:,4].mean()) if len(st) else None
            record['physical_steer_rms_rad']=float(np.sqrt(np.mean(st[:,3]**2))) if len(st) else None
        runs.append({**{k:run[k] for k in ('source','candidate','variant','mode','seed','controller','complete','elapsed')},'passes':passes})
    groups=defaultdict(list)
    for r in runs:groups[(r['source'],r['candidate'],r['controller'],r['mode'])].append(r)
    comparisons=[]
    for (name,candidate,controller,mode),rr in groups.items():
        baselines={r['seed']:r for r in rr if r['variant']=='source'}
        changes=[];paired_passes=[]
        for r in rr:
            if r['variant']=='source':continue
            base=baselines[r['seed']]
            if r['complete'] and base['complete']:changes.append(r['elapsed']-base['elapsed'])
            index={(p['sector_id'],p['cycle']):p for p in base['passes'] if p['projection_valid']}
            for b in r['passes']:
                a=index.get((b['sector_id'],b['cycle']))
                if a and b['projection_valid'] and a['backwards_m']<.05 and b['backwards_m']<.05:
                    paired_passes.append(dict(seed=r['seed'],sector_id=b['sector_id'],cycle=b['cycle'],
                        candidate_minus_source_s=b['seconds']-a['seconds'],
                        source_seconds=a['seconds'],candidate_seconds=b['seconds'],
                        source_speed_mps=a['mean_speed_mps'],candidate_speed_mps=b['mean_speed_mps'],
                        source_steer_rms_rad=a['physical_steer_rms_rad'],candidate_steer_rms_rad=b['physical_steer_rms_rad']))
        comparisons.append(dict(source=name,candidate=candidate,controller=controller,mode=mode,
            source_completed=sum(r['complete'] for r in rr if r['variant']=='source'),
            candidate_completed=sum(r['complete'] for r in rr if r['variant']!='source'),
            paired_completed_runs=len(changes),paired_two_lap_delta_s=float(np.mean(changes)) if changes else None,
            straight_pass_pairs=paired_passes))
    result=dict(status='complete',training_started=False,comparisons=comparisons,runs=runs,
                sector_definitions_sha256=hashlib.sha256(Path(cli.sector_definitions or cli.generation).read_bytes()).hexdigest(),
                qualification='Fixed nominal-centerline sectors, interpolated boundary crossing times; raw traces contain time,x,y,steer,v,yaw,yawrate,slip. Known frozen-policy diagnostic, not generalization or trained improvement. Whole-lap completion remains a separate gate.')
    Path(cli.output).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(comparisons,indent=2))


if __name__=='__main__':main()
