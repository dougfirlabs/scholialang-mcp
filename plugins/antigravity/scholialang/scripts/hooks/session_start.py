#!/usr/bin/env python3
"""Antigravity SessionStart hook: ensure this project's session trace exists.

Opens (or resumes) the per-project Scholialang session DAG for this Antigravity
conversation and injects its dag_id into session context via Antigravity's
``injectSteps`` response contract. Honors the shared opt-out
(SCHOLIA_AUTOEMIT / .scholia-off). Never fails the session: any error prints
``{}`` and exits 0.
"""
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

HOST = "antigravity"
LIVE_ON_VALUES = {"1", "true", "on", "yes"}
EXHAUST_OFF_VALUES = {"0", "false", "off", "no"}
DEFAULT_LIVE_PORT = 8765


def _emit_response(text=None):
    if text:
        print(
            json.dumps(
                {
                    "injectSteps": [
                        {
                            "systemMessage": {
                                "systemMessage": text,
                            }
                        }
                    ]
                }
            )
        )
    else:
        print("{}")


def _live_enabled():
    flag = os.environ.get("SCHOLIA_LIVE")
    return flag is not None and flag.strip().lower() in LIVE_ON_VALUES


def _exhaust_enabled():
    flag = os.environ.get("SCHOLIA_EXHAUST")
    if not flag:
        return True
    return flag.strip().lower() not in EXHAUST_OFF_VALUES


def _scholialang_home():
    return Path(os.environ.get("SCHOLIALANG_HOME") or "~/.scholialang").expanduser()


def _live_port_pref():
    raw = os.environ.get("SCHOLIA_LIVE_PORT")
    try:
        return int(raw) if raw else DEFAULT_LIVE_PORT
    except (TypeError, ValueError):
        return DEFAULT_LIVE_PORT


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def _free_port(preferred):
    for port in range(preferred, preferred + 11):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            sock.close()
    return preferred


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


def _maybe_launch_live(cwd):
    """Start the Scholia Live dashboard as a singleton when SCHOLIA_LIVE is on."""
    if not _live_enabled():
        return None
    home = _scholialang_home()
    state_path = home / "live-server.json"
    try:
        existing = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = {}

    if _pid_alive(existing.get("pid")):
        port = int(existing.get("port", _live_port_pref()))
    else:
        script = Path(__file__).resolve().parent.parent / "scholialang_webview_server.py"
        if not script.exists():
            return None
        port = _free_port(_live_port_pref())
        home.mkdir(parents=True, exist_ok=True)
        log = open(home / "live-server.log", "ab")  # noqa: SIM115
        proc = subprocess.Popen(
            [
                sys.executable,
                str(script),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--project-path",
                cwd,
                "--quiet",
            ],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            state_path.write_text(json.dumps({"pid": proc.pid, "port": port}), encoding="utf-8")
        except OSError:
            pass

    return "http://127.0.0.1:{}/?project_path={}".format(port, quote(cwd))


def _maybe_launch_exhaust(cwd, session_id, transcript_path):
    """Start the per-session exhaust tailer when transcriptPath is available."""
    if not _exhaust_enabled() or not transcript_path:
        return None
    scripts_dir = Path(__file__).resolve().parent.parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import agy_exhaust as agy  # noqa: E402

    home = _scholialang_home()
    path = agy.state_path(home, session_id)
    existing = agy.load_state(path)
    if _pid_alive(existing.get("pid")):
        return existing.get("transcript")

    script = Path(__file__).resolve().parent / "exhaust_tailer.py"
    if not script.exists():
        return None

    home.mkdir(parents=True, exist_ok=True)
    log = open(home / "agy-exhaust.log", "ab")  # noqa: SIM115
    subprocess.Popen(
        [
            sys.executable,
            str(script),
            "--transcript",
            str(transcript_path),
            "--project-path",
            cwd,
            "--session-id",
            session_id,
        ],
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    return str(transcript_path)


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
    import scholialang_mcp_server as server  # noqa: E402

    result = server.tool_dag_ensure_session(
        {"project_path": cwd, "session_id": session_id, "host": HOST, "auto": True}
    )
    structured = result.get("structuredContent", {})

    live_url = None
    try:
        live_url = _maybe_launch_live(cwd)
    except Exception:
        live_url = None

    if structured.get("enabled", False):
        try:
            _maybe_launch_exhaust(cwd, session_id, transcript_path)
        except Exception:
            pass

    if not structured.get("enabled", False):
        if live_url:
            _emit_response(f"Scholia Live viewer is running: {live_url}")
        else:
            _emit_response()
        return

    dag_id = structured.get("dag_id", "unknown")
    context = (
        f"Scholialang auto-emit is ON for this project. A session trace DAG is active: {dag_id} "
        f"(host=antigravity, session={session_id}).\n"
        "As you work, append concise Scholialang atoms at meaningful boundaries with "
        "scholia_dag_add_atom (use the dag_id above): Observation for notable command/file/query "
        "results, Deciding at branch points (name the chosen path), Finding for conclusions, Action "
        "for durable external changes, and Contradiction/Retract when something invalidates a prior "
        "atom. Link new atoms to prior ones via `links` (derived_from / supports / refutes / "
        "depends_on). When closing a goal or milestone, append a Concluding atom referencing the Goal. "
        "Keep summaries short, reference files by path instead of pasting contents, and never record "
        "secrets. To disable: `export SCHOLIA_AUTOEMIT=0` or add a `.scholia-off` file in the "
        "project root."
    )
    if live_url:
        context = f"{context}\nScholia Live viewer: {live_url}"
    _emit_response(context)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("{}")
    sys.exit(0)
