#!/usr/bin/env python3
'''ForzaETH race_stack global planner, run without ROS on our track npz (venv ~/venv/forza, tph 0.80).
Reproduces planner/global_planner/global_planner_node.py plan(): skeleton centerline -> smooth -> watershed bounds
(or distance transform) -> centerline widths -> forza global_racetrajectory_optimization.trajectory_optimizer
(mincurv_iqp, ForzaETH racecar_f110.ini: stepsize_reg 0.2, s_reg 1, iqp_iters_min 5, curv error 0.1).
    forza_side.py TRACK.npz OUT.csv --clr C [--type mincurv_iqp|mincurv|shortest_path]
safety_width = 2 * clr (ForzaETH: car width + 2 * safety_margin; their default 0.228 + 0.5 = 0.728 -> 0.364 m).
'''
import argparse
import os
import shutil
import sys
import tempfile
import time
import types

import numpy as np

# ---- ROS message stubs (utils import them at module level)
class _Msg:
    def __init__(self, *a, **k):
        self.__dict__.update(k)
        self.markers, self.wpnts = [], []
        self.header = types.SimpleNamespace(frame_id='')
        self.scale = types.SimpleNamespace(x=0, y=0, z=0)
        self.color = types.SimpleNamespace(a=0, r=0, g=0, b=0)
        self.pose = types.SimpleNamespace(position=types.SimpleNamespace(x=0, y=0, z=0),
                                          orientation=types.SimpleNamespace(x=0, y=0, z=0, w=1))
        self.points = []
    SPHERE = CYLINDER = LINE_STRIP = 0


for mod, names in [('geometry_msgs.msg', ['Point']), ('f110_msgs.msg', ['Wpnt', 'WpntArray']),
                   ('visualization_msgs.msg', ['Marker', 'MarkerArray'])]:
    pkg = mod.split('.')[0]
    sys.modules.setdefault(pkg, types.ModuleType(pkg))
    m = types.ModuleType(mod)
    for n in names:
        setattr(m, n, type(n, (_Msg,), {}))
    sys.modules[mod] = m

EXT = os.path.expanduser('~/projects/raceline_ext')
sys.path.insert(0, os.path.join(EXT, 'forza_grto'))
sys.path.insert(0, os.path.join(EXT, 'race_stack/planner/global_planner/global_planner'))
import matplotlib  # noqa: E402
matplotlib.use('Agg')
from skimage.morphology import skeletonize  # noqa: E402
import global_planner_utils as GU  # noqa: E402
from global_racetrajectory_optimization import helper_funcs_glob  # noqa: E402
from global_racetrajectory_optimization.trajectory_optimizer import trajectory_optimizer  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('track')
ap.add_argument('out')
ap.add_argument('--clr', type=float, required=True)
ap.add_argument('--type', default='mincurv_iqp')
ap.add_argument('--curvlim', type=float, default=1.45)
a = ap.parse_args()
t0 = time.time()

z = np.load(a.track)
res = float(z['resolution'])
origin = types.SimpleNamespace(x=float(z['origin'][0]), y=float(z['origin'][1]))
filtered_map = ((z['occupancy'] > 128) * 255).astype(np.uint8)        # row 0 = min y (as cv2.flip(png, 0))
skeleton = (skeletonize(filtered_map, method='lee') > 0).astype(np.uint8) * 255   # old skimage returned uint8

centerline = GU.extract_centerline(skeleton=skeleton, cent_length=0.0, map_resolution=res)
centerline_smooth = GU.smooth_centerline(centerline)
cm = np.zeros(np.shape(centerline_smooth))
cm[:, 0] = centerline_smooth[:, 0] * res + origin.x
cm[:, 1] = centerline_smooth[:, 1] * res + origin.y
cm = np.column_stack((cm, np.zeros((cm.shape[0], 2))))
cmi = helper_funcs_glob.src.interp_track.interp_track(reftrack=cm, stepsize_approx=0.1)[:, :2]
# initial pose = our track's start and driving direction
c0 = z['centerline'].astype(float)
head = np.arctan2(*(c0[3] - c0[0])[::-1])
init = [c0[0, 0], c0[0, 1], head]
k = int(np.argmin(np.hypot(cmi[:, 0] - init[0], cmi[:, 1] - init[1])))
cdir = np.angle([complex(cmi[k, 0] - cmi[k - 1, 0], cmi[k, 1] - cmi[k - 1, 1])])
if not GU.compare_direction(cdir, init[2]):
    centerline_smooth = np.flip(centerline_smooth, axis=0)
    cmi = np.flip(cmi, axis=0)

safety_width = 2 * a.clr
try:
    bound_r, bound_l = GU.extract_track_bounds(centerline_smooth, filtered_map, map_resolution=res, map_origin=origin,
                                               initial_position=init, show_plots=False)
    dist_transform, how = None, 'watershed'
except IOError:
    import cv2
    bound_r = bound_l = None
    dist_transform, how = cv2.distanceTransform(filtered_map, cv2.DIST_L2, 5), 'distance transform'
cent = GU.add_dist_to_cent(centerline_smooth=centerline_smooth, centerline_meter=cmi, map_resolution=res,
                           safety_width=safety_width, show_plots=False, dist_transform=dist_transform,
                           bound_r=bound_r, bound_l=bound_l, reverse=False)

# inputs dir: ForzaETH config with our acceleration limits (path does not depend on ggv for mincurv)
tmp = tempfile.mkdtemp()
src = os.path.join(EXT, 'race_stack/stack_master/config/global_planner')
shutil.copy(os.path.join(src, 'racecar_f110.ini'), tmp)
os.makedirs(os.path.join(tmp, 'veh_dyn_info'))
np.savetxt(os.path.join(tmp, 'veh_dyn_info', 'ggv.csv'), [[0, 4.0, 6.0], [4, 4.0, 6.0], [8, 4.0, 6.0], [12, 4.0, 6.0]],
           delimiter=',', header='v_mps,ax_max_mps2,ay_max_mps2', fmt='%.1f')
np.savetxt(os.path.join(tmp, 'veh_dyn_info', 'ax_max_machines.csv'), [[0, 4.0], [12, 4.0]], delimiter=',',
           header='v_mps,ax_max_machines_mps2', fmt='%.1f')
track_name = os.path.join(tmp, 'map_centerline')
np.savetxt(track_name + '.csv', cent, delimiter=',', fmt='%.4f', header='x_m,y_m,w_tr_right_m,w_tr_left_m')
traj, *_ = trajectory_optimizer(input_path=tmp, track_name=track_name, curv_opt_type=a.type, safety_width=safety_width,
                                plot=False, veh_params=dict(v_max=8.0, mass=3.5, curvlim=a.curvlim))
np.savetxt(a.out, traj[:, 1:3], delimiter=',', fmt='%.4f')
print(f'FORZA ok ({how}) {time.time() - t0:.1f}')
