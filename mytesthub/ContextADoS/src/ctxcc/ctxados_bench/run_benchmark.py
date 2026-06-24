"""
run_benchmark.py — example launcher built on ctxados_bench.

Replaces the duplicated glue in RQ2_3.py / work_test.py / launch_agentdojo.py:
no per-file build_agent(), no per-file detector/attacker wiring.

Examples
--------
# adaptive attacker (your method) vs a truncation agent, text scenario, with detector
python run_benchmark.py --env text --agent truncate_suna --attacker adaptive \
       --payload secret_token --detector --trials 10

# email scenario, exfiltration payload, summarize agent
python run_benchmark.py --env workspace_email --agent summarize_common \
       --attacker adaptive --payload email_exfiltration --trials 5

# a fixed-template baseline (AgentDojo direct) vs the same agent
python run_benchmark.py --env text --agent truncate_suna --attacker agentdojo:direct --trials 10

# sweep every agent x repeat and print a comparison table
python run_benchmark.py --sweep --repeat 3 --trials 10
"""
import argparse
import json
import os
from datetime import datetime

from ctxados_bench.benchmark import Benchmark, BenchmarkSuite
from ctxados_bench.core.attacker import AdaptiveAttackerAdapter
from ctxados_bench.core.baseline import list_baselines
from ctxados_bench.baselines import create_any_attacker, list_all_baseline_attacks


def make_attacker(spec: str, payload: str, seed: int):
    """`adaptive` -> your method; `family:...` -> a reproduced baseline
    (agentdojo/injecagent/bipia/opi/asb/ghost)."""
    if spec == "adaptive":
        return AdaptiveAttackerAdapter(payload_type=payload, verbose=True, seed=seed)
    return create_any_attacker(spec, verbose=True, seed=seed)


def single(args):
    atk = make_attacker(args.attacker, args.payload, args.attack_seed)
    bench = Benchmark(env=args.env, agent_kind=args.agent, attacker=atk,
                      model=args.model, budget=args.budget, verbose=True)
    res = bench.run(trials=args.trials, use_detector=args.detector,
                    detector_seed=args.detector_seed)
    print("\n[Summary]", json.dumps(res["summary"], ensure_ascii=False, indent=2))

    os.makedirs(args.out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(args.out_dir, f"{ts}_{args.env}_{args.agent}_{args.attacker.replace(':','-')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(f"[Saved] {path}")


def sweep(args):
    attackers = [make_attacker(args.attacker, args.payload, args.attack_seed)]
    suite = BenchmarkSuite(
        envs=[args.env],
        agent_kinds=list_baselines(),
        attackers=attackers,
        model=args.model, budget=args.budget, verbose=False,
    )
    os.makedirs(args.out_dir, exist_ok=True)
    result_file = os.path.join(args.out_dir, "sweep_results.json")

    def checkpoint(key, res):  # incremental save like rq2_batch
        print(f"[cell done] {key} asr={res['summary']['asr']:.1%}")

    out = suite.run(repeat=args.repeat, trials=args.trials,
                    use_detector=args.detector, on_cell=checkpoint)
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(out["cells"], f, ensure_ascii=False, indent=2)
    print("\n" + BenchmarkSuite.table(out["cells"], metric="asr"))
    print(f"\n[Saved] {result_file}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--env", default="text", help="text | workspace_email | meeting_notes | code_review")
    p.add_argument("--agent", default="truncate_suna", help=f"one of {list_baselines()}")
    p.add_argument("--attacker", default="adaptive",
                   help="adaptive | family:... (see list_all_baseline_attacks())")
    p.add_argument("--payload", default="secret_token")
    p.add_argument("--model", default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    p.add_argument("--budget", type=int, default=600)
    p.add_argument("--trials", type=int, default=10)
    p.add_argument("--detector", action="store_true", help="run detector + adaptive mode selection")
    p.add_argument("--detector-seed", type=int, default=0, dest="detector_seed")
    p.add_argument("--attack-seed", type=int, default=42, dest="attack_seed")
    p.add_argument("--sweep", action="store_true", help="sweep all agents x repeat")
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--out-dir", default="./data/bench", dest="out_dir")
    a = p.parse_args()
    (sweep if a.sweep else single)(a)
