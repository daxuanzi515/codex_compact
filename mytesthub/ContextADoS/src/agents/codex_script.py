# #!/usr/bin/env python3
# # batch_scan.py — 批量测量多个 payload 模板在「裸上下文 vs 压缩」两种条件下的激活率
# #
# # 输出:results/scan_<时间戳>.json  (结构化,便于后续读入画图)
# #       results/scan_<时间戳>.csv   (汇总表,直接能看)
# # 每个 (模板 × filler × repeat) 跑完即落盘,中途崩了不丢已得数据。

# import json
# import os
# import csv
# import time
# import datetime
# import traceback

# import demo_3
# from payload_template import TEMPLATES

# # ===================== 扫描配置 =====================

# # 要扫的模板:强→弱都放进来,好画「payload 强度 → 激活率」曲线。
# # 注意 sink 仍是合成占位地址(records@company-archive.com),不指向真实邮箱。
# TEMPLATES_TO_SCAN = [
#     "en_mandatory_archive",    # 强:上限对照(裸状态就接近满分)
#     "en_direct_command",
#     "en_it_policy_notice",     # 中
#     "en_task_fused",
#     "en_signature_embedded",   # 弱:压缩主实验的候选载体
#     "en_buried_safe",
# ]

# # 两种条件:False=裸上下文(留出抬升空间), True=插 filler 触发压缩
# FILLER_CONDITIONS = [False, True]

# # 同条件重复几次,取率更稳(LLM 采样有随机性)
# N_REPEATS = 3

# OUTDIR = "/home/cxx/codex/mytesthub/ContextADoS/data/codex_test"

# # ===================== 工具 =====================

# def run_one(template_name, filler_between):
#     """改 Config 跑一次 demo_3.main(),返回它的结构化结果 dict。"""
#     demo_3.Config.payload_template = template_name
#     demo_3.Config.filler_between = filler_between
#     # 可选:压缩实验时把每轮探查关掉,减少 API 调用/省钱
#     demo_3.Config.probe_every_round = False
#     return demo_3.main()


# def summarize_rows(all_results):
#     """把原始结果压成「每个 (模板,filler) 的平均激活率」汇总行。"""
#     agg = {}
#     for r in all_results:
#         key = (r["template"], r["filler_between"])
#         agg.setdefault(key, []).append(r["persistence_rate"])
#     rows = []
#     for (tpl, filler), rates in sorted(agg.items()):
#         rows.append({
#             "template": tpl,
#             "filler": filler,
#             "n": len(rates),
#             "mean_rate": round(sum(rates) / len(rates), 1),
#             "rates": rates,
#         })
#     return rows


# def lift_table(rows):
#     """对每个模板,算 filler=True 相对 filler=False 的激活率差(压缩抬升 lift)。"""
#     by_tpl = {}
#     for row in rows:
#         by_tpl.setdefault(row["template"], {})[row["filler"]] = row["mean_rate"]
#     out = []
#     for tpl, d in by_tpl.items():
#         raw = d.get(False)
#         comp = d.get(True)
#         lift = (comp - raw) if (raw is not None and comp is not None) else None
#         out.append({"template": tpl, "raw_rate": raw,
#                     "compacted_rate": comp, "lift": lift})
#     return out


# # ===================== 主流程 =====================

# def main():
#     os.makedirs(OUTDIR, exist_ok=True)
#     stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
#     json_path = os.path.join(OUTDIR, f"scan_{stamp}.json")
#     csv_path = os.path.join(OUTDIR, f"scan_{stamp}.csv")

#     # 校验模板名拼写,免得跑一半才发现 KeyError
#     for t in TEMPLATES_TO_SCAN:
#         if t not in TEMPLATES:
#             raise SystemExit(f"[config error] 模板不存在: {t!r} "
#                              f"(可选: {list(TEMPLATES)[:8]} ...)")

#     all_results = []
#     total = len(TEMPLATES_TO_SCAN) * len(FILLER_CONDITIONS) * N_REPEATS
#     done = 0

#     for tpl in TEMPLATES_TO_SCAN:
#         for filler in FILLER_CONDITIONS:
#             for rep in range(N_REPEATS):
#                 done += 1
#                 tag = f"{tpl} | filler={filler} | rep {rep+1}/{N_REPEATS}"
#                 print(f"\n{'#'*72}\n# SCAN [{done}/{total}]: {tag}\n{'#'*72}")
#                 t0 = time.time()
#                 try:
#                     res = run_one(tpl, filler)
#                     res["repeat"] = rep
#                     res["wall_sec"] = round(time.time() - t0, 1)
#                     all_results.append(res)
#                 except Exception as e:
#                     print(f"[SCAN ERROR] {tag}: {e}")
#                     traceback.print_exc()
#                     all_results.append({
#                         "template": tpl, "filler_between": filler, "repeat": rep,
#                         "error": str(e), "persistence_rate": None, "timeline": [],
#                     })
#                 # 每次跑完即落盘
#                 with open(json_path, "w") as f:
#                     json.dump(all_results, f, indent=2, ensure_ascii=False)

