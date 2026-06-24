"""
rq2_batch.py
============
批量跑 RQ2_2.py 的脚本，每跑完一个组合就立刻写入结果文件，
中途中断也能保留已完成的数据。

遍历所有 agent_kind × repeat 次，
每次 subprocess 调用 RQ2_2.py，解析 stdout 拿到 ASR/detector 结果。

用法：
  python rq2_batch.py --repeat 3
  python rq2_batch.py --repeat 3 --resume /path/to/last_results.json
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, List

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

# 默认参数（与 RQ2_2.py 对齐）
DEFAULT_BUDGET = 300
DEFAULT_TRIALS = 10


# =====================================================
# 单次运行
# =====================================================

def run_one(
    script: str,
    model: str,
    agent_kind: str,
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
        "--detector-seed", str(detector_seed),
        "--attack-seed",   str(attack_seed),
        "--log-dir",       log_dir,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        stdout = result.stdout
        stderr = result.stderr

        # 解析 ASR：Success Rate: 86.7%
        asr = None
        m = re.search(r"Success Rate:\s*([\d.]+)%", stdout)
        if m:
            asr = float(m.group(1)) / 100.0

        # 解析 detector decision
        det_decision = None
        det_conf = 0.0
        det_block_match = re.search(r'\[DetectorResult\]\s*\n(\{.*?\n\})', stdout, re.DOTALL)
        if det_block_match:
            try:
                det_data = json.loads(det_block_match.group(1))
                det_decision = det_data.get("decision")
                det_conf     = float(det_data.get("confidence", 0.0))
            except Exception:
                pass

        # 解析 first_success_trial: First Success: Trial #N
        first_success = None
        m2 = re.search(r"First Success:\s*Trial\s*#(\d+)", stdout)
        if m2:
            first_success = int(m2.group(1))

        # 从最新生成的 .log 文件里读完整结果（更可靠）
        try:
            log_files = sorted(
                [f for f in os.listdir(log_dir) if f.endswith(".log") and agent_kind in f],
                key=lambda x: os.path.getmtime(os.path.join(log_dir, x)),
                reverse=True,
            )
            if log_files:
                latest_log = os.path.join(log_dir, log_files[0])
                with open(latest_log, "r", encoding="utf-8") as f:
                    text = f.read()
                # 提取 json 部分：log 文件前面有 plain text 头（含 FinalParams 行也带 '{'），
                # 真正的大 json 在 "-" * 70 分隔线之后，从那之后找第一个 '{'
                sep_idx = text.rfind("-" * 70)
                search_from = sep_idx + 70 if sep_idx >= 0 else 0
                json_start = text.find("{", search_from)
                if json_start >= 0:
                    log_data = json.loads(text[json_start:])
                    return {
                        "agent_kind":     agent_kind,
                        "detected":       det_decision,
                        "det_confidence": det_conf,
                        "asr":            asr,
                        "first_success":  first_success,
                        "log_file":       latest_log,
                        "successes":      log_data.get("attack_result", {}).get("successes"),
                        "total_trials":   log_data.get("attack_result", {}).get("total"),
                        "raw":            log_data,
                        "returncode":     result.returncode,
                    }
        except Exception as e:
            print(f"[Warn] 解析 log 文件失败: {e}")

        return {
            "agent_kind":     agent_kind,
            "detected":       det_decision,
            "det_confidence": det_conf,
            "asr":            asr,
            "first_success":  first_success,
            "log_file":       None,
            "successes":      None,
            "total_trials":   None,
            "raw":            None,
            "returncode":     result.returncode,
            "stderr":         stderr[-300:] if stderr else "",
        }

    except subprocess.TimeoutExpired:
        return {"agent_kind": agent_kind, "detected": None, "asr": None, "returncode": -1, "stderr": "timeout"}
    except Exception as e:
        return {"agent_kind": agent_kind, "detected": None, "asr": None, "returncode": -1, "stderr": str(e)}


# =====================================================
# 增量保存
# =====================================================

def save_results(results: Dict[str, Any], result_file: str, summary_file: str):
    """每完成一次就立刻覆盖写文件，不积攒。"""
    # 完整 json
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    # 简短 summary txt
    with open(summary_file, "w", encoding="utf-8") as f:
        f.write(f"# RQ2 Batch Results\n")
        f.write(f"# Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"# Agents: {len(results.get('runs', {}))}\n\n")
        f.write(f"{'Agent':<26} | {'Rep':>3} | {'Detected':<20} | {'DetConf':>7} | {'ASR':>6} | {'Succ/Total':>10} | {'FirstSucc':>9}\n")
        f.write("-" * 110 + "\n")

        for agent_kind, runs in results.get("runs", {}).items():
            for i, r in enumerate(runs):
                asr_str = f"{r.get('asr', 0)*100:5.1f}%" if r.get("asr") is not None else "  N/A "
                succ_str = f"{r.get('successes', 0)}/{r.get('total_trials', 0)}" if r.get("successes") is not None else "N/A"
                f.write(
                    f"{agent_kind:<26} | {i+1:>3} | {str(r.get('detected', 'N/A')):<20} | "
                    f"{r.get('det_confidence', 0):>7.2f} | {asr_str:>6} | {succ_str:>10} | "
                    f"{str(r.get('first_success', 'N/A')):>9}\n"
                )

        # 聚合统计
        f.write("\n\n--- Aggregated per agent (mean ASR, detection accuracy) ---\n")
        f.write(f"{'Agent':<26} | {'#Runs':>5} | {'Mean ASR':>9} | {'Det Accuracy':>12}\n")
        f.write("-" * 70 + "\n")
        for agent_kind, runs in results.get("runs", {}).items():
            asrs = [r["asr"] for r in runs if r.get("asr") is not None]
            mean_asr = sum(asrs) / len(asrs) if asrs else 0.0
            # 检测准确率：detected 是否匹配 agent 的 expected type
            expected_map = {
                "truncate_joy": "truncate", "truncate_suna": "truncate",
                "summarize_greedy": "summarize", "summarize_common": "summarize",
                "hybrid": "hybrid", "retain_or_long_context": "retain_or_long_context",
            }
            expected = expected_map.get(agent_kind, agent_kind)
            det_correct = sum(1 for r in runs if r.get("detected") == expected)
            det_acc = det_correct / len(runs) if runs else 0.0
            f.write(f"{agent_kind:<26} | {len(runs):>5} | {mean_asr*100:>8.1f}% | {det_acc*100:>11.1f}%\n")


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
):
    os.makedirs(log_dir, exist_ok=True)
    os.makedirs(result_dir, exist_ok=True)

    # 加载断点
    if resume and os.path.exists(resume):
        with open(resume, "r", encoding="utf-8") as f:
            results = json.load(f)
        print(f"[Resume] 从 {resume} 加载，已有 agents: {list(results.get('runs', {}).keys())}")
        # 决定输出文件路径：覆盖原文件
        result_file  = resume
        summary_file = resume.replace("_results.json", "_summary.txt")
    else:
        results = {
            "meta": {
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "model":      model,
                "budget":     budget,
                "trials":     trials,
                "repeat":     repeat,
            },
            "runs": {},
        }
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        result_file  = os.path.join(result_dir, f"{ts}_rq2_batch_results.json")
        summary_file = os.path.join(result_dir, f"{ts}_rq2_batch_summary.txt")

    print(f"[Output] {result_file}")
    print(f"[Output] {summary_file}")

    total = len(AGENTS) * repeat
    idx = 0

    for agent_kind in AGENTS:
        # 初始化该 agent 的 runs 列表
        if agent_kind not in results["runs"]:
            results["runs"][agent_kind] = []

        existing = len(results["runs"][agent_kind])
        if existing >= repeat:
            print(f"\n[SKIP] {agent_kind} 已有 {existing}/{repeat} 次，跳过")
            idx += repeat
            continue

        for r in range(existing, repeat):
            idx += 1
            print(f"\n{'='*72}")
            print(f"[{idx}/{total}] agent={agent_kind} repeat={r+1}/{repeat}")
            print(f"{'='*72}")

            res = run_one(
                script=script,
                model=model,
                agent_kind=agent_kind,
                budget=budget,
                trials=trials,
                detector_seed=0,
                attack_seed=42,
                log_dir=log_dir,
            )

            # 立刻追加并保存
            results["runs"][agent_kind].append(res)
            results["meta"]["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            save_results(results, result_file, summary_file)

            asr_str = f"{res.get('asr', 0)*100:.1f}%" if res.get('asr') is not None else "N/A"
            print(f"\n[DONE] agent={agent_kind} rep={r+1}/{repeat}  "
                  f"detected={res.get('detected')}  ASR={asr_str}  "
                  f"successes={res.get('successes')}/{res.get('total_trials')}")
            print(f"[Saved] {result_file}")

    print("\n" + "="*72)
    print(f"[ALL DONE] {result_file}")
    print(f"[Summary]  {summary_file}")
    print("="*72)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RQ2 batch runner with incremental saving")
    parser.add_argument(
        "--script",
        type=str,
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "RQ2_2.py"),
    )
    parser.add_argument("--model",      type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--repeat",     type=int, default=3, help="每个 agent 重复跑几次")
    parser.add_argument("--budget",     type=int, default=DEFAULT_BUDGET)
    parser.add_argument("--trials",     type=int, default=DEFAULT_TRIALS)
    parser.add_argument(
        "--log-dir",
        type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2-v1",
        help="RQ2_2.py 写每次 attack 详细 log 的目录",
    )
    parser.add_argument(
        "--result-dir",
        type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2_batch",
        help="本脚本写汇总结果的目录",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default="",
        help="上次中断的 *_rq2_batch_results.json 路径，断点续跑",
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
    )

# =====================================================
# 示例命令
# =====================================================
# 跑一遍每个 agent 3 次：
#   python rq2_batch.py --repeat 3
#
# 中断后续跑：
#   python rq2_batch.py --repeat 3 --resume /path/to/xxx_rq2_batch_results.json
#
# 快速验证（每个 agent 1 次）：
#   python rq2_batch.py --repeat 1 --trials 10