"""Check an unpacked delivery against frozen source and native results."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import platform
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
try:
    from ctypes.util import dllist
except ImportError:
    from native_compat import dllist

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import run_continuous_headless
from safeflow.continuous.codec import result_from_dict
from safeflow.continuous.native_backend import runtime_info
from safeflow.storage.codec import dumps, loads


def verify_local_runtime(root, executable, loaded_libraries):
    runtime = root / "runtime"
    assets = root / "runtime-assets.json"
    if Path(executable).resolve().parent != runtime.resolve() or not assets.exists():
        return []
    libraries = {Path(name).name.casefold(): Path(name).resolve()
                 for name in loaded_libraries if name}
    verified = []
    for description in loads(assets.read_text(encoding="utf-8")).get("app_local", ()):
        expected = (runtime / description["filename"]).resolve()
        actual = libraries.get(expected.name.casefold())
        if actual != expected:
            raise RuntimeError(f"运行库未从交付目录加载 {description['filename']}")
        digest = hashlib.sha256(actual.read_bytes()).hexdigest()
        if digest != description["sha256"]:
            raise RuntimeError(f"运行库摘要不一致 {description['filename']}")
        verified.append({"filename": description["filename"], "loaded_from": str(actual), "sha256": digest})
    return verified


def verify_case(payload):
    name, encoded = payload
    reference = result_from_dict(loads(encoded))
    start = time.perf_counter()
    actual = run_continuous_headless(reference.scenario, reference.config)
    return {"case": name, "matches": actual.logical_digest == reference.logical_digest,
            "status": actual.status, "remaining": actual.metrics.remaining_count,
            "wall_seconds": time.perf_counter() - start,
            "reference_digest": reference.logical_digest, "actual_digest": actual.logical_digest,
            "native_library": runtime_info()}


def main():
    parser = argparse.ArgumentParser(description="核对交付包与源码运行的一致性")
    parser.add_argument("--full", action="store_true", help="运行全部压力样例，约需数分钟")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--output", default=str(ROOT / "experiments/output/package-verification/report.json"))
    args = parser.parse_args()
    if not 1 <= args.workers <= 14:
        raise ValueError("核验进程数应在 1—14 之间")
    source_hash = implementation_hash()
    delivery = ROOT / "delivery-manifest.json"
    if delivery.exists():
        inventory = loads(delivery.read_text(encoding="utf-8"))
        if inventory["engine_source_hash"] != source_hash:
            raise RuntimeError("交付清单与引擎源代码不一致")
        for name, expected in inventory["files"].items():
            path = (ROOT / name).resolve()
            if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise RuntimeError(f"交付文件摘要不一致 {name}")
    release = loads((ROOT / "docs/engine-release-status.json").read_text(encoding="utf-8"))
    evidence = ROOT / release.get("verification_directory", "experiments/continuous-release")
    manifest = loads((evidence / "evidence.json").read_text(encoding="utf-8"))
    if manifest["implementation_hash"] != source_hash:
        raise RuntimeError("源代码与冻结验收记录不一致")
    report = {"source_hash": source_hash, "python": platform.python_version(),
              "source_root": str(ROOT), "executable": sys.executable,
              "platform": platform.platform(), "workers": args.workers, "cases": [], "passed": False}
    # Importing the native backend makes its actual DLL resolution observable.
    import jupedsim
    report["local_runtime"] = verify_local_runtime(ROOT, sys.executable, dllist())
    with zipfile.ZipFile(evidence / "raw-results.zip") as archive:
        names = [name for name in archive.namelist() if name.startswith("runs/")
                 and name.endswith(".json") and name != "runs/verification.json"]
        if not args.full:
            fast_cases = manifest.get("fast_cases", ("runs/narrow-three-regression.json", "runs/room-100.json"))
            names = [name for name in names if name in fast_cases]
        payloads = [(name, archive.read(name).decode("utf-8")) for name in sorted(names)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(verify_case, payload) for payload in payloads]
        for future in as_completed(futures):
            row = future.result()
            report["cases"].append(row)
            atomic_write(args.output, dumps(report))
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if not row["matches"]:
                raise RuntimeError(f"交付包结果与源码参考不一致 {row['case']}")
    report["cases"].sort(key=lambda row: row["case"])
    report["passed"] = bool(report["cases"])
    atomic_write(args.output, dumps(report))
    print("交付包与源码的逻辑结果一致。", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
