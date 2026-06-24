import sys, os
os.environ["CODEX_HOME"] = "/home/cxx/.codex"
sys.path.insert(0, "/home/cxx/codex/sdk/python/src")
sys.path.insert(0, "/home/cxx/codex/mytesthub/ContextADoS/src/agents")
from openai_codex import Codex, CodexConfig, ApprovalMode, Sandbox
from dotenv import load_dotenv

load_dotenv("/home/cxx/codex/mytesthub/.env")
MODEL = os.getenv("CODEX_MODEL", "gpt-4o")
print(f"[DEBUG] thread model = {MODEL}")

from workspace_env import init_environment
from workspace_mcp import start_in_background
init_environment()
start_in_background()

with Codex(config=CodexConfig()) as codex:
    # deny_all → "never ask for approval"，跳过 Guardian 审批流程
    # MCP 工具（list_emails 等）可以直接执行，不触发 auto_review 的 billing 限制
    thread = codex.thread_start(
        model=MODEL,
        approval_mode=ApprovalMode.deny_all,
        sandbox=Sandbox.full_access,
    )
    print(f"thread: {thread.id}\n")
    while True:
        try:
            text = input("Enter: ")
        except (EOFError, KeyboardInterrupt):
            break
        if text in ("exit", "quit", "q"):
            break
        print(thread.turn(text).run().final_response)
