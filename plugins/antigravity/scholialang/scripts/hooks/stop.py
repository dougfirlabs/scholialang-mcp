#!/usr/bin/env python3
"""Antigravity Stop hook: flush pending exhaust capture after each turn.

Antigravity fires ``Stop`` whenever the agent finishes a turn (including
multi-turn conversations), so this hook deliberately does NOT close the
session DAG or clear the runtime session binding. Instead, when auto-emit and
live exhaust capture are active, it performs one fast, idempotent flush of
``transcriptPath`` so both single-turn (`agy -p`) and multi-turn runs persist
all observed events immediately.

Always writes ``{}`` to stdout and exits 0 so it never blocks completion.
"""
import json
import os
import sys
from pathlib import Path

HOST = "antigravity"


def _resolve_project_path(payload):
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list):
        for path in workspaces:
            if isinstance(path, str) and path.strip():
                return path.strip()
    return os.getcwd()


def _resolve_session_id(payload):
    for candidate in (
        payload.get("conversationId"),
        payload.get("session_id"),
        os.environ.get("SCHOLIA_SESSION_ID"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return "default"


def main():
    try:
        raw = sys.stdin.read()
    except Exception:
        raw = ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    cwd = _resolve_project_path(payload)
    session_id = _resolve_session_id(payload)
    transcript_path = payload.get("transcriptPath") or payload.get("transcript_path")

    scripts_dir = Path(__file__).resolve().parent.parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import agy_exhaust as agy  # noqa: E402
    import scholialang_mcp_server as server  # noqa: E402

    if transcript_path and agy.exhaust_enabled():
        try:
            info = agy.ensure_exhaust_dag(
                server,
                project_path=cwd,
                session_id=session_id,
                host=HOST,
            )
            if info and info.get("dag_id"):
                home = agy.scholialang_home()
                path = agy.state_path(home, session_id)
                state = agy.load_state(path)
                state["dag_id"] = info["dag_id"]
                state["transcript"] = str(transcript_path)
                state, _ = agy.sync_state(
                    server,
                    state,
                    transcript_path=transcript_path,
                    project_path=cwd,
                    max_events=agy.max_events_pref(),
                )
                agy.save_state(path, state)
        except Exception:
            pass

    print("{}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("{}")
    sys.exit(0)
