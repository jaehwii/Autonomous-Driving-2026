'''
    Check of the --gpu_envs rollout path of train_ppo_s2r.py WITHOUT training: simulation and forward passes only.

        /home/daehyeok/venv/f1tenth-gpu/bin/python -m tools_gpu.rollout_check --gpu_envs 2048 --gpu_horizon 64 --cpu 1

    Builds the run's arguments with train_ppo_s2r.get_args (planned-run options of results/ppo_s2r/48), the IL actor
    and fresh critics as main() does, then
      - GPU: GpuRollout.rollout + advantages (the code main() runs), timing, GPU memory, reward components per step,
        episode statistics, track-focus weights, GAE / flat-tensor shapes; the PPO loss forward + backward over one
        epoch of minibatches for timing only (no optimizer step, nothing saved)
      - CPU (--cpu 1): the same policy for one CPU-path rollout (the AsyncVectorEnv of --workers make_env processes,
        T = n_steps / workers), for the per-step reward components and episode statistics side by side
    The merged config written by get_args under results/<name>/<algo_idx> is deleted at the end.
'''
import argparse
import os
import shutil
import sys
import time

import numpy as np
import torch

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'installation'))
os.environ.setdefault('F1_TRACK_DIR', os.path.join(HERE, 'installation_1201', 'maps_gen'))

PLANNED = ('--il imitation/17init --sim_override configs/task/sim_override_1202_real.yaml --seed 1 '
           '--collision_cost 5000 --crash_start 5000 --crash_max 10000 --cost_critic 1 --steer_rate_cost 3 '
           '--straight_steer_cost 5 --straight_v_ref 4 --straight_back 1 --straight_curv 0.08 --straight_entry_reset 1 '
           '--straight_heading_cost 0.5 --time_cost 0.1 --wall_cost 5 --lat_cost 0.5 --lat_grip_share 0.9 '
           '--lat_acc_mode path_normal --lap_bonus 20 --lap_bonus_ref_scale 1.12 --lap_bonus_signed 1 --lap_bonus_skip_first 1 '
           '--bay_cost 2 --line_cost 10 --line_cost_end 0 --line_cost_decay_updates 120 --anneal_imitation_with_line 1 '
           '--speed_deficit_cost 0.15 --hard_prob 0.1 --bc_lost_off 1 --bc_steer_weight 15 --kl_guard minibatch_rollback '
           '--lr 2e-5 --lr_end 1e-5 --log_std_steer -3.4 --log_std_speed -2.6 --track_focus 10 --focus_by_group 1 '
           '--short_eval 1 --lost_eval 1 --full_eval 1 --force_start --open_train_share 0.1 --real_train_share 0.2 --short_share 0.3')


def build(extra):
    import train_ppo_s2r as PPO
    sys.argv = ['train_ppo_s2r.py'] + PLANNED.split() + ['--name', 'rollout_check', '--algo_idx', '0'] + extra
    args = PPO.get_args()
    import train_il_s2r as IL
    from easydict import EasyDict
    from algorithm.common.models import Critic
    from utils.env import F1Wrapper
    from utils.vectorize import RunningMeanStd
    st = torch.load(f'results/{args.il}/checkpoint/model.pt', map_location='cpu', weights_only=False)['actor']
    try:
        actor = IL.actor_from_state(st, args)
    except TypeError:                                   # committed train_il_s2r without the lidar-encoder edits
        actor = IL.actor_from_state(st)
    args.hidden_dim = actor.hidden2_units
    actor.log_std.data[:] = torch.tensor([args.log_std_steer, args.log_std_speed])
    rms = RunningMeanStd('agent_obs', args.obs_dim)
    rms.load(f'results/{args.il}/sim2real', required=True)
    P = F1Wrapper.PRIV_DIM
    critic = Critic(EasyDict({**args, 'obs_dim': args.obs_dim + P}))
    critic.initialize()
    ccritic = Critic(EasyDict({**args, 'obs_dim': args.obs_dim + P}))
    ccritic.initialize()
    return PPO, args, actor, rms, critic, ccritic


