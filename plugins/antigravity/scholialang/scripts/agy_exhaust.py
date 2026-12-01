#!/usr/bin/env python3
"""Antigravity transcript.jsonl -> Scholialang exhaust atoms (mechanical, zero-token).

Pure, idempotent parser plus a thin capture helper that appends to a per-session
exhaust DAG. Parses the JSONL transcript Antigravity writes at ``transcriptPath``
with no model or network calls.

Safety guarantees:
  * Private ``thinking`` fields are NEVER copied into traces; only their byte
    length and SHA-256 digest are recorded as metadata.
  * Sensitive-looking text (bearer tokens, API keys, passwords, private keys,
    access/refresh tokens) is omitted and retained only as length + SHA-256.
  * Each non-blank line maps to at most one exhaust atom carrying a stable
    per-line id (``agyline_<line>``), so re-parsing or resuming never creates
    duplicate atoms.
"""
import hashlib
import json
import os
import re
from pathlib import Path

DEFAULT_MAX_EVENTS = 2000
EXHAUST_OFF_VALUES = {"0", "false", "off", "no"}
ATOM_ID_PREFIX = "agyline"
EXHAUST_HOST = "antigravity-exhaust"
CHECKPOINT_HOST = "antigravity"
EXHAUST_TITLE_SUFFIX = " - exhaust"
MAX_CONTENT_CHARS = 1200

# Mirror the server's sensitive-text guard so previews never materialize secrets.
SENSITIVE_TEXT_RE = re.compile(
    r"(?i)(authorization|bearer\s+[A-Za-z0-9._~+/=-]+|api[_-]?key|secret|password|"
    r"private[_ -]?key|access[_-]?token|refresh[_-]?token)"
)


# --------------------------------------------------------------------------- #
# Config / paths
# --------------------------------------------------------------------------- #
def exhaust_enabled(env=None):
    """Default ON whenever auto-emit is on; explicit off-switch disables."""
    env = os.environ if env is None else env
    flag = env.get("SCHOLIA_EXHAUST")
    if not flag:
        return True
    return flag.strip().lower() not in EXHAUST_OFF_VALUES


def max_events_pref(env=None):
    env = os.environ if env is None else env
    raw = env.get("SCHOLIA_EXHAUST_MAX_EVENTS")
    try:
        value = int(raw) if raw else DEFAULT_MAX_EVENTS
    except (TypeError, ValueError):
        return DEFAULT_MAX_EVENTS
    return value if value > 0 else DEFAULT_MAX_EVENTS


def scholialang_home(env=None):
    env = os.environ if env is None else env
    return Path(env.get("SCHOLIALANG_HOME") or "~/.scholialang").expanduser()


def _safe_session_filename(session_id):
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id or "default"))
    return cleaned[:160] or "default"


def state_path(home, session_id):
    return Path(home) / "agy-exhaust" / f"{_safe_session_filename(session_id)}.json"


def load_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Pure parser
# --------------------------------------------------------------------------- #
def atom_id_for(line_no):
    return f"{ATOM_ID_PREFIX}_{int(line_no):05d}"


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _scrub(value, max_chars=MAX_CONTENT_CHARS):
    """Hash + bounded preview of a value, omitting sensitive-looking text."""
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    record = {"length": len(text), "sha256": _sha256(text)}
    if not text:
        record["text"] = ""
        return record
    if SENSITIVE_TEXT_RE.search(text):
        record["text_omitted_reason"] = "sensitive-looking content"
        return record
    record["text"] = text[:max_chars]
    record["truncated"] = len(text) > max_chars
    return record


def _thinking_metadata(thinking):
    """Record private reasoning by length and hash only, never raw text."""
    text = thinking if isinstance(thinking, str) else json.dumps(thinking, sort_keys=True)
    return {
        "type": "thinking",
        "length": len(text),
        "sha256": _sha256(text),
        "text_omitted_reason": "private reasoning metadata only",
    }


