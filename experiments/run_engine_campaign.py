"""Launch the frozen study with retries for transient Windows file sharing."""

import argparse
import hashlib
import importlib
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "experiments"))

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.storage.codec import dumps
import engine_campaign


def retry_atomic_write(path, text):
    for attempt in range(100):
        try:
            return atomic_write(path, text)
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 99:
                raise
            time.sleep(.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument("mode", choices=("campaign", "baselines", "review"))
    args, remaining = parser.parse_known_args()
    modules = {"campaign": "engine_campaign", "baselines": "precompute_development",
               "review": "precompute_review"}
    if args.mode == "campaign":
        destination = argparse.ArgumentParser(add_help=False)
        destination.add_argument("--output", default=str(ROOT / "experiments/output/engine-optimization"))
        output, _ = destination.parse_known_args(remaining)
        folder = Path(output.output).resolve()
    else:
        folder = Path(remaining[0]).resolve()
    audit = {"mode": args.mode, "launcher": Path(__file__).name,
             "launcher_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             "source_hash": implementation_hash(), "recipe_hash": engine_campaign.recipe_hash(),
             "purpose": "Retry unchanged atomic writes on Windows sharing errors only"}
    retry_atomic_write(folder / f"runtime-launcher-{args.mode}.json", dumps(audit))
    engine_campaign.atomic_write = retry_atomic_write
    sys.argv = [sys.argv[0], *remaining]
    importlib.import_module(modules[args.mode]).main()


if __name__ == "__main__":
    main()
