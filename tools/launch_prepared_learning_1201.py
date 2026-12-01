#!/usr/bin/env python3
"""Verify a prepared run. Learning requires --execute and an explicit scope.

Full-scope readiness cannot silently fall back to an older PPO continuation.
The supervisor enforces the user's fresh-quota <5% stop rule during learning.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from preflight_learning_1201 import ROOT, SRC, verify_manifest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest', default=str(ROOT / 'planning/1127_raceline/preflight_learning_1201.json'))
    p.add_argument('--scope', choices=['full', 'ppo30'], default='full')
    p.add_argument('--execute', action='store_true')
    cli = p.parse_args()
    manifest = json.loads(Path(cli.manifest).read_text())
    verify_manifest(manifest)
    ready = manifest['full_requested_pipeline_ready'] if cli.scope == 'full' else manifest['stored_reference_resume_ready']
    print(json.dumps(dict(scope=cli.scope, ready=ready, training_started=False,
                          pending=manifest['pending']), ensure_ascii=False), flush=True)
    if not ready:
        return 2
    if not cli.execute:
        return 0
    # Recheck quota every <=30s; stale/missing metadata pauses as well. Stop only
    # the learner we started, never unrelated jobs or an existing training run.
    quota = [sys.executable, str(ROOT / 'tools/check_usage_stop_1126.py')]
    if subprocess.run(quota, cwd=ROOT).returncode:
        raise SystemExit('Fresh quota check required before launch')
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', OMP_NUM_THREADS='1',
               OPENBLAS_NUM_THREADS='1', F1_LOC_LOST='0',
               NUMBA_CACHE_DIR='/tmp/codex-training-numba',
               MPLCONFIGDIR='/tmp/codex-training-matplotlib')
    child = subprocess.Popen(manifest['resume']['command'], cwd=SRC, env=env,
                             start_new_session=True)
    interrupted = False
    try:
        while child.poll() is None:
            time.sleep(10)
            if subprocess.run(quota, cwd=ROOT, stdout=subprocess.DEVNULL).returncode:
                interrupted = True
                child.send_signal(signal.SIGINT)
                break
        return child.wait()
    except KeyboardInterrupt:
        interrupted = True
        child.send_signal(signal.SIGINT)
        return child.wait()
    finally:
        if interrupted:
            print('Stopped at quota/interrupt; inspect latest saved resume update before restarting.', flush=True)


if __name__ == '__main__':
    sys.exit(main())