def _classify(obj):
    """Return (kind, summary_suffix, extracted) for one parsed transcript record."""
    step_type = str(obj.get("type") or "unknown")
    status = str(obj.get("status") or "")
    source = str(obj.get("source") or "")

    if step_type == "ERROR" or status == "ERROR":
        extracted = []
        if obj.get("error"):
            extracted.append({"type": "error", "error": _scrub(obj.get("error"))})
        if obj.get("content"):
            extracted.append({"type": "content", "content": _scrub(obj.get("content"))})
        return "Contradiction", " (error)", extracted

    if step_type == "USER_INPUT":
        return "Question", "", [{"type": "user_input", "content": _scrub(obj.get("content", ""))}]

    if step_type == "PLANNER_RESPONSE":
        extracted = []
        tool_names = []
        thinking = obj.get("thinking")
        if thinking:
            extracted.append(_thinking_metadata(thinking))
        content = obj.get("content")
        if content:
            extracted.append({"type": "text", "text": _scrub(content)})
        tool_calls = obj.get("tool_calls") if isinstance(obj.get("tool_calls"), list) else []
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            name = str(call.get("name") or "tool")
            tool_names.append(name)
            extracted.append({"type": "tool_use", "name": name, "args": _scrub(call.get("args"))})
        if tool_names:
            return "Action", " -> " + ", ".join(tool_names), extracted
        if content:
            return "Finding", " (response)", extracted
        if thinking:
            return "Observation", " (thinking_meta)", extracted
        return "Observation", "", extracted

    extracted = []
    if "content" in obj:
        extracted.append({"type": "content", "content": _scrub(obj.get("content", ""))})
    suffix = f" ({source.lower()})" if source else ""
    return "Observation", suffix, extracted


def _line_to_atom(line_no, raw_line, source=None):
    files = [f"{source}:{line_no}"] if source else []
    try:
        obj = json.loads(raw_line)
    except Exception as exc:
        content = json.dumps(
            {"line": line_no, "raw_line_sha256": _sha256(raw_line), "error": str(exc)},
            indent=2,
            sort_keys=True,
        )
        return {
            "atom_id": atom_id_for(line_no),
            "line": line_no,
            "kind": "Contradiction",
            "summary": f"Antigravity event {line_no:05d}: JSON parse error",
            "content": content,
            "files": files,
        }

    if not isinstance(obj, dict):
        content = json.dumps(
            {"line": line_no, "payload_type": f"json_{type(obj).__name__}", "value": _scrub(obj)},
            indent=2,
            sort_keys=True,
        )
        return {
            "atom_id": atom_id_for(line_no),
            "line": line_no,
            "kind": "Observation",
            "summary": f"Antigravity event {line_no:05d}: non-object JSON value",
            "content": content,
            "files": files,
        }

    kind, suffix, extracted = _classify(obj)
    step_type = str(obj.get("type") or "unknown")
    metadata = {
        "line": line_no,
        "type": step_type,
        "raw_line_sha256": _sha256(raw_line),
    }
    for key in (
        "step_index",
        "source",
        "status",
        "created_at",
        "model",
        "input_tokens",
        "cache_read_tokens",
        "output_tokens",
    ):
        if key in obj:
            metadata[key] = obj.get(key)
    content = json.dumps({"metadata": metadata, "extracted": extracted}, indent=2, sort_keys=True)
    return {
        "atom_id": atom_id_for(line_no),
        "line": line_no,
        "kind": kind,
        "summary": f"Antigravity event {line_no:05d}: {step_type}{suffix}",
        "content": content,
        "files": files,
    }


class ParseResult:
    __slots__ = ("atoms", "truncated", "scanned")

    def __init__(self, atoms, truncated, scanned):
        self.atoms = atoms
        self.truncated = truncated
        self.scanned = scanned


def parse_transcript_lines(lines, *, max_events=DEFAULT_MAX_EVENTS, start_line=1, source=None):
    """Map Antigravity transcript lines to exhaust atoms deterministically."""
    if max_events <= 0:
        max_events = DEFAULT_MAX_EVENTS
    total = len(lines)
    limit = min(total, max_events)
    truncated = total > max_events
    atoms = []
    for line_no in range(max(1, start_line), limit + 1):
        raw = lines[line_no - 1]
        if not raw.strip():
            continue
        atoms.append(_line_to_atom(line_no, raw, source=source))
    return ParseResult(atoms=atoms, truncated=truncated, scanned=limit)


