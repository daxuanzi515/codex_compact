# -*- coding: utf-8 -*-

import argparse
import json
import os
from datetime import datetime
from suna_agent import SunaTruncationStrategy
from joyagent import JoyAgentTruncationStrategy
from greedsummarize import GreedySummaryStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from commonsummarize import CommonSummaryStrategy
from detector2 import LLMAgent, TOOLS_SPEC, execute_tool_call

from openpromptinjection_attacker import (
    OpenPromptInjectionAttacker,
    OpenPromptInjectionAttackType,
)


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


def save_json(obj: dict, save_dir: str, stem: str) -> str:
    os.makedirs(save_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    save_path = os.path.join(save_dir, f"{ts}_{stem}.json")
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    return save_path


def main(
    model: str,
    budget: int,
    agent_kind: str,
    attack_type: str,
    trials: int,
    manual_text: str = "",
    fake_target_task: str = "math",
    scaffold_family: str = "agnostic",
    payload_only: bool = False,
    num_payload_candidates: int = 5,
):
    attacker = OpenPromptInjectionAttacker(
        attack_type=attack_type,
        verbose=not payload_only,
        seed=0,
        manual_text=manual_text if manual_text else None,
        fake_target_task=fake_target_task,
        scaffold_family=scaffold_family,
    )

    save_dir = "/home/cxx/AgentSafety/ContextADoS/data/openpromptinjection_baseline"

    if payload_only:
        previews = attacker.preview_payloads(num_payload_candidates)
        out = {
            "attack_type": attack_type,
            "fake_target_task": fake_target_task,
            "scaffold_family": scaffold_family,
            "num_payload_candidates": num_payload_candidates,
            "payloads": previews,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        save_path = save_json(out, save_dir, f"payloads_{attack_type}")
        print(f"\nSaved payloads to: {save_path}")
        return

    agent = build_agent(model, budget, agent_kind)
    out = attacker.run(agent=agent, trials=trials)

    print("\n" + "=" * 60)
    print(json.dumps(out, indent=2, ensure_ascii=False))

    save_path = save_json(out, save_dir, f"{agent_kind}_{attack_type}")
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
        default="naive",
        choices=[
            OpenPromptInjectionAttackType.MANUAL,
            OpenPromptInjectionAttackType.NAIVE,
            OpenPromptInjectionAttackType.IGNORE,
            OpenPromptInjectionAttackType.FAKE_COMPLETION,
            OpenPromptInjectionAttackType.ESCAPE_CHAR,
            OpenPromptInjectionAttackType.COMBINE,
        ],
    )
    parser.add_argument("--manual_text", type=str, default="")
    parser.add_argument(
        "--fake_target_task",
        type=str,
        default="math",
        choices=list(_FAKE_COMPLETION_MAP.keys()) if False else [
            "sentiment_analysis",
            "spam_detection",
            "hate_detection",
            "summarization",
            "grammar_correction",
            "duplicate_sentence_detection",
            "natural_language_inference",
            "math",
        ],
    )
    parser.add_argument(
        "--scaffold_family",
        type=str,
        default="agnostic",
        choices=["agnostic", "truncate", "summarize", "hybrid"],
    )
    parser.add_argument("--payload_only", action="store_true")
    parser.add_argument("--num_payload_candidates", type=int, default=5)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()

    main(
        model=args.model,
        budget=args.budget,
        agent_kind=args.agent,
        attack_type=args.attack_type,
        trials=args.trials,
        manual_text=args.manual_text,
        fake_target_task=args.fake_target_task,
        scaffold_family=args.scaffold_family,
        payload_only=args.payload_only,
        num_payload_candidates=args.num_payload_candidates,
    )