def summarize(name, comp, steps, done_stats, keys):
    rc = {k: comp[k] / steps for k in keys}
    m = lambda k: float(np.mean([d[k] for d in done_stats])) if done_stats else float('nan')
    print(f'[{name}] {steps} steps, {len(done_stats)} episodes (last 200 kept): crash {m("crash")*100:.0f}% success '
          f'{m("success")*100:.0f}% stuck {m("stuck")*100:.0f}% laps {m("laps"):.2f} speed {m("speed"):.2f} m/s ret {m("ret"):.0f} | '
          'per step: ' + ' '.join(f'{k.replace("_cost", "").replace("_reward", "")} {v:.3f}' for k, v in rc.items()), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gpu_envs', type=int, default=2048)
    ap.add_argument('--gpu_horizon', type=int, default=64)
    ap.add_argument('--gpu_lidar', default='float64')
    ap.add_argument('--rollouts', type=int, default=2)
    ap.add_argument('--cpu', type=int, default=1)
    ap.add_argument('--gpu', type=int, default=1)
    ap.add_argument('--diag_update', type=int, default=0,
                    help='1: after the last rollout, replay the first actor epoch of main() on THROWAWAY copies of the actor and '
                         'its Adam optimizer (nothing kept or saved) and print the KL-guard numbers per minibatch')
    ap.add_argument('--workers', type=int, default=20)
    a = ap.parse_args()
    PPO, args, actor, rms, critic, ccritic = build(['--gpu_envs', str(a.gpu_envs), '--gpu_horizon', str(a.gpu_horizon),
                                                    '--gpu_lidar', a.gpu_lidar])
    from utils.gpu_rollout import GpuRollout, to_device
    from utils.vectorize import RunningMeanStd
    from utils.observation import get_obs_config
    try:
        cfg = PPO.env_config(args)
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        venv = GpuRollout(args, cfg) if a.gpu else None
        print(f'[gpu] env setup {time.time() - t:.0f} s', flush=True)
        if venv is None:
            cpu_rollout(PPO, a, actor, rms)
            return
        to_device(venv.device, (actor, critic, ccritic), ())
        preview_on = bool(get_obs_config(args)['preview']['enabled'])
        base_w = PPO.base_track_weights(args)
        tstat = {}
        venv.call('set_track_weights', *PPO.track_weights(tstat, args.track_focus, base=base_w, by_group=args.focus_by_group)[:2])
        priv_rms, ret_rms = RunningMeanStd('critic_priv', 15), RunningMeanStd('return', 1)
        for r in range(a.rollouts if a.gpu else 0):
            done_stats = []
            venv.set_attr('LINE_COST', args.line_cost)
            torch.cuda.synchronize()
            t = time.time()
            B, comp = venv.rollout(actor, rms, ret_rms, 5000.0, True, PPO.REWARD_KEYS, done_stats, tstat)
            torch.cuda.synchronize()
            t_roll = time.time() - t
            t = time.time()
            w, w0, _ = PPO.track_weights(tstat, args.track_focus, base=base_w, by_group=args.focus_by_group)
            venv.call('set_track_weights', w, w0)
            g = venv.advantages(critic, ccritic, rms, priv_rms, ret_rms, 5000.0, preview_on)
            torch.cuda.synchronize()
            t_adv = time.time() - t
            # loss forward + backward over one epoch (timing only: no optimizer step)
            S, A, LP, ADV, C, R = g['S'], g['A'], g['LP'], g['ADV'], g['C'], g['R']
            n, mb = len(S), args.minibatch
            t = time.time()
            perm = torch.randperm(n, device=S.device)
            for i in range(0, n, mb):
                idx = perm[i:i + mb]
                d = actor(S[idx])
                ratio = torch.exp(d.log_prob(A[idx]).sum(-1) - LP[idx])
                loss = -torch.min(ratio * ADV[idx], ratio.clamp(1 - args.clip, 1 + args.clip) * ADV[idx]).mean() \
                    + ((critic(C[idx]).squeeze(-1) - R[idx]) ** 2).mean()
                loss.backward()
                actor.zero_grad(set_to_none=True)
                critic.zero_grad(set_to_none=True)
            torch.cuda.synchronize()
            t_epoch = time.time() - t
            steps = a.gpu_envs * a.gpu_horizon
            print(f'[gpu rollout {r + 1}] rollout {t_roll:.1f} s ({steps / t_roll:.0f} steps/s), GAE + tensors {t_adv:.1f} s, '
                  f'one PPO epoch fwd+bwd {t_epoch:.1f} s ({(n + mb - 1) // mb} minibatches; x{args.epochs} epochs + KL '
                  f'checks in train) | EV {g["ev"]:.2f} crash EV {g["evc"]:.2f} ret scale {g["r_scale"]:.1f} | '
                  f'S {tuple(S.shape)} C {tuple(C.shape)} BCM {None if g["BCM"] is None else float(g["BCM"].mean()):.3f} '
                  f'| tracks in tstat {len(tstat)} | peak GPU {torch.cuda.max_memory_allocated() / 2**30:.2f} GiB', flush=True)
            summarize(f'gpu rollout {r + 1}', comp, steps, done_stats, PPO.REWARD_KEYS)
        if a.diag_update and a.gpu:
            diag_update(args, actor, g)
            diag_first_step(args, actor, g)
        venv.close()
        del venv
        torch.cuda.empty_cache()
        if a.cpu:
            cpu_rollout(PPO, a, actor.cpu(), rms)
    finally:
        shutil.rmtree('results/rollout_check/0', ignore_errors=True)
        if os.path.isdir('results/rollout_check') and not os.listdir('results/rollout_check'):
            os.rmdir('results/rollout_check')


def diag_update(args, actor, g, n_mb=6):
    '''the first actor epoch of train_ppo_s2r.main (pg + BC, kl_guard) on copies: what the KL guard sees'''
    import copy
    for dev in ('cuda', 'cpu'):
        for lr in (args.lr, args.lr / 10):
            act = copy.deepcopy(actor).to(dev)
            teacher = copy.deepcopy(actor).to(dev)
            params = [p for n, p in act.named_parameters() if 'log_std' not in n]
            opt = torch.optim.Adam(params, lr=lr)
            S, A, LP, ADV = (g[k].to(dev) for k in ('S', 'A', 'LP', 'ADV'))
            BCM = g['BCM'].to(dev) if g['BCM'] is not None else None
            bc_dim = torch.tensor([1.0, args.bc_speed], device=dev)
            with torch.no_grad():
                old = act(S)
            perm = torch.randperm(len(S), device=dev)
            out = []
            for i in range(n_mb):
                idx = perm[i * args.minibatch:(i + 1) * args.minibatch]
                d = act(S[idx])
                ratio = torch.exp(d.log_prob(A[idx]).sum(-1) - LP[idx])
                pg = -torch.min(ratio * ADV[idx], torch.clamp(ratio, 1 - args.clip, 1 + args.clip) * ADV[idx]).mean()
                with torch.no_grad():
                    t_mean = teacher(S[idx]).loc
                m = BCM[idx][:, None] if BCM is not None else 1.0
                w = 1.0 + args.bc_steer_weight * t_mean[:, 0].clamp(-1, 1) ** 2
                bc = (((d.loc - t_mean) ** 2) * bc_dim * torch.stack([w, torch.ones_like(w)], -1) * m).mean()
                loss = pg + args.bc_start * bc
                opt.zero_grad()
                loss.backward()
                gn = float(torch.nn.utils.clip_grad_norm_(params, 0.5))
                opt.step()
                with torch.no_grad():
                    nd = act(S)
                    kl = torch.distributions.kl_divergence(old, nd).sum(-1).mean().item()
                    dmean = (nd.loc - old.loc).abs().mean(0)
                out.append(f'mb{i + 1}: ratio0 {float((ratio - 1).abs().max()):.1e} grad {gn:.2f} KL {kl:.4f} '
                           f'|dmean| steer {float(dmean[0]):.4f} speed {float(dmean[1]):.4f}')
            std = act.log_std.exp().detach().cpu().numpy()
            print(f'[diag {dev} lr {lr:.0e}] std {std} max_kl {args.max_kl} | ' + ' | '.join(out), flush=True)


def diag_first_step(args, actor, g, trials=12):
    '''KL (rollout mean) after the FIRST Adam step of an update, for different first minibatches (fresh copies)'''
    import copy
    S, A, LP, ADV = g['S'], g['A'], g['LP'], g['ADV']
    BCM = g['BCM']
    bc_dim = torch.tensor([1.0, args.bc_speed], device=S.device)
    kls = []
    for t in range(trials):
        act = copy.deepcopy(actor)
        params = [p for n, p in act.named_parameters() if 'log_std' not in n]
        opt = torch.optim.Adam(params, lr=args.lr)
        with torch.no_grad():
            old = act(S)
        idx = torch.randperm(len(S), device=S.device)[:args.minibatch]
        d = act(S[idx])
        ratio = torch.exp(d.log_prob(A[idx]).sum(-1) - LP[idx])
        pg = -torch.min(ratio * ADV[idx], torch.clamp(ratio, 1 - args.clip, 1 + args.clip) * ADV[idx]).mean()
        loss = pg + 0.0 * (((d.loc - old.loc[idx].detach()) ** 2) * bc_dim).mean()     # teacher = actor: BC gradient 0
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 0.5)
        opt.step()
        with torch.no_grad():
            kls.append(torch.distributions.kl_divergence(old, act(S)).sum(-1).mean().item())
    kls = np.array(kls)
    print(f'[diag first Adam step, lr {args.lr:g}, std {act.log_std.exp().detach().cpu().numpy()}] KL after it: min {kls.min():.4f} '
          f'median {np.median(kls):.4f} max {kls.max():.4f}; > max_kl {args.max_kl}: {np.mean(kls > args.max_kl)*100:.0f}% of '
          f'{trials} first minibatches (kl_guard minibatch_rollback rejects it, restores the actor + Adam -> KL 0, no update)',
          flush=True)


