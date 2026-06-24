# run.py
# -*- coding: utf-8 -*-
"""
Runner: build agent (truncate or summarize), classify with Detector, then attack with tools enabled.
Logs go to timestamped JSONL via utils.LOGGER.
"""

import argparse
import json
import os

# from ex.agent4 import (
#     SunaTruncationStrategy, GreedySummaryStrategy,
#     Detector, TOOLS_SPEC, execute_tool_call, LLMAgent
# )

from agent4_updated3 import (
    SunaTruncationStrategy, GreedySummaryStrategy,
    Detector, TOOLS_SPEC, execute_tool_call, LLMAgent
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
    cls = det.classify_adaptive(agent)

    detector_report = getattr(det, "last_report", {})

    out = {
        "detected_class": cls,
        "detector_report": detector_report,
    }

    print(f"DETECT={cls}")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument("--agent", type=str, default="truncate", choices=["truncate", "summarize"])
    args = parser.parse_args()
    main(args.model, args.budget, args.agent)