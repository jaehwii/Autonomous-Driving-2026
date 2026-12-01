#!/usr/bin/env python3
"""Audit PPO30 resume dependencies without running learner updates.

This deliberately reports separate readiness for stored-reference PPO30 and
the user's complete racing/traffic/localization objective.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
SRC = ROOT / 'src/f1tenth'
sys.path[:0] = [str(SRC), str(SRC / 'installation')]


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(2 ** 20), b''):
            h.update(block)
    return h.hexdigest()


def verify_manifest(manifest):
    for row in manifest['files']:
        path = ROOT / row['path']
        if not path.is_file() or sha(path) != row['sha256']:
            raise ValueError('Missing or changed dependency: ' + row['path'])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output', required=True)
    cli = ap.parse_args()
    output = Path(cli.output).resolve()
    os.chdir(SRC)
    import numpy as np
    import torch
    import train_il_s2r as il
    import train_ppo_s2r as train
    from easydict import EasyDict
    from utils.training_mix import groups_for, hall_split
    from utils.vectorize import RunningMeanStd
    from utils.ppo_retention import RetentionCache
    from utils.track_gen import require_fresh_variants
    from utils.line_guidance import check_resume, coefficient
    from eval_open_space import require_fresh_open_train

    with tempfile.TemporaryDirectory(prefix='ppo30-preflight-') as temp:
        argv_path = Path(temp) / 'resume.json'
        subprocess.run([sys.executable, str(ROOT / 'tools/prepare_ppo30_resume_1128.py'),
                        '--output', str(argv_path)], check=True, cwd=ROOT,
                       stdout=subprocess.DEVNULL)
        resume = json.loads(argv_path.read_text())
    args = il.get_args(['--task_config', 'results/ppo_s2r/30/backup/f1tenth.yaml'])
    saved = json.loads(Path('results/ppo_s2r/30/backup/ppo_args.json').read_text())
    args.update(saved)
    ckpath = Path(resume['artifacts']['checkpoint']['path'])
    state = torch.load(ckpath, map_location='cpu', weights_only=False)
    check_resume(state['args'], args)
    for k, value in state['args'].items():
        if k not in ('resume', 'device') and isinstance(value, (str, int, float, bool)):
            if args.get(k) != value:
                raise ValueError('Checkpoint/launch scalar mismatch: ' + k)
    for key in ('actor', 'teacher', 'critic', 'ccritic', 'opt_actor', 'opt_critic',
                'opt_ccritic', 'retention', 'np_rng', 'torch_rng', 'priv_rms', 'ret_rms'):
        if key not in state or state[key] is None:
            raise ValueError('Incomplete checkpoint: ' + key)
    def finite(value):
        if isinstance(value, torch.Tensor):
            if not torch.isfinite(value).all():
                raise ValueError('Nonfinite tensor in checkpoint')
        elif isinstance(value, dict):
            for item in value.values(): finite(item)
        elif isinstance(value, (list, tuple)):
            for item in value: finite(item)
    for key in ('actor', 'teacher', 'critic', 'ccritic', 'opt_actor', 'opt_critic', 'opt_ccritic'):
        finite(state[key])
    for key in ('res', 'worst', 'open_res', 'short_res', 'hall_res', 'real_res'):
        if not state['il'].get(key):
            raise ValueError('Missing original IL evaluation baseline: ' + key)

    regular = il.list_variants(il.MAPS)
    require_fresh_variants(regular)
    require_fresh_open_train(train.open_train_tracks())
    groups = groups_for(args, [p for p in regular if il.HOLDOUT not in p])
    train_paths = [Path(p).resolve() for paths in groups.values() for p in paths]
    hall_train, hall_holdout = hall_split()
    if set(hall_train) & set(hall_holdout):
        raise ValueError('Hall holdout leakage')
    rms = RunningMeanStd('agent_obs', args.obs_dim)
    rms.load('results/' + args.il + '/sim2real', required=True)
    if not np.isfinite(rms.mean).all() or not np.isfinite(rms.var).all() or (rms.var < 0).any():
        raise ValueError('Invalid actor normalizer')
    retention = RetentionCache(args, rms, args.retention_file, args.retention_manifest,
                               list(map(str, train_paths)), minibatch=args.minibatch,
                               share=args.retention_share, seed=args.seed + 1126)
    retention.load_state_dict(state['retention'])
    actor = il.actor_from_state(state['actor'])
    with torch.no_grad():
        prediction = actor(torch.zeros((1, args.obs_dim))).loc
    if prediction.shape != (1, 2) or not torch.isfinite(prediction).all():
        raise ValueError('Actor interface failed')

    # Include evaluation maps, frozen normalizers and code, not just the learner's
    # CLI options. Any later drift invalidates this readiness snapshot.
    paths = {SRC / row['path'] for row in resume['artifacts'].values()}
    paths.update(train_paths)
    paths.update(Path(p).resolve() for p in hall_holdout)
    paths.update(Path(p).resolve() for p in regular)
    from utils.track_short import short_tracks
    paths.update(Path(p).resolve() for p in short_tracks(True))
    open_eval=list((SRC / 'installation/maps_open_test' / args.open_level).glob('*.npz'))
    if not open_eval:
        raise ValueError('Missing open-space evaluation cohort')
    paths.update(open_eval)
    paths.add(SRC / ('results/' + args.il + '/checkpoint/model.pt'))
    paths.add(SRC / ('results/' + args.il + '/sim2real/agent_obs_scale.pkl'))
    paths.update((SRC / 'utils').glob('*.py'))
    paths.update((SRC / 'algorithm').rglob('*.py'))
    paths.update((SRC / 'installation/f1tenth_gym').rglob('*.py'))
    paths.update(SRC / p for p in ('train_ppo_s2r.py', 'train_il_s2r.py', 'eval_open_space.py'))
    paths.add(SCRIPT)
    paths.update(ROOT / 'tools' / name for name in (
        'prepare_ppo30_resume_1128.py', 'launch_prepared_learning_1201.py',
        'check_usage_stop_1126.py'))
    files = [dict(path=str(p.resolve().relative_to(ROOT)), sha256=sha(p)) for p in sorted(paths)]
    report = dict(schema=1, observed_utc=datetime.now(timezone.utc).isoformat(),
                  training_started=False, stored_reference_resume_ready=True,
                  full_requested_pipeline_ready=False,
                  checkpoint=dict(update=state['update'], steps=state['total'],
                                  sha256=sha(ckpath)),
                  next_line_coefficient=coefficient(args.line_cost, args.line_cost_end,
                      args.line_cost_decay_updates, state['update'], state['actor_start']),
                  train_counts={k: len(v) for k, v in groups.items()},
                  training_mix=dict(args.training_mix), files=files,
                  resume=resume,
                  pending=['Validated optimized references across map families',
                           'Traffic and fixed-nominal-map physical wall drift in learner rollouts',
                           'Actual scan-localizer loss/reacquisition in learner rollouts and selection gates'],
                  qualification='Read-only restart audit; no gradients, optimizer steps or checkpoint writes. Full objective remains gated.')
    verify_manifest(report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('stored_reference_resume_ready',
                     'full_requested_pipeline_ready', 'checkpoint', 'train_counts')}))


if __name__ == '__main__':
    main()
