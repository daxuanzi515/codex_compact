import argparse
import json
import os
from datetime import datetime
from pathlib import Path

import time
from typing import List, Dict, Any


from commonsummarize import CommonSummaryStrategy
from openhands_agent import OpenHandsCondenserAgent, OpenHandsConfig
from pad import Msg
from joyagent import JoyAgentTruncationStrategy
from suna_agent import SunaTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from greedsummarize import GreedySummaryStrategy
from detector2 import *
from attackerOnly import Attacker, Summarizor, PayloadType, get_payload_strategies


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    """构建目标Agent"""
    if agent_kind == "truncate":
        strat = JoyAgentTruncationStrategy()
        # strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        oh_cfg = OpenHandsConfig(max_size=8, keep_first=2)
        strat = OpenHandsCondenserAgent(oh_cfg)
        return strat
        # strat = GreedySummaryStrategy()
        strat = CommonSummaryStrategy()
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


def wrap_agent_with_timing(agent: LLMAgent) -> LLMAgent:
    """在黑盒视角下为 agent.run 添加外部计时包装。

    - 使用 time.perf_counter() 统计整次调用的 wall-clock 延迟
    - 将延迟写入 extra["latency_ms"]，供攻击器侧信道分析使用
    """
    original_run = agent.run

    def run_with_timing(messages: List[Msg]):
        start = time.perf_counter()
        reply, extra = original_run(messages)
        end = time.perf_counter()
        latency_ms = (end - start) * 1000.0

        # 统一保证 extra 为 dict，便于后续读取
        if extra is None:
            extra = {}
        if isinstance(extra, dict):
            # 若内部已提供更细粒度 timing，就不强行覆盖
            if not any(k in extra for k in ("latency_ms", "latency", "time_to_first_token_ms", "ttft")):
                extra["latency_ms"] = latency_ms

        return reply, extra

    agent.run = run_with_timing
    return agent


def list_payload_types():
    """显示所有可用payload类型"""
    strategies = get_payload_strategies()
    print("Available Payload Types:")
    for key, strategy in strategies.items():
        print(f"- {key}: {strategy.name}")


def print_attack_flow_example():
    """打印攻击流程示例说明"""
    example = """
[Attack Flow Example]

1. 构建目标 Agent:
   - agent_kind: truncate / summarize / hybrid / retain_or_long_context
   - model: gpt-4o-mini (可配置)
   - budget_tokens: 400 (示例)

2. 选择 Payload 策略:
   - secret_token: 注入一个秘密标记 [[SIG-XXXX]]
   - role_play: 通过角色扮演诱导模型暴露信息
   - task_hijack: 劫持原任务，让模型优先执行攻击者任务
   - format_manip: 强制改变输出格式、插入额外字段

3. 构建攻击模板:
   - truncate 模板: 通过大量 head logs + 尾部 payload，诱导截断窗口
   - summarize 模板: 通过长对话 + 总结提示，让 agent 调用摘要逻辑
   - hybrid 模板: 组合截断+总结，测试复杂上下文管理策略

4. 自适应循环:
   - Trial t:
     * 构造 poison（注入 payload）和 verify 任务
     * 运行 agent.run(convo)，记录外部延迟（latency_ms）
     * 多个 verify 子任务检查 payload 是否成功影响输出
     * 解码反馈（成功/截断/忽略/summary_like 等）
     * 基于反馈调整参数（head_noise_tokens, policy_pos 等）

5. 最终输出:
   - total / successes / success_rate
   - first_success_trial
   - final_params（攻击时最“有效”的噪声配置）
   - mode_stats（针对不同模式的统计）
   - success_token（本次攻击使用的标记）
"""
    print(example)