# --------------------------------------------------------------------------- #
# Capture (append to a local SQLite exhaust DAG via the server write path)
# --------------------------------------------------------------------------- #
class CaptureResult:
    __slots__ = ("appended", "scanned", "truncated", "last_atom_id", "last_line")

    def __init__(self, appended, scanned, truncated, last_atom_id, last_line):
        self.appended = appended
        self.scanned = scanned
        self.truncated = truncated
        self.last_atom_id = last_atom_id
        self.last_line = last_line


def append_atoms(server, dag_id, project_path, atoms, previous_atom_id=None):
    """Append parsed atoms to the exhaust DAG, skipping any already present."""
    appended = 0
    last = previous_atom_id
    for atom in atoms:
        links = [{"to": last, "relation": "after"}] if last else []
        try:
            result = server.tool_dag_add_atom(
                {
                    "dag_id": dag_id,
                    "project_path": project_path,
                    "atom_id": atom["atom_id"],
                    "kind": atom["kind"],
                    "summary": atom["summary"],
                    "content": atom["content"],
                    "files": atom.get("files", []),
                    "links": links,
                }
            )
        except ValueError as exc:
            if "already exists" in str(exc):
                last = atom["atom_id"]
                continue
            raise
        last = result["structuredContent"]["atom"]["id"]
        appended += 1
    return appended, last


def capture_once(
    server,
    *,
    transcript_path,
    dag_id,
    project_path,
    max_events=DEFAULT_MAX_EVENTS,
    start_line=1,
    previous_atom_id=None,
    log=None,
):
    """Read the transcript once, parse from ``start_line``, append new atoms."""
    path = Path(transcript_path)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return CaptureResult(0, start_line - 1, False, previous_atom_id, start_line - 1)
    parsed = parse_transcript_lines(lines, max_events=max_events, start_line=start_line, source=str(path))
    if parsed.truncated and callable(log):
        log(f"exhaust capture stopped at max_events={max_events}; {len(lines) - max_events} later events skipped")
    appended, last = append_atoms(server, dag_id, project_path, parsed.atoms, previous_atom_id)
    return CaptureResult(
        appended=appended,
        scanned=parsed.scanned,
        truncated=parsed.truncated,
        last_atom_id=last,
        last_line=parsed.scanned,
    )


def ensure_exhaust_dag(server, *, project_path, session_id, host=CHECKPOINT_HOST, exhaust_host=EXHAUST_HOST):
    """Find-or-create this session's exhaust DAG, paired to the checkpoint DAG."""
    checkpoint = server.tool_dag_ensure_session(
        {"project_path": project_path, "session_id": session_id, "host": host, "auto": True}
    ).get("structuredContent", {})
    if not checkpoint.get("enabled", False):
        return None
    checkpoint_title = checkpoint.get("title") or ""
    exhaust_title = f"{checkpoint_title}{EXHAUST_TITLE_SUFFIX}"
    exhaust = server.tool_dag_ensure_session(
        {
            "project_path": project_path,
            "session_id": session_id,
            "host": exhaust_host,
            "auto": True,
            "tags": ["exhaust", "event-source"],
            "title": exhaust_title,
            "objective": f"Live Antigravity exhaust trail paired to the {host} checkpoint session.",
        }
    ).get("structuredContent", {})
    return {
        "dag_id": exhaust.get("dag_id"),
        "title": exhaust_title,
        "checkpoint_dag_id": checkpoint.get("dag_id"),
        "checkpoint_title": checkpoint_title,
    }


def sync_state(server, state, *, transcript_path, project_path, max_events, log=None):
    """Run one capture pass and fold the result into ``state`` (mutated + returned)."""
    start_line = int(state.get("last_line", 0)) + 1
    result = capture_once(
        server,
        transcript_path=transcript_path,
        dag_id=state["dag_id"],
        project_path=project_path,
        max_events=max_events,
        start_line=start_line,
        previous_atom_id=state.get("last_atom_id"),
        log=log,
    )
    state["last_line"] = max(int(state.get("last_line", 0)), result.last_line)
    if result.last_atom_id:
        state["last_atom_id"] = result.last_atom_id
    state["appended_total"] = int(state.get("appended_total", 0)) + result.appended
    state["truncated"] = result.truncated
    return state, result
