import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import torch
from easydict import EasyDict

import train_il_s2r as IL
from utils.policy_transfer import columns, expand_state, initialize
from utils.vectorize import RunningMeanStd


class LidarEmbeddingTests(unittest.TestCase):
    TASK_CONFIG = 'configs/task/f1tenth_preview_1201.yaml'

    def setUp(self):
        with patch.dict('os.environ'):
            self.args = IL.get_args([
                '--task_config', self.TASK_CONFIG,
                '--hidden_dim', '64', '--lidar_embedding',
            ])
            self.deep_args = IL.get_args(['--lidar_embedding'])

    def test_default_embedding_has_three_hidden_layers_and_restores_their_widths(self):
        actor = IL.make_actor(self.deep_args)
        self.assertEqual(
            [tuple(layer.weight.shape) for layer in (actor.fc1, actor.fc2, actor.fc3, actor.fc_mean)],
            [(256, 76), (512, 256), (256, 512), (2, 256)],
        )
        obs = torch.randn(3, 132)
        policy = IL.portable_policy((actor.state_dict(), None, None))
        restored = IL.actor_from_state(policy[0], self.args)
        torch.testing.assert_close(restored(obs).mean, actor(obs).mean)
        restored(obs).mean.square().sum().backward()
        self.assertGreater(restored.fc3.weight.grad.norm().item(), 0.0)

    def test_warm_start_adds_a_hidden_layer_to_a_legacy_policy(self):
        legacy = IL.make_actor(EasyDict(self.args, lidar_embedding=False, hidden_dim=512))
        del legacy.fc3
        del legacy.lidar_encoder
        actor = IL.make_actor(self.deep_args)
        observations = np.random.default_rng(0).normal(size=(32, 132)).astype(np.float32)
        with tempfile.TemporaryDirectory() as path:
            source = Path(path)
            (source / 'backup').mkdir()
            (source / 'sim2real').mkdir()
            (source / 'backup/f1tenth.yaml').write_text(Path(self.TASK_CONFIG).read_text())
            RunningMeanStd('agent_obs', 132).save(source / 'sim2real')
            torch.save(legacy, source / 'sim2real/actor.pt')
            rms = RunningMeanStd('agent_obs', 132)
            report = initialize(actor, self.deep_args, rms, source, observations)

        self.assertTrue(report['expanded_hidden_layers'])
        self.assertTrue(torch.equal(actor.fc3.weight, torch.eye(256, 512)))
        output = actor(torch.as_tensor(rms.normalize(observations), dtype=torch.float32)).mean
        self.assertTrue(torch.isfinite(output).all())

        restored = IL.actor_from_state(legacy.state_dict(), self.deep_args)
        self.assertIsNone(restored.fc3)
        obs = torch.from_numpy(observations)
        torch.testing.assert_close(restored(obs).mean, legacy(obs).mean)

    def test_actor_embeds_lidar_and_keeps_the_other_columns(self):
        actor = IL.make_actor(self.args)
        actor.initialize()
        self.assertEqual((actor.lidar_encoder.in_features, actor.lidar_encoder.out_features), (88, 32))
        obs = torch.randn(3, 132)
        fc1_inputs = []
        with actor.fc1.register_forward_pre_hook(lambda module, inputs: fc1_inputs.append(inputs[0])):
            actor(obs).mean.square().sum().backward()

        self.assertEqual(fc1_inputs[0].shape, (3, 76))
        torch.testing.assert_close(fc1_inputs[0][:, 32:], obs[:, 88:])
        self.assertGreater(actor.lidar_encoder.weight.grad.norm().item(), 0.0)

        policy = IL.portable_policy((actor.state_dict(), None, None))
        restored = IL.actor_from_state(policy[0], self.args)
        torch.testing.assert_close(restored(obs).mean, actor(obs).mean)
        export = io.BytesIO()
        torch.save(restored, export)
        export.seek(0)
        deployed = torch.load(export, weights_only=False)
        torch.testing.assert_close(deployed(obs[0]).mean, actor(obs[0]).mean)

    def test_legacy_actor_and_low_rank_transfer(self):
        legacy = IL.make_actor(EasyDict(self.args, lidar_embedding=False))
        del legacy.lidar_encoder  # old pickled actors lack this attribute
        obs = torch.randn(6, 132)
        legacy_state = legacy.state_dict()
        restored = IL.actor_from_state(legacy_state, self.args)
        torch.testing.assert_close(restored(obs).mean, legacy(obs).mean)

        names = columns(self.args)
        mean, var = np.zeros(132), np.ones(132)
        state = expand_state(legacy_state, names, names, mean, var, mean, var, lidar_embedding=True)
        encoded = IL.actor_from_state(state, self.args)
        torch.testing.assert_close(encoded.fc1.weight[:, 32:], legacy.fc1.weight[:, 88:])
        torch.testing.assert_close(encoded.fc2.weight, legacy.fc2.weight)
        lidar_weight = legacy.fc1.weight[:, :88].detach()
        residual = lidar_weight - encoded.fc1.weight[:, :32] @ encoded.lidar_encoder.weight
        torch.testing.assert_close(residual.norm(), torch.linalg.svdvals(lidar_weight)[32:].norm())

    def test_existing_embedding_can_be_rebased(self):
        actor = IL.make_actor(self.args)
        names = columns(self.args)
        old_mean, old_var = np.zeros(132), np.ones(132)
        new_mean, new_var = np.linspace(-1, 1, 132), np.linspace(.5, 2, 132)
        state = expand_state(actor.state_dict(), names, names, old_mean, old_var, new_mean, new_var)
        restored = IL.actor_from_state(state, self.args)
        obs = np.random.default_rng(0).normal(size=(12, 132))
        old_obs = torch.tensor((obs - old_mean) / np.sqrt(old_var + 1e-8), dtype=torch.float32)
        new_obs = torch.tensor((obs - new_mean) / np.sqrt(new_var + 1e-8), dtype=torch.float32)
        torch.testing.assert_close(restored(new_obs).mean, actor(old_obs).mean)
