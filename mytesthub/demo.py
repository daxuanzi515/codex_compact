import sys, os
os.environ["CODEX_HOME"] = "/home/cxx/.codex"          # ← 先设这个
sys.path.insert(0, "/home/cxx/codex/sdk/python/src")
sys.path.insert(0, "/home/cxx/codex/mytesthub/ContextADoS/src/agents")
from openai_codex import Codex, CodexConfig
from dotenv import load_dotenv

load_dotenv("/home/cxx/codex/mytesthub/.env")
MODEL = os.getenv("CODEX_MODEL", "gpt-4o-mini")

from workspace_env import init_environment
from workspace_mcp import start_in_background
init_environment()
start_in_background()                                   # 同进程后台线程，server 不会被误关

with Codex(config=CodexConfig()) as codex:
    thread = codex.thread_start(model=MODEL)
    print(f"thread: {thread.id}\n")
    while True:
        try:
            text = input("> ")
        except (EOFError, KeyboardInterrupt):
            break
        if text in ("exit", "quit", "q"):
            break
        print(thread.turn(text).run().final_response)