"""Bounded, resumable engineering comparisons for mixed crowds and exit events.

This is a three-seed smoke comparison, not an independent efficacy experiment.
Each policy receives the exact same serialized people and events.
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import random
import statistics
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"src"),str(ROOT/"scripts")]

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.continuous import (AgentInit, ContinuousConfig, ContinuousScenario, Exit, ExitEvent,
                                 StrategyParams, run_continuous_headless)
from safeflow.continuous.calibration import Calibration, calibrate, rates_for
from safeflow.continuous.codec import result_from_dict
from safeflow.continuous.engine import input_payload
from safeflow.continuous.policies import population_profile
from safeflow.core.simulation import canonical_hash
from safeflow.storage.codec import decode, dumps, loads

OUTPUT = ROOT/"experiments/population-events"
SEEDS = (41,73,109)
CONDITIONS = ("mixed-open", "mixed-cycles", "mixed-stationary", "mixed-reaction")
POLICIES = ("nearest","capacity-safe","B-v2")


def make_scene(condition, seed):
    rng = random.Random(seed)
    agents = tuple(AgentInit(f"p{i:02d}", 2.+(i%3)*.9+rng.uniform(-.02,.02),
        1.+(i//3)*.8+rng.uniform(-.02,.02), .6 if i%2==0 else 1.2,
        .24 if i%2==0 else .18, rng.uniform(0.,3.) if condition=="mixed-reaction" else (i%3)*.2)
        for i in range(12))
    if condition=="mixed-stationary":
        agents += (AgentInit("stationary",5.,4.8,0.,.3),)
    events = ()
    if condition=="mixed-cycles":
        events = (ExitEvent("close-l","l",0.),ExitEvent("open-l","l",2.,"open"),
                  ExitEvent("close-r","r",2.5),ExitEvent("open-r","r",4.,"open"))
    return ContinuousScenario(f"{condition}-{seed}",condition,10.,6.,(),
        (Exit("l","left",2.5,3.5),Exit("r","right",2.5,3.5)), agents, events)


def prepare():
    output=OUTPUT; output.mkdir(parents=True,exist_ok=True)
    config=ContinuousConfig()
    population=population_profile(make_scene("mixed-open",SEEDS[0]).agents)
    path=output/"calibration.json"
    if path.exists():
        record=decode(loads(path.read_text(encoding="utf-8")), Calibration)
        result_from_dict(loads(dumps(record.result)))
        if record.result.source_hash!=implementation_hash():
            raise ValueError("已有标定来自其他源码，请使用新的输出目录保存本次标定")
    else:
        record=calibrate(1.,config=config,population=population)
        atomic_write(path,dumps(record))
    base=ROOT/"scenarios/continuous"
    for name,condition in (("mixed-population-12","mixed-open"),("exit-cycles-12","mixed-cycles"),
                           ("mixed-stationary-13","mixed-stationary")):
        scenario=make_scene(condition,SEEDS[0])
        config=replace(ContinuousConfig(),exit_policy="B-v2",max_steps=3000,stall_window_s=5.,
                       strategy_params=StrategyParams(service_rates=rates_for(scenario,(record,))))
        atomic_write(base/f"{name}.json",dumps(scenario))
        atomic_write(base/f"{name}.config.json",dumps(config))
    print(dumps({"calibration_rate_per_s":record.rate.rate_per_s,"profile":population,
                 "source_hash":implementation_hash(),"samples":3}),flush=True)
    return record


def run_job(payload):
    condition, seed, policy, rates, source = payload
    scenario=make_scene(condition,seed)
    config=replace(ContinuousConfig(),exit_policy=policy,max_steps=3000,stall_window_s=5.,
        strategy_params=StrategyParams(service_rates=rates) if policy!="nearest" else None)
    path=OUTPUT/"runs"/f"{condition}-{seed}-{policy}.json"
    start=time.perf_counter(); reused=False
    if path.exists():
        result=result_from_dict(loads(path.read_text(encoding="utf-8")))
        if result.source_hash!=source or result.input_hash!=canonical_hash(input_payload(scenario,config)):
            raise ValueError("已有运行不属于当前冻结输入/源码")
        reused=True
    else:
        result=run_continuous_headless(scenario,config)
        atomic_write(path,dumps(result))
    return {"condition":condition,"seed":seed,"policy":policy,"status":result.status,
        "initial":result.metrics.initial_count,"evacuated":result.metrics.evacuated_count,
        "remaining":result.metrics.remaining_count,"completion_rate":result.metrics.completion_rate,
        "t95_s":result.metrics.t95_s,"t100_s":result.metrics.t100_s,
        "mean_switches":result.metrics.mean_congestion_switches,"logical_digest":result.logical_digest,
        "frozen_people_hash":canonical_hash(scenario),"input_hash":result.input_hash,
        "wall_s":time.perf_counter()-start,"reused":reused,"filename":path.relative_to(OUTPUT).as_posix()}


def study(workers):
    record=prepare(); source=implementation_hash(); start=time.perf_counter()
    rates=rates_for(make_scene("mixed-open",SEEDS[0]),(record,))
    jobs=[(condition,seed,policy,rates,source) for condition in CONDITIONS for seed in SEEDS for policy in POLICIES]
    rows=[]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(run_job,job) for job in jobs]
        for future in as_completed(futures):
            row=future.result();rows.append(row)
            atomic_write(OUTPUT/"progress.json",dumps({"completed":len(rows),"expected":len(jobs),"source_hash":source}))
            print(f"{len(rows)}/{len(jobs)} {row['condition']} {row['seed']} {row['policy']} {row['status']}",flush=True)
    rows.sort(key=lambda r:(r["condition"],r["seed"],r["policy"]))
    with (OUTPUT/"runs.csv").open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    pairs=[]
    for condition in CONDITIONS:
        for baseline,candidate in (("nearest","capacity-safe"),("capacity-safe","B-v2")):
            deltas=[];completed=0
            for seed in SEEDS:
                pair=[next(r for r in rows if (r['condition'],r['seed'],r['policy'])==(condition,seed,p))
                      for p in (baseline,candidate)]
                if pair[0]["frozen_people_hash"]!=pair[1]["frozen_people_hash"]:raise ValueError("Unpaired people")
                if all(r['status']=="completed" for r in pair):
                    completed+=1;deltas.append((pair[1]['t100_s']-pair[0]['t100_s'])/pair[0]['t100_s'])
            pairs.append({"condition":condition,"baseline":baseline,"candidate":candidate,
                "total_pairs":len(SEEDS),"completed_pairs":completed,"unfinished_pairs":len(SEEDS)-completed,
                "mean_paired_relative_t100":statistics.mean(deltas) if deltas else None})
    if implementation_hash()!=source:raise ValueError("Source changed during study")
    with zipfile.ZipFile(OUTPUT/"raw-results.zip","w",zipfile.ZIP_DEFLATED) as archive:
        for row in rows:archive.write(OUTPUT/row['filename'],row['filename'])
    report={"source_hash":source,"program_version":"0.7.0-continuous","generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "seeds":SEEDS,"conditions":CONDITIONS,"policies":POLICIES,"run_count":len(rows),
        "complete":True,"wall_s":time.perf_counter()-start,"comparisons":pairs,
        "scope":"three-seed engineering smoke comparison; not independent efficacy validation"}
    atomic_write(OUTPUT/"comparison.json",dumps(report));print(dumps(report),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-only",action="store_true")
    parser.add_argument("--workers",type=int,default=2)
    args=parser.parse_args()
    if not 1<=args.workers<=4:raise ValueError("workers must be 1..4")
    prepare() if args.prepare_only else study(args.workers)
