import sys, numpy as np, matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy.ndimage import distance_transform_edt
track, trace, out, box = sys.argv[1], sys.argv[2], sys.argv[3], eval(sys.argv[4])
z=np.load(track); res=float(z['resolution']); o=z['origin'][:2]; free=z['occupancy']>128
H,W=free.shape; ext=[o[0],o[0]+W*res,o[1],o[1]+H*res]
tr=np.load(trace); rl=z['raceline']
fig,ax=plt.subplots(1,2,figsize=(14,6))
ax[0].imshow(free,origin='lower',extent=ext,cmap='gray',alpha=0.6)
ax[0].plot(*np.r_[rl,rl[:1]].T,'c-',lw=1.5,label='race line')
sc=ax[0].scatter(tr[:,0],tr[:,1],c=tr[:,2],s=4,cmap='jet',label='car (speed)'); plt.colorbar(sc,ax=ax[0])
ax[0].plot(tr[-1,0],tr[-1,1],'rx',ms=12); ax[0].set_xlim(box[0],box[1]); ax[0].set_ylim(box[2],box[3]); ax[0].set_aspect('equal'); ax[0].legend()
t=np.arange(len(tr))*0.025
ax[1].plot(t,tr[:,2],label='speed'); ax[1].plot(t,tr[:,3],label='cmd speed'); ax[1].plot(t,np.degrees(tr[:,4])/10,label='steer cmd [deg/10]'); ax[1].legend(); ax[1].grid()
plt.savefig(out,dpi=70,bbox_inches='tight')
