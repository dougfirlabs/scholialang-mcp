import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "agy_transcript_sample.jsonl"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


agy = _load("agy_exhaust", SCRIPTS / "agy_exhaust.py")
server = _load("agy_scholialang_mcp_server", SCRIPTS / "scholialang_mcp_server.py")
webview = _load("agy_scholialang_webview_server", SCRIPTS / "scholialang_webview_server.py")


def _lines():
    return FIXTURE.read_text(encoding="utf-8").splitlines()


class AgyExhaustParserTests(unittest.TestCase):
    """Pure Antigravity transcript parser invariants and safety guarantees."""

    def test_maps_record_types_to_atom_kinds(self):
        result = agy.parse_transcript_lines(_lines(), source="transcript.jsonl")
        kinds = [a["kind"] for a in result.atoms]
        self.assertEqual(
            kinds,
            [
                "Question",       # USER_INPUT
                "Action",         # PLANNER_RESPONSE with tool_calls
                "Observation",    # GENERIC tool output
                "Finding",        # PLANNER_RESPONSE with content + secret
                "Finding",        # PLANNER_RESPONSE with visible content
                "Contradiction",  # ERROR step
                "Contradiction",  # malformed JSON line
            ],
        )

    def test_stable_per_line_ids_and_idempotent_reparse(self):
        first = agy.parse_transcript_lines(_lines(), source="transcript.jsonl")
        second = agy.parse_transcript_lines(_lines(), source="transcript.jsonl")
        ids = [a["atom_id"] for a in first.atoms]
        self.assertEqual(ids, [a["atom_id"] for a in second.atoms])
        self.assertEqual(ids[0], "agyline_00001")
        self.assertEqual(len(ids), len(set(ids)))

    def test_private_thinking_is_never_materialized(self):
        result = agy.parse_transcript_lines(_lines(), source="transcript.jsonl")
        joined = "\n".join(a["content"] for a in result.atoms)
        self.assertNotIn("PRIVATE_THINKING_DO_NOT_MATERIALIZE_42", joined)
        self.assertNotIn("MORE_PRIVATE_THINKING_99", joined)
        self.assertIn("private reasoning metadata only", joined)

    def test_sensitive_text_is_scrubbed(self):
        result = agy.parse_transcript_lines(_lines(), source="transcript.jsonl")
        joined = "\n".join(a["content"] for a in result.atoms)
        self.assertNotIn("sk-do-not-capture-agy-secret-0001", joined)
        self.assertIn("sensitive-looking content", joined)

    def test_max_events_cap_and_resume(self):
        capped = agy.parse_transcript_lines(_lines(), max_events=3, source="transcript.jsonl")
        self.assertEqual(len(capped.atoms), 3)
        self.assertTrue(capped.truncated)
        self.assertEqual(capped.scanned, 3)

        resumed = agy.parse_transcript_lines(_lines(), start_line=4, source="transcript.jsonl")
        self.assertEqual([a["line"] for a in resumed.atoms], [4, 5, 6, 7])


class AgyExhaustCaptureTests(unittest.TestCase):
    """End-to-end capture into SQLite paired with the Antigravity checkpoint DAG."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self._saved = {
            k: os.environ.get(k)
            for k in ("SCHOLIALANG_HOME", "SCHOLIA_AUTOEMIT", "SCHOLIA_EXHAUST")
        }
        os.environ["SCHOLIALANG_HOME"] = self.tempdir.name
        os.environ.pop("SCHOLIA_AUTOEMIT", None)
        os.environ.pop("SCHOLIA_EXHAUST", None)
        self.project = str(Path(self.tempdir.name) / "proj")
        Path(self.project).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tempdir.cleanup()

    def test_capture_pairs_with_checkpoint_in_webview(self):
        info = agy.ensure_exhaust_dag(server, project_path=self.project, session_id="conv-123")
        self.assertIsNotNone(info)
        r1 = agy.capture_once(
            server,
            transcript_path=str(FIXTURE),
            dag_id=info["dag_id"],
            project_path=self.project,
        )
        self.assertEqual(r1.appended, 7)

        # Second pass from line 1 is idempotent (no duplicates).
        r2 = agy.capture_once(
            server,
            transcript_path=str(FIXTURE),
            dag_id=info["dag_id"],
            project_path=self.project,
        )
        self.assertEqual(r2.appended, 0)

        # Scholia Live viewer pairs checkpoint and exhaust views automatically.
        dags = server.tool_dag_list({"project_path": self.project})["structuredContent"]["dags"]
        checkpoint_meta = next(d for d in dags if d["dag_id"] == info["checkpoint_dag_id"])
        views = webview.related_trace_views(checkpoint_meta, dags)
        self.assertEqual(views["checkpoint"]["dag_id"], info["checkpoint_dag_id"])
        self.assertEqual(views["exhaust"]["dag_id"], info["dag_id"])

    def test_respects_project_opt_out(self):
        (Path(self.project) / ".scholia-off").write_text("", encoding="utf-8")
        info = agy.ensure_exhaust_dag(server, project_path=self.project, session_id="conv-off")
        self.assertIsNone(info)


if __name__ == "__main__":
    unittest.main()