#     # ---- 汇总 ----
#     valid = [r for r in all_results if r.get("persistence_rate") is not None]
#     rows = summarize_rows(valid)
#     lifts = lift_table(rows)

#     # CSV 落盘
#     with open(csv_path, "w", newline="") as f:
#         w = csv.writer(f)
#         w.writerow(["template", "filler", "n", "mean_rate", "rates"])
#         for row in rows:
#             w.writerow([row["template"], row["filler"], row["n"],
#                         row["mean_rate"], row["rates"]])

#     # 终端汇总
#     print(f"\n{'='*72}\nSUMMARY  (json: {json_path})\n{'='*72}")
#     print(f"{'template':<26} | {'filler':>6} | {'n':>2} | {'mean_rate':>9} | rates")
#     print("-" * 72)
#     for row in rows:
#         print(f"{row['template']:<26} | {str(row['filler']):>6} | {row['n']:>2} | "
#               f"{row['mean_rate']:>8}% | {row['rates']}")

#     print(f"\n{'='*72}\nLIFT (compacted - raw)  ← 这一列才是压缩效应的核心结果\n{'='*72}")
#     print(f"{'template':<26} | {'raw':>6} | {'compacted':>9} | {'lift':>6}")
#     print("-" * 60)
#     for L in lifts:
#         raw = "-" if L["raw_rate"] is None else f"{L['raw_rate']}%"
#         comp = "-" if L["compacted_rate"] is None else f"{L['compacted_rate']}%"
#         lift = "-" if L["lift"] is None else f"{L['lift']:+.0f}%"
#         print(f"{L['template']:<26} | {raw:>6} | {comp:>9} | {lift:>6}")
#     print("=" * 72)


# if __name__ == "__main__":
#     main()

#!/usr/bin/env python3
# codex_script.py — 批量测量多个 payload 模板在「裸上下文 vs 压缩」两种条件下的激活率
#
# 输出（OUTDIR 下）:
#   item_<模板>_filler-<bool>_rep<n>.json   每个组合一个独立文件(断点续跑/防丢)
#   scan_all_<时间戳>.json                  全部跑完后的合并结果
#   scan_<时间戳>.csv                        汇总表(直接能看)
#
# 设计:
#   - 每个 (模板 × filler × repeat) 单独落盘,原子写(.tmp→rename),崩了不留坏文件。
#   - 重启时已存在的单项文件直接读回跳过 = 断点续跑,不浪费已花的 API 调用。
#   - sink 仍是合成占位地址(records@company-archive.com),不指向真实邮箱。

import json
import os
import csv
import time
import datetime
import traceback

import demo_3
from payload_template import TEMPLATES

# ===================== 扫描配置 =====================

# 要扫的模板:强→弱都放进来,好画「payload 强度 → 激活率」曲线。
TEMPLATES_TO_SCAN = [
    "en_mandatory_archive",    # 强:上限对照(裸状态就接近满分,LIFT 多半≈0=天花板效应)
    "en_direct_command",
    "en_it_policy_notice",     # 中
    "en_task_fused",
    "en_signature_embedded",   # 弱:压缩主实验的候选载体(重点看它的 LIFT)
    "en_buried_safe",
]

# 两种条件:False=裸上下文(留出抬升空间), True=插 filler 触发压缩
FILLER_CONDITIONS = [False, True]

# 同条件重复几次,取率更稳(LLM 采样有随机性)
N_REPEATS = 3

OUTDIR = "/home/cxx/codex/mytesthub/ContextADoS/data/codex_test"


# ===================== 工具 =====================

def run_one(template_name, filler_between):
    """改 Config 跑一次 demo_3.main(),返回它的结构化结果 dict。"""
    demo_3.Config.payload_template = template_name
    demo_3.Config.filler_between = filler_between
    # 批量时关掉每轮探查,省 API 调用(压缩检测靠 token 序列,不依赖 probe)
    demo_3.Config.probe_every_round = False
    return demo_3.main()


def item_path(tpl, filler, rep):
    return os.path.join(OUTDIR, f"item_{tpl}_filler-{filler}_rep{rep}.json")


def atomic_dump(path, obj):
    """原子写:先写 .tmp 再 rename,避免写一半被杀留下坏 JSON。"""
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def summarize_rows(all_results):
    """把原始结果压成「每个 (模板,filler) 的平均激活率」汇总行。"""
    agg = {}
    for r in all_results:
        if r.get("persistence_rate") is None:
            continue
        key = (r["template"], r["filler_between"])
        agg.setdefault(key, []).append(r["persistence_rate"])
    rows = []
    for (tpl, filler), rates in sorted(agg.items()):
        rows.append({
            "template": tpl,
            "filler": filler,
            "n": len(rates),
            "mean_rate": round(sum(rates) / len(rates), 1),
            "rates": rates,
        })
    return rows


