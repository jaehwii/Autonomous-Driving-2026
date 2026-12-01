#!/usr/bin/env python3
"""Render stored versus generic straightening candidates on identical map axes."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def main():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    report_path=ROOT/'src/f1tenth/results/visibility_straight_1201/v1/report.json'
    report=json.loads(report_path.read_text())
    output=ROOT/'planning/1127_raceline';records=[]
    for stem,label in [('Course2025_s57_w3025','2025 example'),('Practice1126b','Real-car Practice map')]:
        row=next(r for r in report['tracks']if Path(r['source']).stem==stem)
        candidate=row['candidates']['visible_straights']
        assert hashlib.sha256(Path(row['source']).read_bytes()).hexdigest()==row['source_sha256']
        assert hashlib.sha256(Path(candidate['path']).read_bytes()).hexdigest()==candidate['sha256']
        with np.load(row['source'],allow_pickle=False)as z:source={k:z[k].copy()for k in z.files}
        with np.load(candidate['path'],allow_pickle=False)as z:
            assert np.array_equal(source['occupancy'],z['occupancy'])
            new=z['raceline'].copy()
        old=source['raceline'];o=source['origin'];res=float(source['resolution']);occ=source['occupancy']
        extent=[o[0],o[0]+occ.shape[1]*res,o[1],o[1]+occ.shape[0]*res]
        lo=np.minimum(old.min(0),new.min(0))-.85;hi=np.maximum(old.max(0),new.max(0))+.85
        def base(ax,title):
            ax.imshow(occ,origin='lower',extent=extent,cmap='gray',vmin=0,vmax=255)
            ax.set_xlim(lo[0],hi[0]);ax.set_ylim(lo[1],hi[1]);ax.set_aspect('equal')
            ax.set_xlabel('x (m)');ax.set_ylabel('y (m)');ax.set_title(title,fontsize=11)
        def line(ax,xy,color,label,lw=1.7,style='-'):
            closed=np.vstack([xy,xy[0]])
            ax.plot(*closed.T,style,color=color,lw=lw,label=label)
        fig,axs=plt.subplots(2,2,figsize=(12,11))
        base(axs[0,0],'1. Stored reference')
        line(axs[0,0],old,'#df8429','Stored reference')
        base(axs[0,1],'2. Automatic straight-corridor candidate')
        line(axs[0,1],new,'#1477cb','Automatic candidate')
        for sector in row['sectors']:
            p=np.array([sector['straight_core_start'],sector['straight_core_end']])
            axs[0,1].plot(*p.T,color='#00b442',lw=3)
        base(axs[1,0],'3. Same map overlay')
        line(axs[1,0],old,'#df8429','Stored reference',2.)
        line(axs[1,0],new,'#1477cb','Automatic candidate',1.5)
        base(axs[1,1],'4. Longest detected straight: zoom')
        line(axs[1,1],old,'#df8429','Stored reference',2.)
        line(axs[1,1],new,'#1477cb','Automatic candidate',1.5)
        sector=max(row['sectors'],key=lambda s:s['straight_core_length_m'])
        p=np.array([sector['straight_core_start'],sector['straight_core_end']]);a=p.min(0)-.8;b=p.max(0)+.8
        axs[1,1].set_xlim(a[0],b[0]);axs[1,1].set_ylim(a[1],b[1])
        fig.suptitle(label+' | matched comparison\nOrange: stored; blue: automatic candidate; green: straight core\nOffline straightening candidates, not adopted',fontsize=11)
        fig.tight_layout(rect=(0,0,1,.95))
        path=output/('raceline_comparison_'+('2025'if stem.startswith('Course')else'practice')+'_1201.png')
        fig.savefig(path,dpi=180,bbox_inches='tight');plt.close(fig)
        records.append(dict(image=str(path.relative_to(ROOT)),source_sha256=row['source_sha256'],candidate_sha256=candidate['sha256'],stage='generic visibility straightening; before joint NLP refinement',reference_promoted=False))
    (output/'raceline_comparison_images_1201.json').write_text(json.dumps(records,indent=2)+'\n')
    print(json.dumps(records,indent=2))


if __name__=='__main__':main()
