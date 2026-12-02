"""0.7.5: scholia_dag_search / scholia_trace_search are scoped.

dag_id -> that DAG only; no dag_id -> the current (default-resolved) project
only; every project only with an explicit all_projects=true opt-in.
"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path


SERVER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "scholialang_mcp_server.py"
SPEC = importlib.util.spec_from_file_location("scholialang_mcp_server_search_scope", SERVER_PATH)
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)

QUERY = "needle"


class SearchScopeTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("SCHOLIALANG_HOME")
        os.environ["SCHOLIALANG_HOME"] = self.tempdir.name
        self.project_a = str(Path(self.tempdir.name) / "project-a")
        self.project_b = str(Path(self.tempdir.name) / "project-b")
        # Two DAGs in project A, one in project B, one in the default project.
        self.a1 = self.dag(self.project_a, "A1")
        self.a2 = self.dag(self.project_a, "A2")
        self.b1 = self.dag(self.project_b, "B1")
        self.g1 = self.dag(None, "G1")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("SCHOLIALANG_HOME", None)
        else:
            os.environ["SCHOLIALANG_HOME"] = self.old_home
        self.tempdir.cleanup()

    def dag(self, project_path, label):
        args = {"title": f"{label} trace", "objective": f"Scope test {label}."}
        if project_path is not None:
            args["project_path"] = project_path
        dag_id = server.tool_dag_start(args)["structuredContent"]["dag_id"]
        add = {"dag_id": dag_id, "kind": "Observation", "summary": f"{QUERY} seen in {label}."}
        if project_path is not None:
            add["project_path"] = project_path
        server.tool_dag_add_atom(add)
        return dag_id

    def search(self, **args):
        return server.tool_dag_search({"query": QUERY, **args})["structuredContent"]

    def dag_ids(self, result):
        return {match["dag_id"] for match in result["matches"]}

    def test_dag_id_scopes_to_that_dag_only(self):
        result = self.search(dag_id=self.a1, project_path=self.project_a)
        self.assertEqual(self.dag_ids(result), {self.a1})
        self.assertEqual(result["scope"], "dag")

    def test_dag_id_without_project_path_still_scopes_to_that_dag(self):
        self.assertEqual(self.dag_ids(self.search(dag_id=self.b1)), {self.b1})

    def test_unknown_dag_id_is_a_clear_error(self):
        with self.assertRaisesRegex(ValueError, "dag not found"):
            self.search(dag_id="dag_does_not_exist")

    def test_dag_id_from_another_project_is_refused(self):
        with self.assertRaisesRegex(ValueError, "dag not found"):
            self.search(dag_id=self.b1, project_path=self.project_a)

    def test_project_path_scopes_to_that_project(self):
        result = self.search(project_path=self.project_a)
        self.assertEqual(self.dag_ids(result), {self.a1, self.a2})
        self.assertEqual(result["scope"], "project")

    def test_no_project_path_searches_only_the_default_project(self):
        self.assertEqual(self.dag_ids(self.search()), {self.g1})

    def test_empty_project_path_is_the_default_project_not_the_whole_store(self):
        self.assertEqual(self.dag_ids(self.search(project_path="")), {self.g1})

    def test_demo_regression_dag_id_with_empty_project_path(self):
        # The live bug: dag_id=X, project_path="" returned atoms from every DAG.
        result = self.search(dag_id=self.a2, project_path="")
        self.assertEqual(self.dag_ids(result), {self.a2})

    def test_all_projects_is_an_explicit_opt_in(self):
        result = self.search(all_projects=True)
        self.assertEqual(self.dag_ids(result), {self.a1, self.a2, self.b1, self.g1})
        self.assertEqual(result["scope"], "all_projects")
        self.assertEqual(self.dag_ids(self.search(all_projects=False)), {self.g1})

    def test_all_projects_must_be_boolean(self):
        with self.assertRaisesRegex(ValueError, "all_projects must be a boolean"):
            self.search(all_projects="true")

    def test_dag_id_wins_over_all_projects(self):
        self.assertEqual(self.dag_ids(self.search(dag_id=self.a1, all_projects=True)), {self.a1})

    def test_trace_search_alias_and_legacy_name_are_scoped(self):
        for name, key in (
            ("scholia_trace_search", "trace_id"),
            ("scholia.trace_search", "trace_id"),
            ("scholia.dag_search", "dag_id"),
        ):
            with self.subTest(name=name):
                result = server.dispatch(
                    "tools/call",
                    {"name": name, "arguments": {"query": QUERY, key: self.b1, "project_path": ""}},
                )["structuredContent"]
                self.assertEqual(self.dag_ids(result), {self.b1})
        unscoped = server.dispatch(
            "tools/call", {"name": "scholia_trace_search", "arguments": {"query": QUERY}}
        )["structuredContent"]
        self.assertEqual(self.dag_ids(unscoped), {self.g1})

    def test_schema_documents_scope_arguments(self):
        for name in ("scholia_dag_search", "scholia_trace_search"):
            with self.subTest(name=name):
                props = server.tool_schema(name)["properties"]
                self.assertEqual(props["all_projects"]["type"], "boolean")
                self.assertIn("dag_id", props)
                self.assertIn("trace_id", props)
                self.assertIn("default project", props["project_path"]["description"])
        description = {t["name"]: t["description"] for t in server.list_tools()}["scholia_dag_search"]
        self.assertIn("all_projects", description)


if __name__ == "__main__":
    unittest.main()
