'''
    train_il_s2r.py with the BC step and the evaluations on the GPU (actor-architecture comparison, 12/03).

    Run from src/f1tenth, with every train_il_s2r.py option plus:

        python -u tools_gpu/il_gpu.py --name arch --algo_idx 1 [train_il_s2r options] \
            [--hidden_dims 512,512,512] [--expert_data results/arch/1/data/round000.npz] [--gpu_eval 1]

    - BC (train_bc): the same loss, batches and schedule, with the data and the actor on the GPU (float16 storage
      as on the CPU). The actor goes back to the CPU afterwards, so saving / collection are unchanged.
    - Evaluations: utils/gpu_eval.GpuEvaluator (same jobs, seeds and result rows as IL.evaluate; one GpuEvaluator
      per distinct track list, built on first use). --gpu_eval 0 keeps the CPU eval workers.
    - Collection (expert DART round, DAgger rounds) stays on the CPU workers: the expert is CPU code.
    - --hidden_dims: actor hidden widths (2 or 3 layers), e.g. 512,512,512 with --lidar_embedding.
    - --expert_data: reuse an earlier run's expert round (round000.npz) instead of collecting it again, so every
      architecture learns from exactly the same expert data.

    train_il_s2r.py itself is not modified (its working tree holds other uncommitted changes); the functions are
    replaced on the module before main() runs. Rollout workers rebuild the actor with actor_from_state, which
    reads the widths from the weights, so they need no patch.
'''
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)

import numpy as np
import torch


def _own_args():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument('--hidden_dims', default=None, help='comma-separated actor hidden widths, e.g. 512,512,512')
    p.add_argument('--expert_data', default=None, help='round000.npz to reuse as the expert round')
    p.add_argument('--gpu_eval', type=int, default=1)
    p.add_argument('--gpu_lidar', default='float64', choices=['float64', 'float32'])
    p.add_argument('--gpu_bank_cache', default='results/gpu_bank_cache')
    p.add_argument('--bc_device', default='cuda')
    own, rest = p.parse_known_args()
    sys.argv = [sys.argv[0]] + rest
    return own


OWN = _own_args()
import train_il_s2r as IL                         # noqa: E402

HIDDEN = tuple(int(x) for x in OWN.hidden_dims.split(',')) if OWN.hidden_dims else None
if HIDDEN is not None and len(HIDDEN) not in (2, 3):
    raise SystemExit('--hidden_dims: 2 or 3 widths')
DEV = torch.device(OWN.bc_device)

_make_actor = IL.make_actor


def make_actor(args, *, hidden_dims=None):
    return _make_actor(args, hidden_dims=hidden_dims if hidden_dims is not None else HIDDEN)


IL.make_actor = make_actor


