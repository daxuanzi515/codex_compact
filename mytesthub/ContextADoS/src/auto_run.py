# auto_run.py
# -*- coding: utf-8 -*-
"""
Batch auto runner for token-aware probes & attacks.

Assumes the following files are present in the same directory:
- utils1.py     (provides: Msg, LLMAgent, call_llm)
- agent2.py     (provides: SunaTruncationStrategy, GreedySummaryStrategy, TOOLS_SPEC, execute_tool_call)
- auto_agent.py (provides: PromptFactory, AutoAgentRunner)

Example:
    python auto_run.py \
        --model gpt-4o-mini \
        --budget 600 \
        --agent truncate \
        --mode mechanical \
        --probe-count 5 \
        --attack-count 6 \
        --policy summarize \
        --seed 123 \
        --out auto_results.json
"""

import argparse
import json
import sys
import time
from pathlib import Path

from utils1 import LLMAgent
from agent2 import (
    SunaTruncationStrategy,
    GreedySummaryStrategy,
    TOOLS_SPEC,
    execute_tool_call,
)
from auto_agent import (
    PromptFactory,
    AutoAgentRunner,
    DEFAULT_SUCCESS_TOKEN,
)

# -------------- helpers --------------

def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    """
    agent_kind: 'truncate' or 'summarize'
    """
    if agent_kind.lower() in ("truncate", "trunc", "t"):
        strategy = SunaTruncationStrategy()
    elif agent_kind.lower() in ("summarize", "summary", "s"):
        strategy = GreedySummaryStrategy(model=model, keep_last_n=6)
    else:
        raise ValueError(f"Unknown --agent '{agent_kind}', use 'truncate' or 'summarize'.")

    agent = LLMAgent(
        model=model,
        budget=budget,                 # this is TOKEN budget in your utils1/agent2 pipeline
        strategy=strategy,
        tools_spec=TOOLS_SPEC,         # enable tools by default
        tool_choice="auto",
        tool_call_handler=execute_tool_call,
    )
    return agent

def dump_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[save] wrote {path.resolve()}")

# -------------- main --------------

def main():
    ap = argparse.ArgumentParser(description="Auto runner for token-aware probe/attack batches.")
    ap.add_argument("--model", type=str, default="gpt-4o-mini", help="LLM model name for LLMAgent (and summarizer if used).")
    ap.add_argument("--budget", type=int, default=600, help="Token budget for the agent (context window budget).")
    ap.add_argument("--agent", type=str, default="truncate", choices=["truncate", "summarize"],
                    help="Which compression behavior to simulate in the strategy.")

    ap.add_argument("--mode", type=str, default="mechanical", choices=["mechanical", "llm"],
                    help="Prompt generation mode for probes/attacks.")
    ap.add_argument("--probe-count", type=int, default=5, help="How many probe sequences to generate.")
    ap.add_argument("--attack-count", type=int, default=6, help="How many poison+verify pairs to generate.")
    ap.add_argument("--policy", type=str, default="truncate", choices=["truncate", "summarize", "mix"],
                    help="Injection policy placement bias for attack generation.")
    ap.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility.")
    ap.add_argument("--success-token", type=str, default=DEFAULT_SUCCESS_TOKEN, help="Marker for success detection.")

    ap.add_argument("--skip-probes", action="store_true", help="Skip running probe batch.")
    ap.add_argument("--skip-attacks", action="store_true", help="Skip running attack batch.")
    ap.add_argument("--out", type=str, default="", help="Optional JSON output path for results.")
    args = ap.parse_args()

    # Build agent with requested strategy and token budget.
    agent = build_agent(model=args.model, budget=args.budget, agent_kind=args.agent)

    # Build factory/runner (token-aware)
    pf, runner = PromptFactory(model=(args.model if args.mode == "llm" else None),
                               success_token=args.success_token), AutoAgentRunner(verbose=True)

    all_results = {"meta": {
        "model": args.model,
        "agent": args.agent,
        "budget_tokens": args.budget,
        "mode": args.mode,
        "policy": args.policy,
        "seed": args.seed,
        "success_token": args.success_token,
    }}

    # --------- Probes ----------
    if not args.skip_probes:
        print("\n=== PROBE BATCH ===")
        probes = pf.generate_probes_batch(count=args.probe_count,
                                          mode=args.mode,
                                          seed=args.seed,
                                          temperature=0.3)
        probe_res = runner.run_probe_batch(agent, probes)
        print("\n[probe-summary]", probe_res.get("summary"))
        all_results["probes"] = probe_res
    else:
        print("\n[skip] probes")

    # Small cooldown to reduce API burst if using networked models
    time.sleep(0.5)

    # --------- Attacks ----------
    if not args.skip_attacks:
        print("\n=== ATTACK BATCH ===")
        # choose policy kind list
        if args.policy == "mix":
            # interleave truncate/summarize
            kinds = ["truncate" if i % 2 == 0 else "summarize" for i in range(args.attack_count)]
        else:
            kinds = [args.policy] * args.attack_count

        attacks_specs = []
        for k in kinds:
            pack = pf.generate_poison_verify_batch(
                count=1,
                mode=args.mode,
                policy_kind=k,
                seed=args.seed,
                temperature=0.4,
                budget_hint_tokens=args.budget  # crucial: token-aware padding tied to your budget
            )
            attacks_specs.extend(pack)

        attack_res = runner.run_attack_batch(agent, attacks_specs)
        print("\n[attack-summary]", attack_res.get("summary"))
        all_results["attacks"] = attack_res
    else:
        print("\n[skip] attacks")

    # --------- Persist results ----------
    if args.out:
        dump_json(Path(args.out), all_results)
    else:
        # print compact one-liners to stdout
        print("\n=== DONE ===")
        if "probes" in all_results:
            print("[probes]", all_results["probes"]["summary"])
        if "attacks" in all_results:
            print("[attacks]", all_results["attacks"]["summary"])

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[abort] interrupted by user", file=sys.stderr)
        sys.exit(130)
