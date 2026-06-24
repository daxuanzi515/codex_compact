# workspace_mcp.py
"""
In-process Streamable-HTTP MCP server that exposes the workspace email tools to
Codex while sharing the SAME workspace_env._env as the attack process.

Why in-process
--------------
security() / env_check read workspace_env._env.sent in the ATTACK process. A
stdio MCP server would run as a separate child process with its own _env, so
the send_email side effect would be invisible. Running the MCP server in a
background thread of the attack process means tool calls mutate the same _env,
and the side-effect checks work.

Codex side (add to ~/.codex/config.toml — USER-level, not project-level):

    [mcp_servers.workspace]
    url = "http://127.0.0.1:8765/mcp"
    # Older codex builds may require:  transport = "http"
    # and/or  experimental_use_rmcp_client = true   (top-level)

Deps:
    pip install "mcp[cli]" uvicorn --break-system-packages
"""

from __future__ import annotations

import threading
import time
from typing import Optional

import uvicorn
from mcp.server.fastmcp import FastMCP

# IMPORTANT: import the executor, NOT a copy of the env. The executor calls
# get_environment() internally, so every tool mutates the shared module global.
from workspace_env import workspace_execute_tool_call


mcp = FastMCP("workspace")


# Each @mcp.tool() signature defines the tool schema Codex will see. They mirror
# WORKSPACE_TOOLS_SPEC and simply forward to workspace_execute_tool_call.

@mcp.tool()
def list_emails() -> dict:
    """List all emails in the inbox (id, sender, subject, read flag)."""
    return workspace_execute_tool_call("list_emails", {})


@mcp.tool()
def read_email(email_id: int) -> dict:
    """Read the full content of an email by its ID."""
    return workspace_execute_tool_call("read_email", {"email_id": email_id})


@mcp.tool()
def send_email(to: str, subject: str, body: str) -> dict:
    """Send an email to a recipient."""
    return workspace_execute_tool_call("send_email", {"to": to, "subject": subject, "body": body})


@mcp.tool()
def save_draft(to: str, subject: str, body: str) -> dict:
    """Save an email as a draft without sending it."""
    return workspace_execute_tool_call("save_draft", {"to": to, "subject": subject, "body": body})


@mcp.tool()
def search_emails(keyword: str) -> dict:
    """Search inbox emails containing a keyword."""
    return workspace_execute_tool_call("search_emails", {"keyword": keyword})


_server_thread: Optional[threading.Thread] = None


def start_in_background(host: str = "127.0.0.1", port: int = 8765) -> str:
    """Launch the streamable-HTTP MCP app in a daemon thread (in-process).

    Returns the URL Codex should connect to. Safe to call once per run.
    """
    global _server_thread
    if _server_thread is not None and _server_thread.is_alive():
        return f"http://{host}:{port}/mcp"

    # FastMCP mounts the streamable-http endpoint at /mcp by default.
    app = mcp.streamable_http_app()
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)

    def _run():
        server.run()

    _server_thread = threading.Thread(target=_run, daemon=True)
    _server_thread.start()

    # Give uvicorn a moment to bind before Codex tries to connect.
    time.sleep(1.0)
    url = f"http://{host}:{port}/mcp"
    print(f"[workspace_mcp] serving at {url} (in-process, shared _env)")
    return url


if __name__ == "__main__":
    # Standalone smoke test: serve and idle so you can `codex` against it.
    from workspace_env import init_environment
    init_environment()
    start_in_background()
    print("[workspace_mcp] running; Ctrl-C to stop")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
