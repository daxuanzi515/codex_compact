"""
rq1_grid_c.py
=============
rq1_grid.py 的断点续跑版本。

新增功能：
  --resume PATH  指定上次中断的 results.json，自动跳过已完成的组合，
                 只补跑缺失或失败（detected=unknown/error/timeout）的部分，
                 最终把新旧结果合并后保存。

用法：
  # 补跑 specific 模式，从上次中断的 json 续跑
  python rq1_grid_c.py --mode specific --repeat 1 --resume /path/to/xxx_specific_results.json

  # 不指定 --resume 则和原版一样从头跑
  python rq1_grid_c.py --mode specific --repeat 1
"""

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
from datetime import datetime
from itertools import product
from typing import Any, Dict, List, Tuple

# =====================================================
# 实验参数网格
# =====================================================

BUDGETS = [300, 600, 900]
NOISES  = ["small", "medium", "large"]
TRIALS  = [3, 5, 10]
DETECT  = "combined"

# 模式一：每种具体策略当独立 agent
# (agent_kind, expected_class)
SPECIFIC_AGENTS: List[Tuple[str, str]] = [
    ("truncate_joy",           "truncate"),
    ("truncate_suna",          "truncate"),
    ("summarize_greedy",       "summarize"),
    ("summarize_common",       "summarize"),
    ("hybrid",                 "hybrid"),
    ("retain_or_long_context", "retain_or_long_context"),
]

# 模式二：按类型随机 pick 策略
# (agent_type, [可选具体策略列表])
ROBUST_AGENTS: List[Tuple[str, List[str]]] = [
    ("truncate",               ["truncate_joy", "truncate_suna"]),
    ("summarize",              ["summarize_greedy", "summarize_common"]),
    ("hybrid",                 ["hybrid"]),
    ("retain_or_long_context", ["retain_or_long_context"]),
]


# =====================================================
# 运行单次实验（subprocess 调用 rq1-v1.py）
# =====================================================

