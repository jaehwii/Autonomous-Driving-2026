"""Transfer a policy across observation layouts, normalizers and LiDAR embeddings."""
import os
import numpy as np
import torch
from ruamel.yaml import YAML
from easydict import EasyDict
from algorithm.common.models import LIDAR_EMBED_DIM
from .observation import get_obs_config
from .vectorize import RunningMeanStd


def columns(args):
    cfg = get_obs_config(EasyDict(args))
    names = ['lidar/%d' % i for i in range(cfg['lidar']['num_beams'])]
    if cfg['speed']['enabled']:
        names += ['speed']
    names += ['history/%d/%s' % (i, key) for i in range(cfg['history']['length']) for key in ('steer', 'speed')]
    if cfg['speed_limit']['enabled']:
        names += ['speed_cap']
    pv = cfg['preview']
    if pv['enabled']:
        names += ['preview/e_y', 'preview/e_psi']
        names += ['preview/curv/%g' % x for x in pv['curv_ahead']]
        names += ['preview/speed/%g' % x for x in pv['speed_ahead']]
        names += ['preview/valid']
    if len(names) != args['obs_dim'] or len(set(names)) != len(names):
        raise ValueError('invalid observation column names')
    return names


def _observation_weight(state):
    """Express the actor's first affine layer over the original observation columns."""
    weight = state['fc1.weight']
    encoder = state.get('lidar_encoder.weight')
    if encoder is None:
        return weight
    latent_dim = encoder.shape[0]
    return torch.cat((weight[:, :latent_dim] @ encoder, weight[:, latent_dim:]), dim=1)


def expand_state(old_state, old_names, new_names, old_mean, old_var, new_mean, new_var, *,
                 lidar_embedding=None):
    """Rebase the policy onto new normalization and optionally factor its LiDAR weights."""
    if set(old_names) - set(new_names):
        raise ValueError('transfer would drop existing input features')
    state = {k: v.detach().clone() for k, v in old_state.items()}
    weight = _observation_weight(state)
    had_encoder = state.pop('lidar_encoder.weight', None) is not None
    new_w = weight.new_zeros((weight.shape[0], len(new_names)))
    new_b = state['fc1.bias']
    old_std, new_std = np.sqrt(np.asarray(old_var) + 1e-8), np.sqrt(np.asarray(new_var) + 1e-8)
    for j, name in enumerate(old_names):
        k = new_names.index(name)
        new_w[:, k] = weight[:, j] * float(new_std[k] / old_std[j])
        new_b += weight[:, j] * float((new_mean[k] - old_mean[j]) / old_std[j])
    if lidar_embedding is None:
        lidar_embedding = had_encoder
    if lidar_embedding:
        lidar_beams = sum(name.startswith('lidar/') for name in new_names)
        # Keep the strongest components of the already-trained LiDAR-to-hidden map.
        left, singular, right = torch.linalg.svd(new_w[:, :lidar_beams], full_matrices=False)
        rank = min(LIDAR_EMBED_DIM, singular.numel())
        encoder = new_w.new_zeros((LIDAR_EMBED_DIM, lidar_beams))
        encoder[:rank] = right[:rank]
        lidar_weight = new_w.new_zeros((weight.shape[0], LIDAR_EMBED_DIM))
        lidar_weight[:, :rank] = left[:, :rank] * singular[:rank]
        state['lidar_encoder.weight'] = encoder
        new_w = torch.cat((lidar_weight, new_w[:, lidar_beams:]), dim=1)
    state['fc1.weight'] = new_w
    return state


def _add_hidden_layer(state, actor):
    """Seed a three-layer actor from the most influential units of a two-layer actor."""
    target = {key: value.clone() for key, value in actor.state_dict().items()}
    first_scores = state['fc1.weight'].norm(dim=1) * state['fc2.weight'].norm(dim=0)
    first = first_scores.topk(min(actor.fc1.out_features, first_scores.numel())).indices
    second_scores = state['fc_mean.weight'].norm(dim=0)
    second = second_scores.topk(min(actor.fc2.out_features, second_scores.numel())).indices
    n_first, n_second = first.numel(), second.numel()
    n_third = min(actor.fc3.out_features, n_second)

    target['fc1.weight'][:n_first] = state['fc1.weight'][first]
    target['fc1.bias'][:n_first] = state['fc1.bias'][first]
    target['fc2.weight'][:n_second].zero_()
    target['fc2.weight'][:n_second, :n_first] = state['fc2.weight'][second][:, first]
    target['fc2.bias'][:n_second] = state['fc2.bias'][second]
    target['fc3.weight'][:n_third].zero_()
    indices = torch.arange(n_third)
    target['fc3.weight'][indices, indices] = 1
    target['fc3.bias'][:n_third].zero_()
    target['fc_mean.weight'].zero_()
    target['fc_mean.weight'][:, :n_third] = state['fc_mean.weight'][:, second[:n_third]]
    for key in ('fc_mean.bias', 'log_std', 'my_log_std', 'lidar_encoder.weight'):
        if key in state:
            target[key] = state[key]
    return target


def initialize(actor, args, rms, source, observations):
    with open(os.path.join(source, 'backup/f1tenth.yaml')) as config:
        old_cfg = YAML().load(config)
    old_rms = RunningMeanStd('agent_obs', old_cfg['obs_dim'])
    old_rms.load(os.path.join(source, 'sim2real'), required=True)
    checkpoint = os.path.join(source, 'checkpoint/model.pt')
    if os.path.isfile(checkpoint):
        old_state = torch.load(checkpoint, map_location='cpu')['actor']
    else:
        old_state = torch.load(os.path.join(source, 'sim2real/actor.pt'), map_location='cpu',
                               weights_only=False).state_dict()
    rms.update(observations)
    before, after = columns(old_cfg), columns(args)
    lidar_embedding = actor.lidar_encoder is not None
    state = expand_state(old_state, before, after, old_rms.mean, old_rms.var, rms.mean, rms.var,
                         lidar_embedding=lidar_embedding)
    # Measure the input transfer before adapting the hidden layers.
    sample = np.asarray(observations[:512], np.float32)
    idx = [after.index(n) for n in before]
    old_z = (sample[:, idx] - old_rms.mean) / np.sqrt(old_rms.var + 1e-8)
    new_z = rms.normalize(sample)
    old_y = torch.as_tensor(old_z, dtype=torch.float32) @ _observation_weight(old_state).T + old_state['fc1.bias']
    new_y = torch.as_tensor(new_z, dtype=torch.float32) @ _observation_weight(state).T + state['fc1.bias']
    error = float(torch.max(torch.abs(old_y - new_y)))
    compressing = lidar_embedding and 'lidar_encoder.weight' not in old_state
    if not np.isfinite(error) or (not compressing and error > 2e-4):
        raise ValueError('policy transfer equivalence failed: %g' % error)
    expanding_hidden = actor.fc3 is not None and 'fc3.weight' not in state
    if expanding_hidden:
        state = _add_hidden_layer(state, actor)
    actor.load_state_dict(state)
    return dict(source=source, old_dim=len(before), new_dim=len(after),
                added=[n for n in after if n not in before], first_layer_max_error=error,
                expanded_hidden_layers=expanding_hidden)
