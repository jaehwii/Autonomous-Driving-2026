#!/usr/bin/env python3
"""Offline straight-sector candidates with unchanged maps and source clearance.

Detect sectors from nominal centerline geometry, never from the line being
scored. Blend a chord into each sector with zero first/second blend derivatives
at its ends. Corners outside detected sectors are left alone. This is a local
candidate generator, not a minimum-lap-time or continuous-safety certificate.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

SCRIPT=Path(__file__).resolve();ROOT=SCRIPT.parents[1];SRC=ROOT/'src/f1tenth'
sys.path[:0]=[str(SRC),str(SRC/'installation'),str(ROOT/'tools')]


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def cyclic_runs(mask):
    import numpy as np
    starts=np.flatnonzero(mask & ~np.roll(mask,1))
    if mask.all():raise ValueError('No corner boundary on a closed track')
    result=[]
    for start in starts:
        count=0
        while count<len(mask) and mask[(start+count)%len(mask)]:count+=1
        result.append((start+np.arange(count))%len(mask))
    return result


def chord_stats(xy):
    import numpy as np
    delta=xy[-1]-xy[0];length=float(np.linalg.norm(delta));axis=delta/max(length,1e-9)
    along=(xy-xy[0])@axis;side=(xy-xy[0])@np.array([-axis[1],axis[0]])
    arc=float(np.linalg.norm(np.diff(xy,axis=0),axis=1).sum())
    return dict(chord_m=length,path_m=arc,excess_m=arc-length,
                max_chord_offset_m=float(np.abs(side).max()),
                rms_chord_offset_m=float(np.sqrt(np.mean(side**2))),
                forward=bool(np.all(np.diff(along)>0)))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tracks',nargs='+',required=True)
    p.add_argument('--output-dir',required=True)
    p.add_argument('--straight-curvature',type=float,default=.04)
    p.add_argument('--min-length',type=float,default=3.)
    p.add_argument('--blend-length',type=float,default=4.)
    p.add_argument('--line-fit',choices=['chord','least_squares'],default='least_squares')
    cli=p.parse_args();os.chdir(SRC)
    if cli.blend_length<=0 or cli.min_length<=0 or not 0<cli.straight_curvature<1:
        raise ValueError('Expected positive blend/sector lengths and a sensible curvature threshold')
    import numpy as np
    from scipy.spatial import cKDTree
    from utils.raceline import resample_closed,curvature_smooth,speed_profile,lap_time
    from compare_reference_limits_1126 import footprint_screen
    dest=Path(cli.output_dir).resolve()
    if SRC/'installation' in dest.parents:raise ValueError('Offline outputs only')
    dest.mkdir(parents=True,exist_ok=False)
    report=dict(status='running',training_started=False,optimizer_source_sha256=sha(SCRIPT),
                line_fit=cli.line_fit,blend_length_m=cli.blend_length,
                qualification='Known-map local straightening trial. New speed plan uses the same 6.0m/s² assumption. No training or reference promotion.',tracks=[])
    for item in cli.tracks:
        source=Path(item).resolve()
        with np.load(source,allow_pickle=False) as z:arrays={k:z[k].copy() for k in z.files}
        original,_=resample_closed(arrays['raceline'].astype(float),.1)
        center,L=resample_closed(arrays['centerline'].astype(float),.1);ds=L/len(center)
        center_k=curvature_smooth(center,span=1.)
        sectors=[r for r in cyclic_runs(np.abs(center_k)<cli.straight_curvature) if len(r)*ds>=cli.min_length]
        _,mapping=cKDTree(center).query(original)
        source_screen=footprint_screen(arrays['raceline'],arrays)
        floor=source_screen['minimum_body_grid_clearance_m']-float(arrays['resolution'])/2
        row=dict(source=str(source),source_sha256=sha(source),candidates={},
                 limits=dict(v_min=.5,v_max=8.,a_lat=6.,a_acc=2.9,a_brake=3.7),
                 straight_sectors=[dict(id=i,start_m=float(r[0]*ds),length_m=float(len(r)*ds)) for i,r in enumerate(sectors)],
                 fixed_centerline_length_m=L,source_static=source_screen)
        for strength in (.5,1.):
            xy=original.copy();changes=[]
            for sector_id,indices in enumerate(sectors):
                spans=cyclic_runs(np.isin(mapping,indices))
                if not spans:continue
                span=max(spans,key=len);old=xy[span].copy()
                if len(span)<12:continue
                stats=chord_stats(old)
                if not stats['forward'] or stats['chord_m']<2.:continue
                arc=np.r_[0,np.cumsum(np.linalg.norm(np.diff(old,axis=0),axis=1))]
                u=arc/arc[-1];target=old[0]+u[:,None]*(old[-1]-old[0])
                if cli.line_fit=='least_squares':
                    design=np.column_stack([np.ones(len(u)),u])
                    target=design@np.linalg.lstsq(design,old,rcond=None)[0]
                # Preserve endpoint tangent and curvature while making the
                # central part exactly straight at strength1.
                blend=min(cli.blend_length,arc[-1]/3)
                q=np.minimum(np.minimum(arc,arc[-1]-arc)/blend,1.)
                weight=q**3*(10-15*q+6*q*q)
                trial=xy.copy();trial[span]=old+strength*weight[:,None]*(target-old)
                static=footprint_screen(trial,arrays)
                k=curvature_smooth(trial,span=.5)
                source_k=curvature_smooth(xy,span=.5)
                proposed_stats=chord_stats(trial[span])
                local_steer=float(np.max(np.abs(np.arctan(.34*k[span]))))
                original_steer=float(np.max(np.abs(np.arctan(.34*source_k[span]))))
                pass_=bool(static['poses_touching_occupied_samples']==0 and
                           static['minimum_body_grid_clearance_m']>=floor and
                           proposed_stats['forward'] and
                           local_steer<=max(.5,original_steer)+1e-6)
                changes.append(dict(sector_id=sector_id,source=stats,candidate=proposed_stats,
                                    accepted=pass_,static=static,
                                    source_local_geometric_steer_rad=original_steer,
                                    candidate_local_geometric_steer_rad=local_steer))
                if pass_:xy=trial
            xy,_=resample_closed(xy,.1)
            static=footprint_screen(xy,arrays);k=curvature_smooth(xy,span=1.)
            speed=speed_profile(xy,.5,8.,6.,2.9,3.7)
            passed=bool(static['poses_touching_occupied_samples']==0 and
                        static['minimum_body_grid_clearance_m']>=floor and
                        any(c['accepted'] and c['source']['max_chord_offset_m']-c['candidate']['max_chord_offset_m']>1e-4 for c in changes))
            name='straight_'+str(strength).replace('.','p');folder=dest/source.stem/name;folder.mkdir(parents=True)
            candidate=dict(arrays,raceline=xy.astype(np.float32),joint_speed=speed.astype(np.float32),
                           joint_steering=np.arctan(.34*k).astype(np.float32),
                           gen_sig=np.array('offline_straightening:'+row['source_sha256']))
            np.savez_compressed(folder/'track.npz',**candidate)
            row['candidates'][name]=dict(path=str(folder/'track.npz'),sha256=sha(folder/'track.npz'),
                eligible_for_closed_loop_review=passed,static=static,changes=changes,
                model_lap_time_s=lap_time(xy,speed),
                source_model_lap_time_s=lap_time(original,speed_profile(original,.5,8.,6.,2.9,3.7)))
        report['tracks'].append(row)
        (dest/'report.json').write_text(json.dumps(report,indent=2)+'\n')
        print(source.name,'sectors',len(sectors),[(k,v['eligible_for_closed_loop_review']) for k,v in row['candidates'].items()],flush=True)
    report['status']='complete_not_applied';(dest/'report.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':main()
