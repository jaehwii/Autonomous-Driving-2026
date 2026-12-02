'''Expert on one track (task config from F1_TASK_CONFIG), prints where it ends and a trace.
    cd src/f1tenth; F1_TASK_CONFIG=... python dbg_exp.py TRACK.npz [cap] [trace.npz]'''
import os
import sys

import numpy as np

sys.path.insert(0, os.getcwd())
import train_il_s2r as IL  # noqa: E402
from utils.env import F1Wrapper, normalize_speed  # noqa: E402
from utils.rule_based import RacelinePlanner  # noqa: E402

path = sys.argv[1]
cap = float(sys.argv[2]) if len(sys.argv) > 2 else 8.0
args = IL.get_args([])
args.seed = 1
args.laps = 2
env = F1Wrapper(args, IL.MAPS, obs_noise=True, sim_mode='eval', tracks=[path])
env.fixed_speed_cap = cap
env.start_mode = 'center'
obs, _ = env.reset(options={'track': path})
pl = RacelinePlanner(env._env.unwrapped.track, args.length_f + args.length_r, v_min=env.min_speed, v_max=env.speed_cap,
                     max_steer=env.max_steer, max_steer_left=env.steer_left_max, max_steer_right=env.steer_right_max,
                     **IL.expert_kwargs(env))
done, tr = False, []
while not done:
    sq, vq = env.pending_commands()
    sp, s = pl.plan(env.vehicle_state(), sq, vq, env.timestep)
    a = np.clip([env.steer_command(s), normalize_speed(sp, env.min_speed, env.max_speed)], -1, 1)
    obs, r, term, trunc, info = env.step(a)
    st = env.vehicle_state()
    tr.append([st[0], st[1], st[3], sp, s])
    done = term or trunc
st = env.vehicle_state()
print('ok', env.success, 't', round(env.elapsed, 2), 'pos', np.round(st[:2], 2), 'v', round(float(st[3]), 2),
      'collision', info.get('collision_cost'), 'stuck', info.get('stuck'))
if len(sys.argv) > 3:
    np.save(sys.argv[3], np.array(tr))