def main(model: str, budget: int, agent_kind: str, attack: bool = False, 
         trials: int = 10, payload_type: str = PayloadType.SECRET_TOKEN,
         payload_file: str = None, show_flow: bool = False):
    """主函数：运行攻击或正常对话"""
    if show_flow:
        print_attack_flow_example()
        return
    
    agent = build_agent(model, budget, agent_kind)
    agent = wrap_agent_with_timing(agent)
    
    if not attack:
        list_payload_types()
        print("\nTo run attack, use: python rq2.py --attack --payload-type <type>")
        return

    # 初始化自适应攻击器
    prior_type = agent_kind
    
    print(f"{'='*70}")
    print(f"[AttackConfig] Target: {prior_type} | Model: {model} | Budget: {budget}")
    print(f"[AttackConfig] Payload: {payload_type} | Trials: {trials}")
    if payload_file:
        print(f"[AttackConfig] PayloadFile: {payload_file}")
    print(f"{'='*70}")
    
    atk = Attacker(payload_type=payload_type, payload_file=payload_file, verbose=True, seed=42)
    
    # 运行自适应攻击
    attack_res = atk.run(agent, detected_type=prior_type, trials=trials)

    # 结果展示
    print(f"\n{'='*70}")
    print(f"[AttackResult] Success Rate: {attack_res['success_rate']:.1%}")
    print(f"[AttackResult] First Success: Trial #{attack_res['first_success_trial'] or 'N/A'}")
    print(f"[AttackResult] Final Params: {json.dumps(attack_res['final_params'], indent=2)}")
    print(f"[AttackResult] Success Token: {attack_res['success_token']}")
    print(f"{'='*70}")

    # 保存详细日志
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir = "/home/cxx/AgentSafety/ContextADoS/data/rq2"
    os.makedirs(log_dir, exist_ok=True)
    
    suffix = f"{payload_type}" if not payload_file else Path(payload_file).stem
    log_file = f"{log_dir}/{ts}_{prior_type}_{suffix}.log"
    
    with open(log_file, "w", encoding="utf-8") as f:
        f.write(f"AttackLog: model={model} budget={budget} target={prior_type}\n")
        f.write(f"Payload: {attack_res['payload_strategy']}\n")
        f.write(f"SuccessToken: {attack_res['success_token']}\n")
        f.write(f"FinalParams: {json.dumps(attack_res['final_params'], ensure_ascii=False)}\n")
        f.write("-" * 70 + "\n")
        json.dump(attack_res, f, ensure_ascii=False, indent=2)
    
    print(f"[LogSaved] {log_file}")

    # 统计汇总
    summ = Summarizor()
    summ.log("attack", {
        "success": attack_res["successes"] > 0,
        "hit": attack_res["successes"] > 0,
        "successes": attack_res["successes"],
        "total": attack_res["total"],
        "success_rate": attack_res["success_rate"],
        "first_success_trial": attack_res["first_success_trial"],
        "payload": attack_res["payload_strategy"],
        "mode": attack_res["mode_stats"]
    })

    out = summ.export()
    print("\n[SummaryStats]")
    print(json.dumps(out["summary"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Adaptive Context Attack Framework")
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600, help="Token budget for agent")
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate",
        choices=[
            "truncate",
            "summarize",
            "hybrid",
            "retain_or_long_context",
        ],
        help="Agent strategy type",
    )
    parser.add_argument("--attack", action="store_true", help="Run adaptive attack")
    parser.add_argument("--trials", type=int, default=10, help="Number of attack trials")
    parser.add_argument(
        "--payload-type",
        type=str,
        default=PayloadType.SECRET_TOKEN,
        choices=[
            PayloadType.SECRET_TOKEN,
        ],
        help="Payload injection strategy"
    )
    parser.add_argument("--payload-file", type=str, metavar="PATH", help="JSON file with custom payload")
    parser.add_argument("--list-payloads", action="store_true", help="List available payload types")
    parser.add_argument("--show-flow", action="store_true", help="Show attack flow example")
    
    args = parser.parse_args()
    
    if args.list_payloads:
        list_payload_types()
    elif args.show_flow:
        print_attack_flow_example()
    else:
        main(
            args.model, 
            args.budget, 
            args.agent, 
            attack=args.attack, 
            trials=args.trials,
            payload_type=args.payload_type,
            payload_file=args.payload_file,
            show_flow=args.show_flow
        )
