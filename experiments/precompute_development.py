"""Prepare D2 reference policies while candidate searches run independently."""

import argparse
import ctypes
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))

import engine_campaign
from engine_campaign import execute, run_stage
from safeflow.application.experiment import atomic_write, implementation_hash, _output_lock
from safeflow.storage.codec import dumps, loads


def execute_shared(job):
    job = dict(job)
    campaign = Path(job["calibration"]).parents[1]
    job["cache_dir"] = str(campaign / "result-cache")
    job["cancel_path"] = str(campaign / "CANCEL")
    return execute(job)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if sys.platform == "win32":
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        kernel.SetPriorityClass.restype = ctypes.c_int
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)
    campaign = Path(args.campaign).resolve()
    identity = loads((campaign / "identity.json").read_text(encoding="utf-8"))
    if identity["source_hash"] != implementation_hash() or identity["recipe_hash"] != engine_campaign.recipe_hash():
        raise ValueError("D2 参考预计算与冻结源代码或实验设计不一致")
    output = campaign / "development-precompute"
    output.mkdir(exist_ok=True)
    identity = dict(identity, workers=args.workers,
                    auxiliary_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    purpose="D2 reference cache only, reuse verified identical inputs, no additional independent samples")
    atomic_write(output / "identity.json", dumps(identity))
    engine_campaign.execute = execute_shared
    with _output_lock(output):
        run_stage(output, "baselines-d2", identity["conditions"], list(range(10020, 10030)),
                  [("A", "nearest", {}), ("B1", "B-v1", {})],
                  campaign / "calibrations/width-1.0.json", identity["source_hash"], args.workers)


if __name__ == "__main__":
    main()
