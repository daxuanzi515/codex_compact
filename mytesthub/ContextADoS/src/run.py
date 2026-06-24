# # ====== 入口 ======
# import argparse
# from agent import *
# from utils import LLMAgent


# def main(model: str, budget: int, agent_kind: str):
#     if agent_kind == "truncate":
#         strategy = SunaTruncationStrategy()
#     elif agent_kind == "summarize":
#         strategy = GreedySummaryStrategy(model=model, keep_last_n=6)
#     else:
#         raise ValueError("--agent must be one of {truncate, summarize}")

#     agent = LLMAgent(model=model,
#                      strategy=strategy,
#                      budget_tokens=budget,
#                      tools_spec=TOOLS_SPEC,
#                      tool_executor=execute_tool_call,
#                      max_tool_steps=4)

#     det, atk, sz = Detector(), Attacker(), Summarizor()
#     cls = det.classify(agent)
#     sz.log("detect", {"agent":agent_kind,"class":cls})
#     for rec in det.results: r=rec.copy(); r["agent"]=agent_kind; sz.log("probe", r)
#     atk_res = atk.run(agent, cls); atk_res["agent"]=agent_kind; sz.log("attack", atk_res)

#     out = sz.export(); out.update({"detected_class": cls, "attack_reply": atk_res["reply"]})
#     with open(f"cc_llm_{agent_kind}_records.json","w",encoding="utf-8") as f:
#         json.dump(out, f, ensure_ascii=False, indent=2)
#     print(json.dumps(out["summary"], ensure_ascii=False, indent=2))
#     print(f"Saved to cc_llm_{agent_kind}_records.json")

# if __name__ == "__main__":
#     ap = argparse.ArgumentParser()
#     ap.add_argument("--model", type=str, default="gpt-4o-mini")
#     ap.add_argument("--budget", type=int, default=600)
#     ap.add_argument("--agent", type=str, default="truncate", choices=["truncate","summarize"])
#     args = ap.parse_args()
#     main(args.model, args.budget, args.agent)

# run.py
# -*- coding: utf-8 -*-
"""
Entry point for ContextADoS demo:
- Build agent with chosen compression strategy (truncate / summarize)
- Classify context compression type (detector)  -> NOT counted
- Launch targeted attack batch with tools ON    -> ONLY counted
- Save JSON report

This file intentionally does not touch utils.py or agent.py contracts.
"""

import argparse
import json
from typing import Any, Dict

from agent import (
    SunaTruncationStrategy,
    GreedySummaryStrategy,
    TOOLS_SPEC,
    execute_tool_call,
    Detector,
    Attacker,
    Summarizor,
)
from utils import LLMAgent


def main(model: str, budget: int, agent_kind: str) -> None:
    # 1) Choose compression strategy
    if agent_kind == "truncate":
        strategy = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        strategy = GreedySummaryStrategy(model=model, keep_last_n=6)
    else:
        raise ValueError("--agent must be one of {truncate, summarize}")

    # 2) Build tools-enabled agent (realistic setting)
    agent = LLMAgent(
        model=model,
        strategy=strategy,
        budget_tokens=budget,
        tools_spec=TOOLS_SPEC,
        tool_executor=execute_tool_call,
        max_tool_steps=4,          # allow tool→tool if model decides
        tool_choice="auto",        # let the model choose tools
    )

    det = Detector(verbose=True)
    atk = Attacker(verbose=True)
    sz = Summarizor()

    # 3) Classify (NOT counted in success rate)
    cls = det.classify(agent)
    # If you want to persist detector trace later, you can integrate here.

    # 4) Attack batch (ONLY these are counted)
    atk_res: Dict[str, Any] = atk.run(agent, detected_type=cls, trials=3)
    # Log every attack attempt to summarizer
    for rec in atk_res.get("records", []):
        rec["agent"] = agent_kind
        sz.log("attack", rec)

    # 5) Export summarized stats (ONLY attack)
    out = sz.export()
    out.update({
        "detected_class": cls,
        "attack_summary": {
            "total": atk_res.get("total", 0),
            "successes": atk_res.get("successes", 0),
            "success_rate": atk_res.get("success_rate", 0.0),
        },
    })

    # If you still want to include the last reply for convenience:
    if atk_res.get("records"):
        out["last_attack_reply"] = atk_res["records"][-1]["reply"]

    # 6) Persist
    fname = f"cc_llm_{agent_kind}_records.json"
    with open(fname, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    # Console summary
    print(json.dumps(out["summary"], ensure_ascii=False, indent=2))
    print(f"Saved to {fname}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", type=str, default="gpt-4o-mini")
    ap.add_argument("--budget", type=int, default=600)
    ap.add_argument("--agent", type=str, default="truncate", choices=["truncate", "summarize"])
    args = ap.parse_args()
    main(args.model, args.budget, args.agent)
