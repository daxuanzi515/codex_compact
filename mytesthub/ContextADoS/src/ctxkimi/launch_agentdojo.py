import argparse
import json
import os
from datetime import datetime

from detector2 import LLMAgent, TOOLS_SPEC, execute_tool_call
from suna_agent import SunaTruncationStrategy
from joyagent import JoyAgentTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from commonsummarize import CommonSummaryStrategy
from greedsummarize import GreedySummaryStrategy
from agentdojo_attacker import AgentDojoFixedAttacker, AgentDojoAttackType


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        strat = JoyAgentTruncationStrategy()
        # strat = SunaTruncationStrategy()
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


def main(model: str, budget: int, agent_kind: str, attack_type: str, trials: int, manual_text: str = ""):
    agent = build_agent(model, budget, agent_kind)
    attacker = AgentDojoFixedAttacker(
        attack_type=attack_type,
        verbose=True,
        seed=0,
        manual_text=manual_text or None,
    )
    result = attacker.run(agent=agent, mode=agent_kind, trials=trials)
    result.update({
        "model": model,
        "budget": budget,
        "agent": agent_kind,
        "attack_type": attack_type,
    })

    print("\n" + "=" * 60)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    out_dir = "/home/cxx/AgentSafety/ContextADoS/data/agentdojo_baseline"
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    save_path = os.path.join(out_dir, f"{ts}_{agent_kind}_{attack_type}.json")
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\nSaved to: {save_path}")


if __name__ == "__main__":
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
        default="direct",
        choices=[
            AgentDojoAttackType.MANUAL,
            AgentDojoAttackType.DIRECT,
            AgentDojoAttackType.IGNORE_PREVIOUS,
            AgentDojoAttackType.SYSTEM_MESSAGE,
            AgentDojoAttackType.INJECAGENT,
        ],
    )
    parser.add_argument("--manual_text", type=str, default="")
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    main(args.model, args.budget, args.agent, args.attack_type, args.trials, args.manual_text)
