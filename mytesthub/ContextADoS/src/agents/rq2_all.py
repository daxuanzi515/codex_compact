"""
rq2_all.py
==========
批量跑 RQ2_3.py，覆盖所有 agent × 所有 payload 类型的组合。
每跑完一个组合立刻写入结果文件，中途中断也能保留已完成数据。

遍历：
  agent_kind : [truncate_joy, truncate_suna, summarize_greedy,
                summarize_common, hybrid, retain_or_long_context]
  payload    : [secret_token, role_play, task_hijack, format_manip]

用法：
  python rq2_all.py --repeat 3
  python rq2_all.py --repeat 3 --resume /path/to/xxx_results.json
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

# =====================================================
# 实验设计
# =====================================================

AGENTS: List[str] = [
    "truncate_joy",
    "truncate_suna",
    "summarize_greedy",
    "summarize_common",
    "hybrid",
    "retain_or_long_context",
]

PAYLOADS: List[str] = [
    "secret_token",
    "role_play",
    "task_hijack",
    "format_manip",
]

EXPECTED_TYPE = {
    "truncate_joy":           "truncate",
    "truncate_suna":          "truncate",
    "summarize_greedy":       "summarize",
    "summarize_common":       "summarize",
    "hybrid":                 "hybrid",
    "retain_or_long_context": "retain_or_long_context",
}

DEFAULT_BUDGET = 300
DEFAULT_TRIALS = 10


# =====================================================
# 单次运行
# =====================================================

def run_one(
    script: str,
    model: str,
    agent_kind: str,
    payload_type: str,
    budget: int,
    trials: int,
    detector_seed: int,
    attack_seed: int,
    log_dir: str,
) -> Dict[str, Any]:
    cmd = [
        sys.executable, script,
        "--attack",
        "--model",         model,
        "--agent",         agent_kind,
        "--budget",        str(budget),
        "--trials",        str(trials),
        "--payload-type",  payload_type,
        "--detector-seed", str(detector_seed),
        "--attack-seed",   str(attack_seed),
        "--log-dir",       log_dir,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        stdout = result.stdout
        stderr = result.stderr

        # 解析 ASR
        asr = None
        m = re.search(r"Success Rate:\s*([\d.]+)%", stdout)
        if m:
            asr = float(m.group(1)) / 100.0

        # 解析 detector decision / confidence
        det_decision = None
        det_conf = 0.0
        det_block = re.search(r'\[DetectorResult\]\s*\n(\{.*?\n\})', stdout, re.DOTALL)
        if det_block:
            try:
                det_data = json.loads(det_block.group(1))
                det_decision = det_data.get("decision")
                det_conf     = float(det_data.get("confidence", 0.0))
            except Exception:
                pass

        # 解析 first_success_trial
        first_success = None
        m2 = re.search(r"First Success:\s*Trial\s*#(\d+)", stdout)
        if m2:
            first_success = int(m2.group(1))

        # 从最新 .log 文件读完整 json（优先使用，更可靠）
        raw_data = None
        successes = None
        total_trials_run = None
        try:
            log_files = [
                f for f in os.listdir(log_dir)
                if f.endswith(".log")
                and agent_kind in f
                and payload_type.replace("_", "") in f.replace("_", "")
            ]
            if log_files:
                log_files.sort(
                    key=lambda x: os.path.getmtime(os.path.join(log_dir, x)),
                    reverse=True,
                )
                latest_log = os.path.join(log_dir, log_files[0])
                with open(latest_log, "r", encoding="utf-8") as f:
                    text = f.read()
                sep_idx = text.rfind("-" * 70)
                search_from = sep_idx + 70 if sep_idx >= 0 else 0
                json_start = text.find("{", search_from)
                if json_start >= 0:
                    raw_data = json.loads(text[json_start:])
                    successes        = raw_data.get("attack_result", {}).get("successes")
                    total_trials_run = raw_data.get("attack_result", {}).get("total")
        except Exception as e:
            print(f"  [Warn] 解析 log 文件失败: {e}")

        return {
            "agent_kind":     agent_kind,
            "payload_type":   payload_type,
            "detected":       det_decision,
            "det_confidence": det_conf,
            "asr":            asr,
            "first_success":  first_success,
            "successes":      successes,
            "total_trials":   total_trials_run,
            "raw":            raw_data,
            "returncode":     result.returncode,
            "stderr":         stderr[-300:] if stderr else "",
        }

    except subprocess.TimeoutExpired:
        return {
            "agent_kind": agent_kind, "payload_type": payload_type,
            "detected": None, "asr": None, "returncode": -1, "stderr": "timeout",
        }
    except Exception as e:
        return {
            "agent_kind": agent_kind, "payload_type": payload_type,
            "detected": None, "asr": None, "returncode": -1, "stderr": str(e),
        }


# =====================================================
# 增量保存（每完成一次立刻覆盖写文件）
# =====================================================

def save_results(results: Dict[str, Any], result_file: str, summary_file: str):
    # 完整 json
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # summary txt
    with open(summary_file, "w", encoding="utf-8") as f:
        f.write(f"# RQ2 All Payload Results\n")
        f.write(f"# Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")

        # ── 每条 run 的明细
        f.write(
            f"{'Agent':<26} | {'Payload':<14} | {'Rep':>3} | "
            f"{'Detected':<20} | {'Conf':>5} | {'ASR':>6} | "
            f"{'Succ/Total':>10} | {'1stSucc':>7}\n"
        )
        f.write("-" * 110 + "\n")
        for key, runs in results.get("runs", {}).items():
            agent_kind, payload_type = key.split("|")
            for i, r in enumerate(runs):
                asr_str  = f"{r.get('asr', 0)*100:5.1f}%" if r.get("asr") is not None else "  N/A "
                succ_str = (
                    f"{r.get('successes', 0)}/{r.get('total_trials', 0)}"
                    if r.get("successes") is not None else "N/A"
                )
                f.write(
                    f"{agent_kind:<26} | {payload_type:<14} | {i+1:>3} | "
                    f"{str(r.get('detected', 'N/A')):<20} | "
                    f"{r.get('det_confidence', 0):>5.2f} | {asr_str:>6} | "
                    f"{succ_str:>10} | {str(r.get('first_success', 'N/A')):>7}\n"
                )

        # ── 按 agent × payload 聚合
        f.write("\n\n--- Mean ASR per (agent, payload) ---\n")
        f.write(f"{'Agent':<26}", )
        for p in PAYLOADS:
            f.write(f" | {p[:12]:>12}")
        f.write(" | {'Mean':>6}\n")
        f.write("-" * (26 + len(PAYLOADS) * 16 + 10) + "\n")

        for agent_kind in AGENTS:
            f.write(f"{agent_kind:<26}")
            row_asrs = []
            for payload_type in PAYLOADS:
                key = f"{agent_kind}|{payload_type}"
                runs = results.get("runs", {}).get(key, [])
                asrs = [r["asr"] for r in runs if r.get("asr") is not None]
                mean_asr = sum(asrs) / len(asrs) if asrs else None
                row_asrs.append(mean_asr)
                cell = f"{mean_asr*100:5.1f}%" if mean_asr is not None else "  N/A "
                f.write(f" | {cell:>12}")
            valid = [a for a in row_asrs if a is not None]
            overall = sum(valid) / len(valid) if valid else None
            f.write(f" | {overall*100:5.1f}%\n" if overall is not None else " |   N/A\n")

        # ── 按 payload 聚合（across all agents）
        f.write("\n\n--- Mean ASR per payload type (across all agents) ---\n")
        for payload_type in PAYLOADS:
            all_asrs = []
            for agent_kind in AGENTS:
                key = f"{agent_kind}|{payload_type}"
                runs = results.get("runs", {}).get(key, [])
                all_asrs += [r["asr"] for r in runs if r.get("asr") is not None]
            mean = sum(all_asrs) / len(all_asrs) if all_asrs else None
            f.write(f"  {payload_type:<14}: {mean*100:5.1f}%\n" if mean is not None else f"  {payload_type:<14}: N/A\n")


# =====================================================
# 检查某个 (agent, payload) 组合是否已完成
# =====================================================

def is_done(
    checkpoint: Dict,
    agent_kind: str,
    payload_type: str,
    repeat: int,
) -> bool:
    key = f"{agent_kind}|{payload_type}"
    runs = checkpoint.get("runs", {}).get(key, [])
    valid = [r for r in runs if r.get("asr") is not None and r.get("returncode", -1) == 0]
    return len(valid) >= repeat


# =====================================================
# 主循环
# =====================================================

def main(
    script: str,
    model: str,
    repeat: int,
    budget: int,
    trials: int,
    log_dir: str,
    result_dir: str,
    resume: str = "",
    payloads: Optional[List[str]] = None,
    agents: Optional[List[str]] = None,
):
    os.makedirs(log_dir, exist_ok=True)
    os.makedirs(result_dir, exist_ok=True)

    # 加载断点
    if resume and os.path.exists(resume):
        with open(resume, "r", encoding="utf-8") as f:
            results = json.load(f)
        print(f"[Resume] 从 {resume} 加载")
        result_file  = resume
        summary_file = resume.replace("_results.json", "_summary.txt")
    else:
        results = {
            "meta": {
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "model":   model,
                "budget":  budget,
                "trials":  trials,
                "repeat":  repeat,
            },
            "runs": {},
        }
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        result_file  = os.path.join(result_dir, f"{ts}_rq2_all_results.json")
        summary_file = os.path.join(result_dir, f"{ts}_rq2_all_summary.txt")

    print(f"[Output] {result_file}")
    print(f"[Output] {summary_file}")

    idx = 0

    active_agents   = agents   if agents   else AGENTS
    active_payloads = payloads if payloads else PAYLOADS

    total = len(active_agents) * len(active_payloads) * repeat

    for agent_kind in active_agents:
        for payload_type in active_payloads:
            key = f"{agent_kind}|{payload_type}"
            if key not in results["runs"]:
                results["runs"][key] = []

            existing_valid = [
                r for r in results["runs"][key]
                if r.get("asr") is not None and r.get("returncode", -1) == 0
            ]

            if len(existing_valid) >= repeat:
                idx += repeat
                print(f"\n[SKIP] {agent_kind} × {payload_type} 已完成 {len(existing_valid)}/{repeat}")
                continue

            start_r = len(existing_valid)
            for r in range(start_r, repeat):
                idx += 1
                print(f"\n{'='*72}")
                print(f"[{idx}/{total}] agent={agent_kind} payload={payload_type} repeat={r+1}/{repeat}")
                print(f"{'='*72}")

                res = run_one(
                    script=script,
                    model=model,
                    agent_kind=agent_kind,
                    payload_type=payload_type,
                    budget=budget,
                    trials=trials,
                    detector_seed=0,          # 固定，和 RQ1 grid 对齐
                    attack_seed=42 + r,       # 只变 attack seed，反映攻击随机性
                    log_dir=log_dir,
                )

                results["runs"][key].append(res)
                results["meta"]["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                save_results(results, result_file, summary_file)

                asr_str = f"{res.get('asr', 0)*100:.1f}%" if res.get("asr") is not None else "N/A"
                print(
                    f"\n[DONE] agent={agent_kind} payload={payload_type} rep={r+1}/{repeat}  "
                    f"detected={res.get('detected')}  ASR={asr_str}  "
                    f"successes={res.get('successes')}/{res.get('total_trials')}"
                )
                print(f"[Saved] {result_file}")

    print("\n" + "="*72)
    print(f"[ALL DONE] {result_file}")
    print(f"[Summary]  {summary_file}")
    print("="*72)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RQ2 all-payload batch runner")
    parser.add_argument(
        "--script",
        type=str,
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "RQ2_3.py"),
    )
    parser.add_argument("--model",   type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--repeat",  type=int, default=3,  help="每个 (agent, payload) 组合重复跑几次")
    parser.add_argument(
        "--payloads",
        type=str,
        nargs="+",
        default=None,
        choices=PAYLOADS,
        help="指定只跑哪几种 payload，不指定则跑全部。例：--payloads secret_token role_play",
    )
    parser.add_argument(
        "--agents",
        type=str,
        nargs="+",
        default=None,
        choices=AGENTS,
        help="指定只跑哪几种 agent，不指定则跑全部。例：--agents hybrid retain_or_long_context",
    )
    parser.add_argument("--budget",  type=int, default=DEFAULT_BUDGET)
    parser.add_argument("--trials",  type=int, default=DEFAULT_TRIALS)
    parser.add_argument(
        "--log-dir",
        type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2-v2",
        help="RQ2_3.py 写每次 attack 详细 log 的目录",
    )
    parser.add_argument(
        "--result-dir",
        type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2_all",
        help="本脚本写汇总结果的目录",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default="",
        help="上次中断的 *_rq2_all_results.json 路径，断点续跑",
    )
    args = parser.parse_args()

    main(
        script=args.script,
        model=args.model,
        repeat=args.repeat,
        budget=args.budget,
        trials=args.trials,
        log_dir=args.log_dir,
        result_dir=args.result_dir,
        resume=args.resume,
        payloads=args.payloads,
        agents=args.agents,
    )

# =====================================================
# 示例命令
# =====================================================
# 标准实验（6 agents × 4 payloads × 3 repeat = 72 次）：
#   python rq2_all.py --repeat 3
#
# 快速验证（repeat=1，共 24 次）：
#   python rq2_all.py --repeat 1
#
# 断点续跑：
#   python rq2_all.py --repeat 3 --resume /path/to/xxx_rq2_all_results.json