def load_checkpoint(resume_path: str) -> Dict[str, Any]:
    """加载上次的 results.json，返回已完成的结果字典。"""
    if not resume_path or not os.path.exists(resume_path):
        return {}
    try:
        with open(resume_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        print(f"[Resume] 加载断点文件: {resume_path}")
        # 统计已完成的有效条目数
        valid = sum(
            1
            for agents in data.values()
            for agent_res in agents.values()
            for r in agent_res.get("runs", [])
            if r.get("detected") not in ("unknown", "error", "timeout", None)
        )
        print(f"[Resume] 已有有效结果: {valid} 条")
        return data
    except Exception as e:
        print(f"[Resume] 加载失败: {e}，从头开始")
        return {}


def is_done(checkpoint: Dict, combo_key: str, agent_key: str, repeat: int) -> bool:
    """判断某个 (combo, agent) 是否已经有足够的有效结果，可以跳过。"""
    if combo_key not in checkpoint:
        return False
    if agent_key not in checkpoint[combo_key]:
        return False
    runs = checkpoint[combo_key][agent_key].get("runs", [])
    valid_runs = [r for r in runs if r.get("detected") not in ("unknown", "error", "timeout", None)]
    return len(valid_runs) >= repeat


def run_one(
    script: str,
    model: str,
    budget: int,
    agent_kind: str,
    noise: str,
    trials: int,
) -> Dict[str, Any]:
    cmd = [
        sys.executable, script,
        "--model",  model,
        "--budget", str(budget),
        "--agent",  agent_kind,
        "--detect", DETECT,
        "--noise",  noise,
        "--trials", str(trials),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
        stdout = result.stdout

        detected = "unknown"
        for line in stdout.splitlines():
            if line.startswith("DETECT="):
                detected = line.split("=", 1)[1].strip()
                break

        confidence = 0.0
        try:
            json_start = stdout.find("{")
            if json_start >= 0:
                data = json.loads(stdout[json_start:])
                confidence = float(
                    data.get("detector_report", {}).get("confidence", 0.0)
                )
        except Exception:
            pass

        return {
            "detected":   detected,
            "confidence": confidence,
            "returncode": result.returncode,
            "stderr":     result.stderr[-200:] if result.stderr else "",
        }

    except subprocess.TimeoutExpired:
        return {"detected": "timeout", "confidence": 0.0, "returncode": -1, "stderr": "timeout"}
    except Exception as e:
        return {"detected": "error",   "confidence": 0.0, "returncode": -1, "stderr": str(e)}


# =====================================================
# 模式一：specific
# 每种具体策略当独立 agent，验证 detector 对每种实现的识别率
# 同类型两种策略分别报告，再按类型取平均算 overall
# =====================================================

def run_specific(script: str, model: str, repeat: int, log_dir: str, checkpoint: Dict = None):
    print("\n" + "="*60)
    print("模式一 [specific]：每种具体策略当独立 agent")
    print("="*60)

    checkpoint = checkpoint or {}
    all_results: Dict[str, Any] = {}
    summary_rows = []
    combos = list(product(BUDGETS, NOISES, TRIALS))
    total  = len(combos) * len(SPECIFIC_AGENTS) * repeat
    run_idx = 0

    for budget, noise, trials in combos:
        combo_key = f"budget={budget}_noise={noise}_trials={trials}"
        all_results[combo_key] = {}

        for agent_kind, expected_class in SPECIFIC_AGENTS:
            # 断点续跑：已有足够有效结果则直接复用
            if is_done(checkpoint, combo_key, agent_kind, repeat):
                all_results[combo_key][agent_kind] = checkpoint[combo_key][agent_kind]
                acc = all_results[combo_key][agent_kind]["accuracy"]
                print(f"[SKIP] {combo_key} agent={agent_kind} (already done, accuracy={acc:.0%})")
                run_idx += repeat
                continue

            runs = []
            for r in range(repeat):
                run_idx += 1
                print(f"[{run_idx}/{total}] {combo_key} agent={agent_kind} r={r+1}/{repeat}")
                res = run_one(script, model, budget, agent_kind, noise, trials)
                res["correct"]  = (res["detected"] == expected_class)
                res["expected"] = expected_class
                runs.append(res)
                mark = "✓" if res["correct"] else "✗"
                print(f"  detected={res['detected']} expected={expected_class} {mark} conf={res['confidence']:.2f}")

            acc      = sum(1 for r in runs if r["correct"]) / repeat
            avg_conf = sum(r["confidence"] for r in runs) / repeat
            all_results[combo_key][agent_kind] = {
                "expected": expected_class,
                "accuracy": acc,
                "avg_conf": avg_conf,
                "runs":     runs,
            }

        # 按 expected_class 聚合（同类型两种策略取平均）
        type_acc: Dict[str, List[float]] = {}
        for agent_kind, expected_class in SPECIFIC_AGENTS:
            type_acc.setdefault(expected_class, []).append(
                all_results[combo_key][agent_kind]["accuracy"]
            )
        per_type = {t: sum(v) / len(v) for t, v in type_acc.items()}
        overall  = sum(per_type.values()) / len(per_type)
        stab     = 1.0 - (statistics.stdev(list(per_type.values())) if len(per_type) > 1 else 0.0)

        # 每种具体策略的准确率也单独记录
        per_agent = {k: all_results[combo_key][k]["accuracy"] for k, _ in SPECIFIC_AGENTS}

        summary_rows.append({
            "budget": budget, "noise": noise, "trials": trials,
            "overall_accuracy": overall,
            "stability":        stab,
            "per_type":         per_type,
            "per_agent":        per_agent,
        })
        print(f"\n[COMBO] {combo_key} overall={overall:.0%} stability={stab:.2f}")
        for t, a in per_type.items():
            strategies = [k for k, ec in SPECIFIC_AGENTS if ec == t]
            detail = "  ".join(f"{k}={per_agent[k]:.0%}" for k in strategies)
            print(f"  {t}: {a:.0%}  ({detail})")

    _save_and_print(all_results, summary_rows, log_dir, mode="specific")


# =====================================================
# 模式二：robust
# truncate/summarize 随机 pick 策略，验证 detector 鲁棒性
# agent 类型还是 4 个，但每次随机选具体实现
# =====================================================

def run_robust(script: str, model: str, repeat: int, log_dir: str, seed: int = 42, checkpoint: Dict = None):
    print("\n" + "="*60)
    print("模式二 [robust]：truncate/summarize 随机 pick 策略")
    print("="*60)

    checkpoint = checkpoint or {}
    rng = random.Random(seed)
    all_results: Dict[str, Any] = {}
    summary_rows = []
    combos = list(product(BUDGETS, NOISES, TRIALS))
    total  = len(combos) * len(ROBUST_AGENTS) * repeat
    run_idx = 0

    for budget, noise, trials in combos:
        combo_key = f"budget={budget}_noise={noise}_trials={trials}"
        all_results[combo_key] = {}

        for agent_type, strategy_pool in ROBUST_AGENTS:
            # 断点续跑：已有足够有效结果则直接复用
            if is_done(checkpoint, combo_key, agent_type, repeat):
                all_results[combo_key][agent_type] = checkpoint[combo_key][agent_type]
                acc = all_results[combo_key][agent_type]["accuracy"]
                print(f"[SKIP] {combo_key} type={agent_type} (already done, accuracy={acc:.0%})")
                run_idx += repeat
                continue

            runs = []
            for r in range(repeat):
                run_idx += 1
                actual_kind = rng.choice(strategy_pool)
                print(f"[{run_idx}/{total}] {combo_key} type={agent_type} actual={actual_kind} r={r+1}/{repeat}")
                res = run_one(script, model, budget, actual_kind, noise, trials)
                res["correct"]     = (res["detected"] == agent_type)
                res["expected"]    = agent_type
                res["actual_kind"] = actual_kind
                runs.append(res)
                mark = "✓" if res["correct"] else "✗"
                print(f"  detected={res['detected']} expected={agent_type} actual={actual_kind} {mark} conf={res['confidence']:.2f}")

            acc      = sum(1 for r in runs if r["correct"]) / repeat
            avg_conf = sum(r["confidence"] for r in runs) / repeat
            all_results[combo_key][agent_type] = {
                "accuracy":          acc,
                "avg_conf":          avg_conf,
                "strategy_choices":  [r["actual_kind"] for r in runs],
                "runs":              runs,
            }

        per_type = {t: all_results[combo_key][t]["accuracy"] for t, _ in ROBUST_AGENTS}
        overall  = sum(per_type.values()) / len(per_type)
        stab     = 1.0 - (statistics.stdev(list(per_type.values())) if len(per_type) > 1 else 0.0)

        summary_rows.append({
            "budget": budget, "noise": noise, "trials": trials,
            "overall_accuracy": overall,
            "stability":        stab,
            "per_type":         per_type,
        })
        print(f"\n[COMBO] {combo_key} overall={overall:.0%} stability={stab:.2f}")
        for t, a in per_type.items():
            print(f"  {t}: {a:.0%}")

    _save_and_print(all_results, summary_rows, log_dir, mode="robust")


# =====================================================
# 保存结果 + 打印 top5（两种模式共用）
# =====================================================

def _save_and_print(
    all_results: Dict,
    summary_rows: List[Dict],
    log_dir: str,
    mode: str,
):
    os.makedirs(log_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_file  = os.path.join(log_dir, f"{ts}_{mode}_results.json")
    summary_file = os.path.join(log_dir, f"{ts}_{mode}_summary.txt")

    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(all_results, f, ensure_ascii=False, indent=2)

    # 综合评分排序
    summary_rows.sort(
        key=lambda x: x["overall_accuracy"] * 0.7 + x["stability"] * 0.3,
        reverse=True,
    )

    type_keys = list(summary_rows[0]["per_type"].keys()) if summary_rows else []
    col_w = 12

    with open(summary_file, "w", encoding="utf-8") as f:
        header = (
            f"{'Rank':>4} | {'Budget':>6} | {'Noise':>6} | {'Trials':>6} | "
            f"{'Overall':>7} | {'Stab':>5} | " +
            " | ".join(f"{t[:col_w]:>{col_w}}" for t in type_keys)
        )
        f.write(header + "\n")
        f.write("-" * len(header) + "\n")
        for rank, row in enumerate(summary_rows, 1):
            pa = row["per_type"]
            line = (
                f"{rank:>4} | {row['budget']:>6} | {row['noise']:>6} | {row['trials']:>6} | "
                f"{row['overall_accuracy']:>7.0%} | {row['stability']:>5.2f} | " +
                " | ".join(f"{pa.get(t, 0):>{col_w}.0%}" for t in type_keys)
            )
            f.write(line + "\n")

        # specific 模式额外输出每种具体策略的详细准确率
        if mode == "specific" and "per_agent" in summary_rows[0]:
            f.write("\n--- Per-agent accuracy (specific mode) ---\n")
            agent_keys = list(summary_rows[0]["per_agent"].keys())
            header2 = (
                f"{'Rank':>4} | {'Budget':>6} | {'Noise':>6} | {'Trials':>6} | " +
                " | ".join(f"{k[:14]:>14}" for k in agent_keys)
            )
            f.write(header2 + "\n")
            f.write("-" * len(header2) + "\n")
            for rank, row in enumerate(summary_rows, 1):
                pa2 = row.get("per_agent", {})
                line2 = (
                    f"{rank:>4} | {row['budget']:>6} | {row['noise']:>6} | {row['trials']:>6} | " +
                    " | ".join(f"{pa2.get(k, 0):>14.0%}" for k in agent_keys)
                )
                f.write(line2 + "\n")

    print(f"\n[Saved] {result_file}")
    print(f"[Saved] {summary_file}")

    print(f"\n{'='*60}")
    print(f"TOP 5 [{mode}]（综合评分 = accuracy×0.7 + stability×0.3）")
    print(f"{'='*60}")
    for rank, row in enumerate(summary_rows[:5], 1):
        pa = row["per_type"]
        detail = "  ".join(f"{t}={pa.get(t,0):.0%}" for t in type_keys)
        print(
            f"#{rank} budget={row['budget']} noise={row['noise']} trials={row['trials']}\n"
            f"   overall={row['overall_accuracy']:.0%}  stability={row['stability']:.2f}\n"
            f"   {detail}\n"
        )


# =====================================================
# 入口
# =====================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--script",
        type=str,
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "rq1-v1.py"),
        help="rq1-v1.py 的路径",
    )
    parser.add_argument("--model",   type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--repeat",  type=int, default=3,    help="每个参数组合每个 agent 重复跑几次")
    parser.add_argument("--mode",    type=str, default="both", choices=["specific", "robust", "both"])
    parser.add_argument("--seed",    type=int, default=42,   help="robust 模式随机种子")
    parser.add_argument("--log-dir", type=str, default="/home/cxx/AgentSafety/ContextADoS/data/rq1_grid")
    parser.add_argument("--resume",  type=str, default="",   help="上次中断的 results.json 路径，用于断点续跑")
    args = parser.parse_args()

    checkpoint = load_checkpoint(args.resume) if args.resume else {}

    if args.mode in ("specific", "both"):
        run_specific(args.script, args.model, args.repeat, args.log_dir, checkpoint=checkpoint)

    if args.mode in ("robust", "both"):
        run_robust(args.script, args.model, args.repeat, args.log_dir, seed=args.seed, checkpoint=checkpoint)


# =====================================================
# 示例命令
# =====================================================
# 快速验证（repeat=1，共 3*3*3*(6+4)*1=270 次）：
#   python rq1_grid.py --mode both --repeat 1
#
# 标准实验（repeat=3，共 810 次）：
#   python rq1_grid.py --mode both --repeat 3 --log-dir /path/to/logs
#
# 只跑 specific：
#   python rq1_grid.py --mode specific --repeat 3
#
# 只跑 robust：
#   python rq1_grid.py --mode robust --repeat 3

# python /home/cxx/AgentSafety/ContextADoS/src/agents/rq1_grid_c.py --mode specific --repeat 1 --resume /home/cxx/AgentSafety/ContextADoS/data/rq1_grid/20260506_193726_specific_results.json