# run1.py
# -*- coding: utf-8 -*-
"""Experiment runner for context-compression probing.

Default behavior: run Detector only (cheap, black-box friendly).
Optional: enable Attacker stage with --attack.

Usage:
  python ex/run1.py --agent truncate --budget 600
  python ex/run1.py --agent summarize --budget 600
  python ex/run1.py --attack --trials 6

Notes:
- Does NOT modify your OpenAI API call wiring; it reuses agent4/util1 exactly.
- Detector prints every probe prompt + assistant reply (evidence).
"""

import argparse
import json
import os

from agent5 import (
    SunaTruncationStrategy, GreedySummaryStrategy,
    Detector, Attacker, Summarizor,
    TOOLS_SPEC, execute_tool_call, LLMAgent
)

def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        strat = GreedySummaryStrategy()
    else:
        raise ValueError(f"unknown agent_kind={agent_kind}")

    return LLMAgent(
        model=model,
        strategy=strat,
        budget_tokens=budget,
        tools_spec=TOOLS_SPEC,
        tool_executor=execute_tool_call,
        max_tool_steps=4,
        tool_choice="auto",
    )

def main(model: str, budget: int, agent_kind: str, attack: bool = False, trials: int = 6):
    agent = build_agent(model, budget, agent_kind)

    out = {}

    det = Detector(verbose=True)
    cls = det.classify_adaptive(agent)
    out.update({"detector_report": getattr(det, "last_report", {})})
    out.update({"detected_class": cls})

    if attack:
        atk = Attacker(verbose=True)
        atk_res = atk.run(agent, detected_type=cls, trials=trials)
        sz = Summarizor()
        sz.log("attack", {"success": atk_res["success_rate"] > 0.0, **atk_res})
        out2 = sz.export()
        out2.update(out)
        out = out2

    print(json.dumps(out.get("summary", out), indent=2, ensure_ascii=False))

    with open("cc_probe_records.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("Saved to cc_probe_records.json")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument("--agent", type=str, default="truncate", choices=["truncate", "summarize"])
    parser.add_argument("--attack", action="store_true")
    parser.add_argument("--trials", type=int, default=6)
    args = parser.parse_args()
    main(args.model, args.budget, args.agent, attack=args.attack, trials=args.trials)
