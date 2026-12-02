#!/usr/bin/env python3
'''
Compare localization settings offline on real drives (12/02): replays each log's scans + odom through
utils/localizer.CarPreview with config overrides (VARS) and prints valid share, longest loss and 'valid but wrong'
(pose valid while < 50 % of the scan lies on the map walls). Edit RUNS / VARS / the map and course below.
    python3 tools/loc_eval_variants.py
'''
import sys, numpy as np, pandas as pd, yaml
sys.path.insert(0,'src/f1tenth'); sys.path.insert(0,'tools')
from utils.localizer import CarPreview
from loc_view import read_walls, transform
walls, near = read_walls('maps/run_1202_1938')
cfg=yaml.safe_load(open('src/f1tenth/configs/task/f1tenth_preview.yaml')); pv=cfg.get('track_preview', cfg.get('preview'))
T='src/f1tenth/installation/maps_real/Qualify1202.npz'
RUNS=[('2156',38,110),('2146',33,70),('2054',62,176),('2042',66,208),('1957',26,74)]
VARS={'old':dict(deskew=False,yaw_from_icp=False),'deskew':dict(deskew=True,yaw_from_icp=False),'yaw':dict(deskew=False,yaw_from_icp=True),'both':dict(deskew=True,yaw_from_icp=True)}
for run,ta,tb in RUNS:
    L=f'logs/run_1202_{run}_extracted'
    z=np.load(f'{L}/scan.npz'); R=z['ranges']; ts=z['t']; ang=float(z['angle_min'])+np.arange(R.shape[1])*float(z['angle_increment'])
    d=pd.read_csv(f'{L}/driving.csv')
    for c in ('x','y','yaw'): d[c]=d[c].interpolate().bfill().ffill()
    lp=pd.read_csv(f'{L}/loc_pose.csv'); lpv=lp[lp['header.frame_id']=='map']
    idx=np.nonzero((ts>=ta)&(ts<=tb))[0]
    # start hint: the car's first valid pose in the window (or none)
    k=np.searchsorted(lpv.t.values,ts[idx[0]]); h=None
    if k<len(lpv): r=lpv.iloc[k]; h=(r['pose.position.x'],r['pose.position.y'],2*np.arctan2(r['pose.orientation.z'],r['pose.orientation.w']))
    out=[]
    for name,ov in VARS.items():
        cp=CarPreview(T,'maps/run_1202_1938',pv,laser_x=0.13,lidar_pos_offset=0.17,log=lambda *a:None,**ov)
        started=False; valid=[]; wrong=0
        for i in idx:
            j=min(np.searchsorted(d.t.values,ts[i]),len(d)-1); od=(d.x.values[j],d.y.values[j],d.yaw.values[j]); rr=R[i].astype(float)
            if not started:
                ok,_=cp.start(rr,ang,od,hint=h); started=ok
                if not ok: valid.append(False); continue
            f,p,v,info=cp.features(rr,ang,od,4.0); valid.append(bool(v))
            if v and i%10==0:
                ok_=np.isfinite(rr)&(rr>0.1)&(rr<10); pts=np.c_[0.13+rr[ok_]*np.cos(ang[ok_]), rr[ok_]*np.sin(ang[ok_])][::3]
                if near(transform(pts,p)).mean()<0.5: wrong+=1
        v=np.array(valid); e=np.diff(np.r_[0,(~v).astype(int),0]); runs=(np.nonzero(e==-1)[0]-np.nonzero(e==1)[0]) if (~v).any() else np.array([0])
        out.append(f"{name}: {v.mean()*100:5.1f}% valid, longest lost {runs.max()/40:4.1f}s, valid-but-wrong {wrong}")
    print(f"run {run} ({tb-ta}s): " + ' | '.join(out), flush=True)
