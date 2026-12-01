import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN_ROOT / "scripts"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "agy_transcript_sample.jsonl"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


agy = _load("agy_exhaust_hooks", SCRIPTS / "agy_exhaust.py")
server = _load("agy_server_hooks", SCRIPTS / "scholialang_mcp_server.py")
tailer = _load("agy_exhaust_tailer", SCRIPTS / "hooks" / "exhaust_tailer.py")
start_hook = _load("agy_session_start_hook", SCRIPTS / "hooks" / "session_start.py")
stop_hook = _load("agy_stop_hook", SCRIPTS / "hooks" / "stop.py")


class AgyManifestTests(unittest.TestCase):
    """Verify Antigravity native manifest, MCP config, hooks.json, rule, and skill."""

    def test_manifest_and_configs(self):
        manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "scholialang")
        self.assertEqual(manifest["displayName"], "Scholialang")
        self.assertTrue((PLUGIN_ROOT / manifest["logo"]).is_file())
        self.assertLessEqual(len(manifest["suggestedPrompts"]), 3)

        mcp_cfg = json.loads((PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
        srv = mcp_cfg["mcpServers"]["scholialang"]
        self.assertEqual(srv["command"], "python3")
        self.assertEqual(srv["args"], ["${PLUGIN_ROOT}/scripts/scholialang_mcp_server.py"])
        self.assertEqual(srv["env"]["SCHOLIA_HOST"], "antigravity")

        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        group = hooks["scholialang"]
        self.assertTrue(group["enabled"])
        self.assertIsInstance(group["SessionStart"], list)
        self.assertIsInstance(group["Stop"], list)
        self.assertEqual(group["SessionStart"][0]["command"], "python3 ./scripts/hooks/session_start.py")
        self.assertEqual(group["Stop"][0]["command"], "python3 ./scripts/hooks/stop.py")

        self.assertTrue((PLUGIN_ROOT / "rules" / "AGENTS.md").is_file())
        skill = (PLUGIN_ROOT / "skills" / "scholialang" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: scholialang", skill)


class AgyHookLifecycleTests(unittest.TestCase):
    """Verify SessionStart injectSteps output, Stop flush, and cross-process binding."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self._saved = {
            key: os.environ.get(key)
            for key in (
                "SCHOLIALANG_HOME",
                "SCHOLIA_AUTOEMIT",
                "SCHOLIA_EXHAUST",
                "SCHOLIA_LIVE",
                "SCHOLIA_HOST",
                "SCHOLIA_RUNTIME_ID",
            )
        }
        os.environ["SCHOLIALANG_HOME"] = self.tempdir.name
        os.environ["SCHOLIA_HOST"] = "antigravity"
        os.environ["SCHOLIA_RUNTIME_ID"] = "agy-hook-runtime"
        os.environ.pop("SCHOLIA_AUTOEMIT", None)
        os.environ.pop("SCHOLIA_EXHAUST", None)
        os.environ.pop("SCHOLIA_LIVE", None)
        self.project = str(Path(self.tempdir.name) / "project")
        Path(self.project).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tempdir.cleanup()

    def _run_hook(self, hook, payload):
        old_stdin = hook.sys.stdin
        output = io.StringIO()
        try:
            hook.sys.stdin = io.StringIO(json.dumps(payload))
            with redirect_stdout(output):
                hook.main()
        finally:
            hook.sys.stdin = old_stdin
        return json.loads(output.getvalue())

    def test_session_start_injects_system_message_and_stop_flushes_exhaust(self):
        os.environ["SCHOLIA_EXHAUST"] = "0"
        conv_id = "agy-conv-001"
        payload = {
            "conversationId": conv_id,
            "cwd": self.project,
            "workspacePaths": [self.project],
            "transcriptPath": str(FIXTURE),
            "hookEventName": "SessionStart",
        }
        start_resp = self._run_hook(start_hook, payload)
        steps = start_resp.get("injectSteps", [])
        self.assertEqual(len(steps), 1)
        msg = steps[0]["systemMessage"]["systemMessage"]
        match = re.search(r"(dag_[0-9TZ]+_[0-9a-f]+)", msg)
        self.assertIsNotNone(match, msg)
        dag_id = match.group(1)
        self.assertIn("host=antigravity", msg)
        self.assertIn(f"session={conv_id}", msg)

        # Verify persisted DAG and implicit MCP binding.
        persisted = server.load_dag(dag_id, self.project)
        self.assertEqual(persisted["dag_id"], dag_id)
        implicit = server.tool_dag_ensure_session({"project_path": self.project})["structuredContent"]
        self.assertEqual(implicit["dag_id"], dag_id)
        self.assertEqual(implicit["session_id"], conv_id)

        # Enable exhaust and fire Stop: flushes transcript and returns {}, keeping binding intact.
        os.environ.pop("SCHOLIA_EXHAUST", None)
        stop_resp = self._run_hook(
            stop_hook,
            {
                "conversationId": conv_id,
                "cwd": self.project,
                "transcriptPath": str(FIXTURE),
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
                "hookEventName": "Stop",
            },
        )
        self.assertEqual(stop_resp, {})

        # Multi-turn binding remains intact after Stop.
        still_bound = server.tool_dag_ensure_session({"project_path": self.project})["structuredContent"]
        self.assertEqual(still_bound["dag_id"], dag_id)

        # Exhaust DAG was created and populated by Stop flush.
        info = agy.ensure_exhaust_dag(server, project_path=self.project, session_id=conv_id)
        exhaust_dag = server.load_dag(info["dag_id"], self.project)
        agy_ids = [nid for nid in exhaust_dag["nodes"] if nid.startswith("agyline_")]
        self.assertEqual(len(agy_ids), 7)

    def test_session_start_opt_out_returns_empty_json(self):
        os.environ["SCHOLIA_AUTOEMIT"] = "0"
        resp = self._run_hook(
            start_hook,
            {"conversationId": "agy-conv-off", "cwd": self.project},
        )
        self.assertEqual(resp, {})

    def test_tailer_run_exits_on_max_events_cap(self):
        rc = tailer.run(
            transcript_path=str(FIXTURE),
            project_path=self.project,
            session_id="agy-tail-1",
            max_events=4,
            poll=0.0,
        )
        self.assertEqual(rc, 0)
        info = agy.ensure_exhaust_dag(server, project_path=self.project, session_id="agy-tail-1")
        nodes = server.load_dag(info["dag_id"], self.project)["nodes"]
        agy_ids = [nid for nid in nodes if nid.startswith("agyline_")]
        self.assertEqual(len(agy_ids), 4)
        state = tailer.load_state(tailer.state_path(self.tempdir.name, "agy-tail-1"))
        self.assertEqual(state["last_line"], 4)

    def test_hook_and_mcp_child_processes_share_session_binding(self):
        os.environ["SCHOLIA_EXHAUST"] = "0"
        conv_id = "agy-cross-proc-session"
        payload = json.dumps({"cwd": self.project, "conversationId": conv_id})
        env = os.environ.copy()
        env.pop("SCHOLIA_RUNTIME_ID", None)
        started = subprocess.run(
            [sys.executable, str(SCRIPTS / "hooks" / "session_start.py")],
            input=payload,
            text=True,
            capture_output=True,
            check=True,
            env=env,
        )
        resp = json.loads(started.stdout)
        msg = resp["injectSteps"][0]["systemMessage"]["systemMessage"]
        match = re.search(r"(dag_[0-9TZ]+_[0-9a-f]+)", msg)
        self.assertIsNotNone(match, msg)
        announced_dag_id = match.group(1)

        probe = (
            "import json, scholialang_mcp_server as s; "
            f"r=s.tool_dag_ensure_session({{'project_path': {self.project!r}}})"
            "['structuredContent']; "
            "print(json.dumps({'dag_id': r['dag_id'], 'session_id': r['session_id']}))"
        )
        implicit = subprocess.run(
            [sys.executable, "-c", probe],
            text=True,
            capture_output=True,
            check=True,
            cwd=SCRIPTS,
            env=env,
        )
        resolved = json.loads(implicit.stdout)
        self.assertEqual(resolved["dag_id"], announced_dag_id)
        self.assertEqual(resolved["session_id"], conv_id)


if __name__ == "__main__":
    unittest.main()
