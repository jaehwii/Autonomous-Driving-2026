import sys, numpy as np, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy.ndimage import distance_transform_edt
track, clr, out, boxes = sys.argv[1], float(sys.argv[2]), sys.argv[3], eval(sys.argv[4])
lines = sys.argv[5:]
z = np.load(track); res=float(z['resolution']); o=z['origin'][:2]
free = z['occupancy']>128; d = distance_transform_edt(free)*res
H,W = free.shape; ext=[o[0], o[0]+W*res, o[1], o[1]+H*res]
fig,axs=plt.subplots(1,len(boxes),figsize=(7*len(boxes),7))
cols=['red','cyan','lime','magenta','blue','orange']
for ax,b in zip(np.atleast_1d(axs),boxes):
    ax.imshow(free, origin='lower', extent=ext, cmap='gray', alpha=0.6)
    ax.contour(np.arange(W)*res+o[0], np.arange(H)*res+o[1], d, levels=[clr], colors='orange', linewidths=0.8, linestyles='dashed')
    for i,s in enumerate(lines):
        n,p=s.split('=',1); xy=np.load(p)['raceline'] if p.endswith('.npz') else np.loadtxt(p,delimiter=',')[:,:2]
        ax.plot(np.r_[xy[:,0],xy[:1,0]], np.r_[xy[:,1],xy[:1,1]], color=cols[i], lw=2, label=n)
    ax.set_xlim(b[0],b[1]); ax.set_ylim(b[2],b[3]); ax.set_aspect('equal')
np.atleast_1d(axs)[0].legend()
plt.savefig(out, dpi=70, bbox_inches='tight')
