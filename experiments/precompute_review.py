"""Use spare workers for the existing D2 300-person review condition."""

import argparse
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))

import engine_campaign
from precompute_development import execute_shared
from safeflow.application.experiment import atomic_write, implementation_hash, _output_lock
from safeflow.storage.codec import dumps, loads


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("campaign")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    campaign = Path(args.campaign).resolve()
    identity = loads((campaign / "identity.json").read_text(encoding="utf-8"))
    if identity["source_hash"] != implementation_hash() or identity["recipe_hash"] != engine_campaign.recipe_hash():
        raise ValueError("复核预计算与冻结源代码或实验设计不一致")
    selection = loads((campaign / "parameter-selection.json").read_text(encoding="utf-8"))
    acceptable = sorted((item for item in selection if item["passed"]),
                        key=lambda item: sum(row["t100_s_mean_relative"] for row in item["conditions"]))
    if not acceptable:
        raise ValueError("参数扫描没有可复核候选")
    scan = loads((campaign / "scan/manifest.json").read_text(encoding="utf-8"))
    selected = {item["variant"] for item in acceptable[:2]}
    variants = [variant for variant in scan["variants"] if variant[0] == "A" or variant[0] in selected]
    cases = [case for case in identity["conditions"] if case["condition_id"] == "E5-300"]
    output = campaign / "review-precompute"
    output.mkdir(exist_ok=True)
    identity = dict(identity, workers=args.workers,
                    auxiliary_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    purpose="Existing D2 review inputs only, shared cache, no additional independent samples")
    engine_campaign.execute = execute_shared
    with _output_lock(output):
        atomic_write(output / "identity.json", dumps(identity))
        engine_campaign.run_stage(output, "candidates-d2", cases, list(range(10020, 10030)),
                                  variants, campaign / "calibrations/width-1.0.json",
                                  identity["source_hash"], args.workers)


if __name__ == "__main__":
    main()