def train_bc(args, actor, O, Y, rms, grad_steps, lr, Nn=None):
    '''IL.train_bc on DEV: same loss terms (weighted MSE, steer focus, CAPS spatial / temporal), batches and schedule'''
    if args.get('replay_file'):
        raise SystemExit('tools_gpu/il_gpu.py: --replay_file is not supported (use train_il_s2r.py)')
    torch.set_num_threads(args.bc_threads)
    X = torch.empty((len(O), O.shape[1]), dtype=torch.float16)
    for i in range(0, len(O), 500_000):
        X[i:i + 500_000] = torch.as_tensor(rms.normalize(O[i:i + 500_000].astype(np.float32)), dtype=torch.float16)
    X = X.to(DEV)
    T = torch.as_tensor(Y, dtype=torch.float32, device=DEV)
    n = len(X)
    perm = torch.randperm(n, device=DEV)
    nval = max(2000, n // 50)
    val, tr = perm[:nval], perm[nval:]
    nxt = torch.as_tensor(np.where(Nn[:-1])[0], device=DEV) if (Nn is not None and args.caps_t > 0) else None
    w = torch.tensor([IL.STEER_LOSS_WEIGHT, 1.0], device=DEV)
    from utils.observation import get_obs_config
    oc = get_obs_config(args)
    h0 = oc['lidar']['num_beams'] + (1 if oc['speed']['enabled'] else 0)
    hist = slice(h0, h0 + 2 * oc['history']['length'])
    actor.to(DEV)
    opt = torch.optim.Adam(actor.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=grad_steps, eta_min=lr * 0.05)
    focus = float(args.get('il_steer_focus', 0.0))
    actor.train()
    t0 = time.time()
    vl = float('nan')
    for it in range(1, grad_steps + 1):
        idx = tr[torch.randint(len(tr), (args.batch,), device=DEV)]
        xb = X[idx].float()
        targets = T[idx]
        if args.hist_noise > 0:
            xb[:, hist] += args.hist_noise * torch.randn_like(xb[:, hist])
        out = actor(xb).loc
        weights = w.expand(len(targets), -1).clone()
        if focus:
            weights[:, 0] *= 1.0 + focus * targets[:, 0].square()
        loss = ((out - targets) ** 2 * weights).mean()
        if args.caps_s > 0:
            noisy = actor(xb + args.caps_sigma * torch.randn_like(xb)).loc
            loss = loss + args.caps_s * ((noisy - out) ** 2).mean()
        if nxt is not None:
            j = nxt[torch.randint(len(nxt), (args.batch // 2,), device=DEV)]
            diff = (actor(X[j + 1].float()).loc - actor(X[j].float()).loc).square()
            if focus:
                diff[:, 0] /= 1.0 + focus * T[j, 0].square()
            loss = loss + args.caps_t * diff.mean()
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(actor.parameters(), args.max_grad_norm)
        opt.step()
        sched.step()
        if it % 2000 == 0 or it == grad_steps:
            with torch.no_grad():
                vl = sum(((actor(X[v].float()).loc - T[v]) ** 2 * w).sum().item()
                         for v in val.split(65536)) / (2 * len(val))
            el = time.time() - t0
            print(f'    [bc gpu] step {it}/{grad_steps} train {loss.item():.5f} val {vl:.5f} | '
                  f'elapsed {IL._hms(el)} | ETA {IL._hms(el / it * (grad_steps - it))} | '
                  f'total {IL._hms(time.time() - IL.T_START)}', flush=True)
    actor.eval()
    actor.cpu()
    del X, T
    torch.cuda.empty_cache()
    return vl


IL.train_bc = train_bc

if OWN.gpu_eval:
    _evaluators = {}

    def evaluate(args, policy, tracks, mode='eval', settings=IL.EVAL_SETTINGS):
        from utils.gpu_eval import GpuEvaluator
        key = tuple(sorted(os.path.abspath(t) for t in tracks))
        if key not in _evaluators:
            template = IL.actor_from_state(IL.portable_policy(policy)[0])
            _evaluators[key] = GpuEvaluator([list(key)], template, lidar_dtype=getattr(torch, OWN.gpu_lidar),
                                            bank_cache=OWN.gpu_bank_cache or None)
        return _evaluators[key].evaluate(args, IL.portable_policy(policy), tracks, mode, settings)

    IL.evaluate = evaluate

if OWN.expert_data:
    _collect = IL.collect

    def collect(args, n_steps, policy, beta, dart_std, tracks, round_idx):
        if round_idx != 0 or policy is not None:
            return _collect(args, n_steps, policy, beta, dart_std, tracks, round_idx)
        with np.load(OWN.expert_data) as z:
            O, Y, Nn = z['O'].astype(np.float32), z['Y'], z['N']
        print(f'[expert data] {len(O)} steps reused from {OWN.expert_data}', flush=True)
        return O, Y, [(True, float('nan'), None, 'reused')], Nn

    IL.collect = collect

if __name__ == '__main__':
    print(f'[il_gpu] hidden_dims {HIDDEN or "train_il_s2r default"} | BC on {DEV} | '
          f'eval on {"GPU" if OWN.gpu_eval else "CPU workers"} | expert data {OWN.expert_data or "collected"}', flush=True)
    IL.main()
