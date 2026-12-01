#!/usr/bin/env python3
"""Find long traversable straight corridors without map IDs or coordinate hints.

Search monotonic course windows in every orientation, fit straight lines through
their free corridor, and join them with C2 blends. Independent raster body and
nominal-corridor screens are mandatory. Offline candidates only; never trains.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

SCRIPT=Path(__file__).resolve();ROOT=SCRIPT.parents[1];SRC=ROOT/'src/f1tenth'
sys.path[:0]=[str(SRC),str(SRC/'installation'),str(ROOT/'tools')]


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tracks',nargs='+',required=True)
    ap.add_argument('--output-dir',required=True)
    ap.add_argument('--max-sectors',type=int,default=8)
    ap.add_argument('--min-length',type=float,default=4.)
    args=ap.parse_args();os.chdir(SRC)
    import numpy as np
    from scipy.spatial import cKDTree
    from scipy.ndimage import distance_transform_edt
    from utils.raceline import resample_closed,tangents_normals,curvature_smooth,speed_profile,lap_time
    from compare_reference_limits_1126 import footprint_screen
    if args.max_sectors<1 or args.min_length<=0:raise ValueError('Positive search limits required')
    dest=Path(args.output_dir).resolve()
    if SRC/'installation' in dest.parents:raise ValueError('Offline outputs only')
    dest.mkdir(parents=True,exist_ok=False)
    report=dict(status='running',training_started=False,generator_sha256=sha(SCRIPT),tracks=[],
                qualification='Generic orientation-independent corridor search, no map coordinates/IDs. Approximate local proposal ranking; no global minimum-time or dynamic-safety certificate.')
    for item in args.tracks:
        source=Path(item).resolve()
        with np.load(source,allow_pickle=False) as z:a={k:z[k].copy() for k in z.files}
        xy,L=resample_closed(a['raceline'].astype(float),.15);original=xy.copy();n=len(xy);ds=L/n
        center=a['centerline'].astype(float);_,normal=tangents_normals(center);tree=cKDTree(center)
        free=a['occupancy']>128;res=float(a['resolution']);org=a['origin'][:2]
        distance=distance_transform_edt(free)*res
        baseline=footprint_screen(a['raceline'],a);floor=baseline['minimum_body_grid_clearance_m']-res/2
        def fast_screen(points):
            tangent,normals=tangents_normals(points)
            body=np.array([(u,v) for u in (-.31,0.,.29)for v in (-.15,0.,.15)])
            pts=points[:,None,:]+tangent[:,None,:]*body[None,:,0,None]+normals[:,None,:]*body[None,:,1,None]
            ij=np.floor((pts-org)/res).astype(int)
            if (ij[...,0]<0).any()or(ij[...,0]>=free.shape[1]).any()or(ij[...,1]<0).any()or(ij[...,1]>=free.shape[0]).any():return False
            if distance[ij[...,1],ij[...,0]].min()<floor:return False
            _,j=tree.query(points);off=np.sum((points-center[j])*normal[j],axis=1)
            # Preserve the nominal route through open bays. This screen is
            # approximate; the independent body raster screen follows.
            return bool(np.all(off<=a['w_left'][j]-.15)and np.all(-off<=a['w_right'][j]-.15))
        speed=lambda p:speed_profile(p,.5,8.,6.,2.9,3.7)
        # Longest monotonic windows first. A physically curved corridor is
        # rejected by occupancy, rather than rejected just for curved centerline.
        windows=[];step=max(1,int(round(.75/ds)))
        lengths=np.arange(min(60.,L*.45),args.min_length-1e-6,-1.5)
        for length in lengths:
            count=int(round(length/ds))
            for start in range(0,n,step):
                ids=(start+np.arange(count))%n;old=original[ids]
                delta=old[-1]-old[0];chord=float(np.linalg.norm(delta))
                if chord<args.min_length or chord/length<.94:continue
                axis=delta/chord;tang=np.diff(old,axis=0);norm=np.linalg.norm(tang,axis=1)
                if np.min(tang@axis/np.maximum(norm,1e-8))<.75:continue
                windows.append((chord,ids))
        windows.sort(key=lambda w:-w[0]);used=np.zeros(n,bool);sectors=[]
        for chord,ids in windows:
            if len(sectors)>=args.max_sectors:break
            if used[ids].any():continue
            old=xy[ids];arc=np.r_[0,np.cumsum(np.linalg.norm(np.diff(old,axis=0),axis=1))]
            mid=old.mean(0);_,_,vt=np.linalg.svd(old-mid,full_matrices=False);axis=vt[0]
            if axis@(old[-1]-old[0])<0:axis=-axis
            proposals=[]
            for angle in (-.08,0.,.08):
                c,s=np.cos(angle),np.sin(angle);direction=np.array([[c,-s],[s,c]])@axis;side=np.array([-direction[1],direction[0]])
                u=(old-mid)@direction
                # Search lateral positions using available corridor scale.
                _,j=tree.query(old);span=min(1.2,float(np.median(a['w_left'][j]+a['w_right'][j]))/2)
                for offset in np.arange(-span,span+.001,.08):
                    target=mid+u[:,None]*direction+offset*side
                    for requested_blend in (1.5,2.5):
                        blend=min(requested_blend,.225*arc[-1]);q=np.minimum(np.minimum(arc,arc[-1]-arc)/blend,1.)
                        w=q**3*(10-15*q+6*q*q);trial=xy.copy();trial[ids]=old+w[:,None]*(target-old)
                        if not fast_screen(trial):continue
                        tang=np.diff(trial[ids],axis=0)
                        if (tang@direction<=0).any():continue
                        k=curvature_smooth(trial,span=.5)
                        if np.abs(np.arctan(.34*k[ids])).max()>.5:continue
                        v=speed(trial);t=lap_time(trial,v)
                        proposals.append((t,trial,direction,offset,blend))
            proposals.sort(key=lambda p:p[0]);best=None
            for proposal in proposals[:12]:
                static=footprint_screen(proposal[1],a)
                if static['poses_touching_occupied_samples']==0 and static['minimum_body_grid_clearance_m']>=floor:
                    best=proposal;break
            if best is None:continue
            t,xy,direction,offset,blend=best;used[ids]=True
            straight_ids=ids[(arc>=blend)&(arc<=arc[-1]-blend)]
            cross=(xy[straight_ids]-xy[straight_ids[0]])@np.array([-direction[1],direction[0]])
            sectors.append(dict(id=len(sectors),source_start_index=int(ids[0]),source_point_count=len(ids),
                length_m=float(arc[-1]),straight_core_length_m=float(arc[-1]-2*blend),
                straight_core_start=xy[straight_ids[0]].tolist(),straight_core_end=xy[straight_ids[-1]].tolist(),
                straight_core_max_line_error_m=float(np.abs(cross).max()),
                direction=direction.tolist(),blend_m=float(blend),predicted_lap_s=float(t)))
        final,_=resample_closed(xy,.1);static=footprint_screen(final,a);v=speed(final)
        eligible=bool(sectors and static['poses_touching_occupied_samples']==0 and static['minimum_body_grid_clearance_m']>=floor)
        folder=dest/source.stem;folder.mkdir();path=folder/'track.npz'
        np.savez_compressed(path,**dict(a,raceline=final.astype(np.float32),joint_speed=v.astype(np.float32),
            joint_steering=np.arctan(.34*curvature_smooth(final)).astype(np.float32),gen_sig=np.array('offline_visibility_straight:'+sha(source))))
        row=dict(source=str(source),source_sha256=sha(source),limits=dict(a_lat=6.,a_acc=2.9,a_brake=3.7),
            source_static=baseline,sectors=sectors,source_resampled_point_count=n,
            candidates={'visible_straights':dict(path=str(path),sha256=sha(path),eligible_for_closed_loop_review=eligible,
                static=static,model_lap_time_s=lap_time(final,v),source_model_lap_time_s=lap_time(original,speed(original)))})
        report['tracks'].append(row);(dest/'report.json').write_text(json.dumps(report,indent=2)+'\n')
        print(source.name,'automatic sectors',len(sectors),'eligible',eligible,flush=True)
    report['status']='complete_not_applied';(dest/'report.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':main()
