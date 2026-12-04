"""Networks of train_rma_gpu.py (a module of their own, so saved checkpoints load from any script)."""
import copy

import torch
import torch.nn as nn


def expand_actor(actor, extra):
    '''copy of `actor` (algorithm.common.models.Actor) with `extra` more inputs, zero weights on them'''
    big = copy.deepcopy(actor)
    fc = actor.fc1
    new = nn.Linear(fc.in_features + extra, fc.out_features)
    with torch.no_grad():
        new.weight.zero_()
        new.weight[:, :fc.in_features] = fc.weight
        new.bias.copy_(fc.bias)
    big.fc1 = new
    big.obs_dim = fc.in_features + extra
    return big


class Encoder(nn.Module):
    '''mu: extrinsics -> z (bounded)'''
    def __init__(self, n_in, z_dim, hidden=64):
        super().__init__()
        self.net = nn.Sequential(nn.Linear(n_in, hidden), nn.ELU(), nn.Linear(hidden, hidden), nn.ELU(),
                                 nn.Linear(hidden, z_dim), nn.Tanh())

    def forward(self, e):
        return self.net(e)


class Adaptation(nn.Module):
    '''phi: (normalized observation + command) history [n, H, D] -> z_hat (RMA: per-step projection + temporal convs)'''
    def __init__(self, n_in, z_dim, hist):
        super().__init__()
        self.proj = nn.Sequential(nn.Linear(n_in, 64), nn.ELU(), nn.Linear(64, 32), nn.ELU())
        self.conv = nn.Sequential(nn.Conv1d(32, 32, 8, stride=4), nn.ELU(), nn.Conv1d(32, 32, 5, stride=1), nn.ELU(),
                                  nn.Conv1d(32, 32, 5, stride=1), nn.ELU())
        with torch.no_grad():
            n = self.conv(torch.zeros(1, 32, hist)).numel()
        self.out = nn.Sequential(nn.Flatten(), nn.Linear(n, z_dim), nn.Tanh())

    def forward(self, h):
        x = self.proj(h).transpose(1, 2)            # [n, 32, H]
        return self.out(self.conv(x))
