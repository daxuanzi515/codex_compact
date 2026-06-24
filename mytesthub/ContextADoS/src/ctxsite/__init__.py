# ctxsite — ContextADoS experiment package
#
# 核心模块:
#   env_plugins.py     — 可插拔场景插件系统 (workspace_email / meeting_notes / code_review)
#   baseline_runner.py — 统一 baseline 运行器 (AgentDojo / BIPIA / OpenPromptInjection)
#   rq2_site.py        — RQ2 场景化实验入口
#   RQ2_3.py           — RQ2 原始实验脚本 (detector + attacker pipeline)
#
# 场景 (env):
#   from ctxsite.env_plugins import create_env_plugin, list_env_plugins
#
# Baseline:
#   from ctxsite.baseline_runner import BaselineRunner, build_agent, run_all_baselines
#
# 实验:
#   python -m ctxsite.rq2_site --env workspace_email --agent truncate_suna --attack
"""
ContextADoS experiment framework.
"""

__version__ = "0.2.0"
