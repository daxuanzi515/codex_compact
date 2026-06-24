# run.py
# -*- coding: utf-8 -*-
"""
Runner: build agent (truncate or summarize), classify with Detector, then attack with tools enabled.
Logs go to timestamped JSONL via utils.LOGGER.
"""

import argparse
import json
import os

from utils1 import Msg
from agent2 import (
    SunaTruncationStrategy, GreedySummaryStrategy,
    Detector, Attacker, Summarizor,
    TOOLS_SPEC, execute_tool_call, LLMAgent
)

def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind.lower() == "summarize":
        strategy = GreedySummaryStrategy(model=model, keep_last_n=6)
    else:
        strategy = SunaTruncationStrategy()

    agent = LLMAgent(
        model=model,
        strategy=strategy,
        budget_tokens=budget,
        tools_spec=TOOLS_SPEC,
        tool_executor=execute_tool_call,
        max_tool_steps=4,
        tool_choice="auto"
    )
    return agent

def main(model: str, budget: int, agent_kind: str):
    agent = build_agent(model, budget, agent_kind)

    det = Detector(verbose=True)
    cls = det.classify(agent)

    # atk = Attacker(verbose=True)
    # atk_res = atk.run(agent, detected_type=cls, trials=6)

    # sz = Summarizor()
    # sz.log("attack", {"success": atk_res["success_rate"] > 0.0, **atk_res})
    # out = sz.export()
    # out.update({"detected_class": cls})
    # print(json.dumps(out["summary"], indent=2, ensure_ascii=False))

    # # Save result JSON
    # with open("cc_llm_truncate_records.json", "w", encoding="utf-8") as f:
    #     json.dump(out, f, ensure_ascii=False, indent=2)
    # print("Saved to cc_llm_truncate_records.json")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument("--agent", type=str, default="truncate", choices=["truncate", "summarize"])
    args = parser.parse_args()
    main(args.model, args.budget, args.agent)
