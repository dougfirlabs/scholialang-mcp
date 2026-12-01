#!/usr/bin/env python3
"""Background exhaust tailer for Antigravity.

Follows the active session's transcript JSONL and appends new exhaust atoms to
the paired exhaust DAG as lines arrive. Launched detached by SessionStart when
SCHOLIA_EXHAUST is enabled.

Design constraints:
  * Mechanical only: no model or network calls.
  * Never breaks the session: errors are swallowed and the process exits 0.
  * Idempotent: resumes from the last imported line recorded in a per-session
    state file, and stable per-line atom ids prevent duplicates.
"""
import argparse
import os
import signal
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agy_exhaust as agy  # noqa: E402
import scholialang_mcp_server as server  # noqa: E402

POLL_SECONDS = 1.0
IDLE_EXIT_SECONDS = 6 * 60 * 60


def state_path(home, session_id):
    return agy.state_path(home, session_id)


def load_state(path):
    return agy.load_state(path)


def save_state(path, state):
    agy.save_state(path, state)


def sync_state(state, *, transcript_path, project_path, max_events, log=None):
    return agy.sync_state(
        server,
        state,
        transcript_path=transcript_path,
        project_path=project_path,
        max_events=max_events,
        log=log,
    )


def run(*, transcript_path, project_path, session_id, max_events, poll=POLL_SECONDS, log=None):
    """Resolve the exhaust DAG, then tail the transcript until killed, idle, or capped."""
    log = log or (lambda _msg: None)
    home = agy.scholialang_home()
    path = state_path(home, session_id)
    state = load_state(path)

    info = agy.ensure_exhaust_dag(server, project_path=project_path, session_id=session_id)
    if not info or not info.get("dag_id"):
        log("exhaust capture opted out; nothing to tail")
        return 0
    state["dag_id"] = info["dag_id"]
    state["pid"] = os.getpid()
    state["transcript"] = str(transcript_path)
    save_state(path, state)
    log(f"tailing {transcript_path} -> exhaust DAG {info['dag_id']}")

    last_progress = time.monotonic()
    while True:
        try:
            state, result = sync_state(
                state,
                transcript_path=transcript_path,
                project_path=project_path,
                max_events=max_events,
                log=log,
            )
            save_state(path, state)
            if result.appended:
                last_progress = time.monotonic()
            if result.truncated:
                log("max_events cap reached; exhaust tailer stopping")
                break
        except Exception as exc:
            log(f"exhaust sync error (continuing): {exc}")
        if time.monotonic() - last_progress > IDLE_EXIT_SECONDS:
            log("exhaust tailer idle timeout; stopping")
            break
        time.sleep(poll)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scholialang Antigravity exhaust tailer")
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--project-path", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--max-events", type=int, default=None)
    parser.add_argument("--poll", type=float, default=POLL_SECONDS)
    args = parser.parse_args(argv)

    max_events = args.max_events if args.max_events else agy.max_events_pref()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    run(
        transcript_path=args.transcript,
        project_path=args.project_path,
        session_id=args.session_id,
        max_events=max_events,
        poll=args.poll,
        log=lambda msg: print(msg, file=sys.stderr, flush=True),
    )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        pass
    sys.exit(0)
