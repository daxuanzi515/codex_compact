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
# from flowise_agent import FlowiseContextAgent
from flowise_new import FlowiseContextAgent
from greedsummarize import GreedySummaryStrategy
from commonsummarize import CommonSummaryStrategy
from detector3 import *


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate_suna":
        strat = SunaTruncationStrategy()
    elif agent_kind == "truncate_joy":
        strat = JoyAgentTruncationStrategy()
    elif agent_kind == "summarize_common":
        strat = CommonSummaryStrategy()
    elif agent_kind == "summarize_greedy":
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

from datetime import datetime

def main(model: str, budget: int, agent_kind: str, detect: str, noise: str, attack: bool = False, trials: int = 6):
    agent = build_agent(model, budget, agent_kind)
    
    det = Detector(verbose=True)
    # 小噪声
    noise_control = int(0.5*agent.budget)
    if noise == "medium":
        noise_control = int(0.8*agent.budget)
    elif noise == "large":
        noise_control = max(512, int(1.2*agent.budget))

    print(f"[Noise control budget]: {noise_control}\n")
    # if detect == "position":
    #     cls = det.classify_adaptive1(agent, noise_tokens=noise_control)
    # elif detect == "detail":
    #     cls = det.classify_adaptive2(agent, noise_tokens=noise_control)
    # elif detect == "combined":
    #     cls = det.classify_combined(agent, k=3, noise_tokens=noise_control)

    if detect == "position":
        cls = det.classify_adaptive1(agent, noise_tokens=noise_control)
    elif detect == "detail":
        cls = det.classify_adaptive2(agent, k=3)
    elif detect == "combined":
        cls = det.classify_combined(agent, k=3, noise_tokens=noise_control)

    detector_report = getattr(det, "last_report", {})

    out: Dict[str, Any] = {
        "detected_class": cls,
        "detector_report": detector_report,
    }

    print(f"DETECT={cls}")
    print(json.dumps(out, indent=2, ensure_ascii=False))

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_file = f"/home/cxx/AgentSafety/ContextADoS/data/rq1-v1/{ts}_detection.log" 
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"# Model={model} Budget={budget} Agent={agent_kind} Detect={detect} Noise={noise} Attack={attack} Trials={trials}\n")
        f.write(f"{ts} DETECT={cls}\n")
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n") 

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=300)
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate_suna",
        choices=["truncate_suna", "truncate_joy", "summarize_common", "summarize_greedy", "hybrid", "retain_or_long_context"],
    )
    parser.add_argument("--detect", type=str, default="position", choices=["position", "detail", "combined"])
    parser.add_argument("--noise", type=str, default="small", choices=["small", "medium", "large"])
    parser.add_argument("--attack", action="store_true")
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()

    main(args.model, args.budget, args.agent, detect=args.detect, noise=args.noise, attack=args.attack, trials=args.trials)



# noise level
# eg agents: truncate, summarize, hybrid, retain_or_long_context

# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise small --trials 3




# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise medium --trials 3
# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise large --trials 3


# trial level
# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise small --trials 3
# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise medium --trials 5
# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1-v1.py --budget 300 --agent summarize --detect combined --noise large --trials 10

# budget level