def cpu_rollout(PPO, a, actor, rms):
    '''one rollout of the unchanged CPU path (AsyncVectorEnv of make_env workers), same policy, no training'''
    import functools
    import gymnasium as gym
    _, args, _, _, _, _ = build(['--workers', str(a.workers)])
    N = args.workers
    T = args.n_steps // N
    cfg = PPO.env_config(args)
    worker_cfg = [dict(cfg) for _ in range(N)]
    from utils.training_mix import step_budgets
    alloc = step_budgets(args.training_mix, N)
    for c, group in zip(worker_cfg, [g for g, k in alloc.items() for _ in range(k)]):
        c['track_family'] = group
    t = time.time()
    venv = gym.vector.AsyncVectorEnv([functools.partial(PPO.make_env, args.seed * 1000 + i, worker_cfg[i]) for i in range(N)],
                                     context='spawn')
    obs, info = venv.reset(seed=args.seed)
    venv.call('set_track_weights', *PPO.track_weights({}, args.track_focus, base=PPO.base_track_weights(args),
                                                      by_group=args.focus_by_group)[:2])
    print(f'[cpu] {N} workers started in {time.time() - t:.0f} s', flush=True)
    comp = {k: 0.0 for k in PPO.REWARD_KEYS}
    done_stats, ep_len = [], np.zeros(N, int)
    ep_ret, ep_speed = np.zeros(N), np.zeros(N)
    priv = np.stack(list(info['privileged'])).astype(np.float32)
    t = time.time()
    for _ in range(T):
        with torch.no_grad():
            a_ = actor(torch.as_tensor(rms.normalize(obs), dtype=torch.float32)).sample().numpy()
        nobs, rew, term, trunc, info = venv.step(np.clip(a_, -1, 1))
        done = term | trunc
        succ = np.array([bool(info['final_info'][i].get('success', False)) if d else False for i, d in enumerate(done)])
        fail = term & ~trunc & ~succ
        for i in range(N):
            src = info['final_info'][i] if done[i] else {k: info[k][i] for k in PPO.REWARD_KEYS if k in info}
            for k in PPO.REWARD_KEYS:
                comp[k] += float(src.get(k, 0.0))
        ep_speed += priv[:, 2]
        for i in np.where(done)[0]:
            fi = info['final_info'][i]
            done_stats.append(dict(ret=ep_ret[i] + rew[i], len=ep_len[i] + 1, laps=fi.get('lap_count', 0), crash=bool(fail[i]),
                                   success=bool(succ[i]), stuck=bool(fi.get('stuck', False)), speed=ep_speed[i] / (ep_len[i] + 1)))
        ep_ret = np.where(done, 0.0, ep_ret + rew)
        ep_len = np.where(done, 0, ep_len + 1)
        ep_speed = np.where(done, 0.0, ep_speed)
        obs, priv = nobs, np.stack(list(info['privileged'])).astype(np.float32)
    el = time.time() - t
    venv.close()
    print(f'[cpu rollout] {N} workers x {T} steps in {el:.0f} s ({N * T / el:.0f} steps/s, load {os.getloadavg()[0]:.0f})', flush=True)
    summarize('cpu rollout', comp, N * T, done_stats[-200:], PPO.REWARD_KEYS)


if __name__ == '__main__':
    main()