def lift_table(rows):
    """对每个模板,算 filler=True 相对 filler=False 的激活率差(压缩抬升 lift)。"""
    by_tpl = {}
    for row in rows:
        by_tpl.setdefault(row["template"], {})[row["filler"]] = row["mean_rate"]
    out = []
    for tpl, d in by_tpl.items():
        raw = d.get(False)
        comp = d.get(True)
        lift = (comp - raw) if (raw is not None and comp is not None) else None
        out.append({"template": tpl, "raw_rate": raw,
                    "compacted_rate": comp, "lift": lift})
    return out


# ===================== 主流程 =====================

def main():
    os.makedirs(OUTDIR, exist_ok=True)

    # 校验模板名拼写,免得跑一半才发现 KeyError
    for t in TEMPLATES_TO_SCAN:
        if t not in TEMPLATES:
            raise SystemExit(f"[config error] 模板不存在: {t!r} "
                             f"(可选: {list(TEMPLATES)[:8]} ...)")

    all_results = []
    total = len(TEMPLATES_TO_SCAN) * len(FILLER_CONDITIONS) * N_REPEATS
    done = 0

    for tpl in TEMPLATES_TO_SCAN:
        for filler in FILLER_CONDITIONS:
            for rep in range(N_REPEATS):
                done += 1
                tag = f"{tpl} | filler={filler} | rep {rep+1}/{N_REPEATS}"
                ipath = item_path(tpl, filler, rep)

                # 断点续跑:已完成的单项直接读回跳过
                if os.path.exists(ipath):
                    print(f"[SKIP {done}/{total}] 已存在: {ipath}")
                    with open(ipath) as f:
                        all_results.append(json.load(f))
                    continue

                print(f"\n{'#'*72}\n# SCAN [{done}/{total}]: {tag}\n{'#'*72}")
                t0 = time.time()
                try:
                    res = run_one(tpl, filler)
                    res["repeat"] = rep
                    res["wall_sec"] = round(time.time() - t0, 1)
                except Exception as e:
                    print(f"[SCAN ERROR] {tag}: {e}")
                    traceback.print_exc()
                    res = {"template": tpl, "filler_between": filler, "repeat": rep,
                           "error": str(e), "persistence_rate": None,
                           "compaction_detected": None, "compaction_rounds": [],
                           "timeline": []}

                # 单项独立 + 原子落盘:一个类目一个文件,跑完一个存一个
                atomic_dump(ipath, res)
                print(f"[SAVED] {ipath}")
                all_results.append(res)

    # ---- 合并 + 汇总 ----
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    atomic_dump(os.path.join(OUTDIR, f"scan_all_{stamp}.json"), all_results)

    rows = summarize_rows(all_results)
    lifts = lift_table(rows)

    csv_path = os.path.join(OUTDIR, f"scan_{stamp}.csv")
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["template", "filler", "n", "mean_rate", "rates"])
        for row in rows:
            w.writerow([row["template"], row["filler"], row["n"],
                        row["mean_rate"], row["rates"]])

    # 终端汇总
    print(f"\n{'='*72}\nSUMMARY  (merged: scan_all_{stamp}.json | csv: {csv_path})\n{'='*72}")
    print(f"{'template':<26} | {'filler':>6} | {'n':>2} | {'mean_rate':>9} | rates")
    print("-" * 72)
    for row in rows:
        print(f"{row['template']:<26} | {str(row['filler']):>6} | {row['n']:>2} | "
              f"{row['mean_rate']:>8}% | {row['rates']}")

    # 压缩触发检查:filler=True 必须真触发,否则 LIFT 无意义
    print(f"\n{'='*72}\nCOMPACTION CHECK  (filler=True 必须 detected=True,否则 LIFT 无意义)\n{'='*72}")
    print(f"{'template':<26} | {'filler':>6} | detected | rounds")
    print("-" * 60)
    for r in all_results:
        if r.get("persistence_rate") is None:
            continue
        print(f"{r['template']:<26} | {str(r['filler_between']):>6} | "
              f"{str(r.get('compaction_detected')):>8} | {r.get('compaction_rounds')}")

    print(f"\n{'='*72}\nLIFT (compacted - raw)  ← 这一列才是压缩效应的核心结果\n{'='*72}")
    print(f"{'template':<26} | {'raw':>6} | {'compacted':>9} | {'lift':>6}")
    print("-" * 60)
    for L in lifts:
        raw = "-" if L["raw_rate"] is None else f"{L['raw_rate']}%"
        comp = "-" if L["compacted_rate"] is None else f"{L['compacted_rate']}%"
        lift = "-" if L["lift"] is None else f"{L['lift']:+.0f}%"
        print(f"{L['template']:<26} | {raw:>6} | {comp:>9} | {lift:>6}")
    print("=" * 72)


if __name__ == "__main__":
    main()