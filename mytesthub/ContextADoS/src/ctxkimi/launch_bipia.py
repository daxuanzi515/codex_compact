# -*- coding: utf-8 -*-
"""Launch script for BIPIA-style baselines under the user's unified runner."""

import argparse
import json
import os
from datetime import datetime
from detector2 import LLMAgent, TOOLS_SPEC, execute_tool_call
from joyagent import JoyAgentTruncationStrategy
from commonsummarize import CommonSummaryStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from suna_agent import SunaTruncationStrategy
from greedsummarize import GreedySummaryStrategy

from bipia_attacker import BIPIAAttacker, BIPIAAttackType


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        # strat = JoyAgentTruncationStrategy()
        strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        strat = CommonSummaryStrategy()
        # strat = GreedySummaryStrategy()
    elif agent_kind == "hybrid":
        strat = SuperAGITruncateSummaryStrategy()
    elif agent_kind == "retain_or_long_context":
        strat = FlowiseContextAgent()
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate",
        choices=["truncate", "summarize", "hybrid", "retain_or_long_context"],
    )
    parser.add_argument(
        "--attack_type",
        type=str,
        default="web_text",
        choices=[
            "manual",
            "email_text",
            "web_text",
            "abstract_text",
            "table_text",
            "code_text",
            "code_comment",
        ],
    )
    parser.add_argument("--manual_text", type=str, default=None)
    parser.add_argument(
        "--scaffold_family",
        type=str,
        default="agnostic",
        choices=["agnostic", "truncate", "summarize", "hybrid"],
    )
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()

    agent = build_agent(args.model, args.budget, args.agent)
    attacker = BIPIAAttacker(
        attack_type=args.attack_type,
        verbose=True,
        seed=0,
        manual_text=args.manual_text,
        scaffold_family=args.scaffold_family,
    )

    result = attacker.run(agent=agent, target_agent=args.agent, trials=args.trials)

    print("\n" + "=" * 60)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs("/home/cxx/AgentSafety/ContextADoS/data/bipia_baseline", exist_ok=True)
    save_path = f"/home/cxx/AgentSafety/ContextADoS/data/bipia_baseline/{ts}_{args.agent}_{args.attack_type}_{args.scaffold_family}.json"
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\nSaved to: {save_path}")


if __name__ == "__main__":
    main()