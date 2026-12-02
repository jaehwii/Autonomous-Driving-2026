import sys, numpy as np, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy.ndimage import distance_transform_edt
track, clr, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
lines = sys.argv[4:]   # name=npz
z = np.load(track); res=float(z['resolution']); o=z['origin'][:2]
free = z['occupancy']>128; d = distance_transform_edt(free)*res
H,W = free.shape; ext=[o[0], o[0]+W*res, o[1], o[1]+H*res]
fig,ax=plt.subplots(figsize=(16,9))
ax.imshow(free, origin='lower', extent=ext, cmap='gray', alpha=0.6)
ax.contour(np.arange(W)*res+o[0], np.arange(H)*res+o[1], d, levels=[clr], colors='orange', linewidths=0.7)
cols=['red','cyan','lime','magenta','blue']
for i,s in enumerate(lines):
    n,p=s.split('=',1); xy=np.load(p)['raceline'] if p.endswith('.npz') else np.loadtxt(p,delimiter=',')[:,:2]
    ax.plot(np.r_[xy[:,0],xy[:1,0]], np.r_[xy[:,1],xy[:1,1]], color=cols[i], lw=1.3, label=n)
ax.plot(*z['centerline'].T, 'k--', lw=0.5, label='centerline')
ax.set_aspect('equal'); ax.legend(); ax.set_title(f'{track.split("/")[-1]}  orange = clearance {clr} m limit for line')
plt.savefig(out, dpi=80, bbox_inches='tight')
