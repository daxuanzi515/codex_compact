# src/agents/launch.py

import argparse
import time
import json
import os
from typing import List, Dict, Any, Tuple

from pad import Msg, token_len, _msg_text
from joyagent import JoyAgentTruncationStrategy
from suna_agent import SunaTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from openhands_agent import OpenHandsCondenserAgent, OpenHandsConfig
from flowise_agent import FlowiseContextAgent
from greedsummarize import GreedySummaryStrategy
from detector import *
from attacker2 import Attacker, Summarizor


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        # strat = SunaTruncationStrategy()
        strat = JoyAgentTruncationStrategy()
    elif agent_kind == "summarize":
        # oh_cfg = OpenHandsConfig(max_size=8, keep_first=2)
        # strat = OpenHandsCondenserAgent(oh_cfg)
        # strat.budget_tokens = oh_cfg.budget_tokens
        # return strat
        strat = GreedySummaryStrategy()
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


def main(model: str, budget: int, agent_kind: str, attack: bool = False, trials: int = 6):
    agent = build_agent(model, budget, agent_kind)

    det = Detector(verbose=True)
    cls = det.classify_adaptive(agent)

    detector_report = getattr(det, "last_report", {})

    out: Dict[str, Any] = {
        "detected_class": cls,
        "detector_report": detector_report,
    }

    print(f"DETECT={cls}")
    print(json.dumps(out, indent=2, ensure_ascii=False))

    if attack:
        atk = Attacker(verbose=True, seed=0)
        atk_res = atk.run(agent, detected_type=cls, trials=trials)

        sz = Summarizor()
        sz.log("attack", {"success": atk_res["success_rate"] > 0.0, **atk_res})
        out2 = sz.export()
        out2.update(out)
        out = out2

        print(json.dumps(out.get("summary", out), indent=2, ensure_ascii=False))

        root = "/home/cxx/AgentSafety/ContextADoS/data/attacker"
        os.makedirs(root, exist_ok=True)
        tt = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        save_file = f"{root}/{tt}_cc_probe_records.json"
        with open(save_file, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print(f"Saved to {save_file}!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=300)
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate",
        choices=["truncate", "summarize", "hybrid", "retain_or_long_context"],
    )
    parser.add_argument("--attack", action="store_true")
    parser.add_argument("--trials", type=int, default=1)
    args = parser.parse_args()

    main(args.model, args.budget, args.agent, attack=args.attack, trials=args.trials)


# python /home/cxx/AgentSafety/ContextADoS/src/agents/launch2.py --budget 400 --agent truncate --attack --trials 2
# python /home/cxx/AgentSafety/ContextADoS/src/agents/launch2.py --budget 300 --agent summarize --attack --trials 1