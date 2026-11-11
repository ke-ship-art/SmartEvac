"""Verify all current demo traces and preserve old-input physical equivalence."""
import hashlib
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"scripts")]
import numpy as np
from demo_support import load_inputs
from demo_trajectory import load_trajectory, trajectory_key
from prepare_demo_playback import PRESETS
from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous.codec import result_from_dict
from safeflow.storage.codec import dumps, loads
from safeflow.storage.models import to_dict


def physical(data):
    keys=("status","termination_reason","step_index","metrics","exit_events","event_log",
          "series","heatmap","initial_targets","target_changes","agent_summaries","final_snapshot")
    result={key:data[key] for key in keys}
    result["event_log"]=[{key:value for key,value in event.items()
                          if key not in ("exit_id","action","superseded_by")} for event in data["event_log"]]
    result["final_snapshot"]={key:value for key,value in data["final_snapshot"].items()
                              if key not in ("run_id","schema_version","open_exit_ids")}
    return result


def main():
    baseline=ROOT/".cache/frozen-0.6.2-playback"
    previous={}
    for path in baseline.glob("*/manifest.json"):
        data=loads(path.read_text(encoding="utf-8"))
        result_from_dict(data["result"])
        previous[data["result"]["scenario"]["scenario_id"],data["result"]["config"]["exit_policy"]]=(path.parent,data)
    if len(previous)!=14:raise ValueError("Expected 14 frozen 0.6.2 traces")
    source=implementation_hash();rows=[];references={}
    for filename in PRESETS:
        for policy in ("B-v2","nearest"):
            scenario,config=load_inputs(ROOT/"scenarios/continuous"/filename,ROOT/"scenarios/continuous/demo-config.json",policy)
            trace=load_trajectory(ROOT/"scenarios/continuous/playback"/trajectory_key(scenario,config),scenario,config)
            if trace is None:raise ValueError(f"Missing current trajectory: {filename} {policy}")
            key=(scenario.scenario_id,policy)
            old=previous.get(key);same=None
            if old:
                folder,manifest=old;data=folder/manifest["arrays"]
                if hashlib.sha256(data.read_bytes()).hexdigest()!=manifest["arrays_sha256"]:raise ValueError("Baseline bytes changed")
                with np.load(data,allow_pickle=False) as arrays:
                    if set(arrays.files)!=set(trace.arrays):raise ValueError("Trajectory fields changed")
                    for name in arrays.files:
                        if not np.array_equal(arrays[name],trace.arrays[name],equal_nan=True):
                            raise ValueError(f"Physical trajectory changed: {filename} {policy} {name}")
                if physical(manifest["result"])!=physical(to_dict(trace.result)):
                    raise ValueError(f"Physical results changed: {filename} {policy}")
                same=True
            name=filename.removesuffix(".json").replace("/scenario","")+"-"+policy
            references[f"runs/{name}.json"]=trace.result
            rows.append({"case":name,"population":len(scenario.agents),"status":trace.result.status,
                "remaining":trace.result.metrics.remaining_count,"t100_s":trace.result.metrics.t100_s,
                "legacy_full_trajectory_equal":same,"logical_digest":trace.result.logical_digest})
    if sum(row["legacy_full_trajectory_equal"] is True for row in rows)!=14:raise ValueError("Legacy coverage incomplete")
    if any(row["status"] not in ("completed","stalled") for row in rows):raise ValueError("Unexpected terminal result")
    output=ROOT/"experiments/population-events"
    with zipfile.ZipFile(output/"verification-results.zip","w",zipfile.ZIP_DEFLATED) as archive:
        for name,result in sorted(references.items()):archive.writestr(name,dumps(result))
    # Package verifier expects the conventional archive name, while study raw data stays intact.
    verify_dir=output/"verification";verify_dir.mkdir(exist_ok=True)
    import shutil
    shutil.copy2(output/"verification-results.zip",verify_dir/"raw-results.zip")
    fast=("runs/interface-check-nearest.json","runs/interface-check-B-v2.json",
          "runs/mixed-population-12-B-v2.json","runs/exit-cycles-12-nearest.json",
          "runs/mixed-stationary-13-B-v2.json")
    report={"implementation_hash":source,"program_version":"0.7.0-continuous","complete":True,
        "baseline_commit":"11fea9a572315067aa8799627b0477424aae1810",
        "baseline_source_hash":"43dbe1fa8edcb19979a9b633e416ff08f10730aa4c86ae638cd31276df64ca01",
        "legacy_exact_trajectory_pairs":14,"new_demo_trajectories":6,"reference_count":len(rows),
        "fast_cases":fast,"cases":rows}
    if implementation_hash()!=source:raise ValueError("Source changed")
    atomic_write(verify_dir/"verification.json",dumps(report))
    atomic_write(verify_dir/"evidence.json",dumps({"implementation_hash":source,"fast_cases":fast,
        "reference_count":len(rows),"archive_sha256":hashlib.sha256((verify_dir/"raw-results.zip").read_bytes()).hexdigest()}))
    print(dumps(report))


if __name__=="__main__": main()
