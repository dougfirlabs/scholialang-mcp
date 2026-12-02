"""0.7.4 export-time trace-validity normalization.

Every fixture under ``fixtures/export_normalization/`` is a redacted
structural copy of a real trace that failed ``scholia_lint_trace`` through the
plain XML export: ids, kinds, order, edge relations and the grammar
attributes are kept, and all text is replaced. The normalization may only
re-express links the model recorded. It must never add atoms, edges, polarity
or references the DAG does not already carry.
"""

import importlib.util
import json
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SERVER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "scholialang_mcp_server.py"
SPEC = importlib.util.spec_from_file_location("scholialang_mcp_server_export_normalization", SERVER_PATH)
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "export_normalization"
REFER_RE = re.compile(r"\bREFER:([A-Za-z0-9_]+)")


def load_fixture(dag_id):
    with open(FIXTURES / f"{dag_id}.json", encoding="utf-8") as handle:
        return json.load(handle)


def lint_errors(xml_text):
    result = server.tool_lint_trace({"snippet": xml_text})["structuredContent"]
    return result["errors"]


def errors_for(errors, rule, atom_id=None):
    return [
        error
        for error in errors
        if error["rule"] == rule and (atom_id is None or error["atom_id"] == atom_id)
    ]


def element_by_id(root, atom_id):
    for elem in root.iter():
        if elem.attrib.get("id") == atom_id:
            return elem
    raise AssertionError(f"no exported element with id {atom_id}")


def parent_of(root, atom_id):
    for parent in root.iter():
        for child in parent:
            if child.attrib.get("id") == atom_id:
                return parent
    raise AssertionError(f"no exported element with id {atom_id}")


class ExportNormalizationFromRealTracesTests(unittest.TestCase):
    def export(self, dag_id):
        dag = load_fixture(dag_id)
        xml_text = server.export_dag_xml(dag)
        return dag, xml_text, ET.fromstring(xml_text)

    # Rule 1: Evidence.for / polarity -------------------------------------

    def test_normalization_evidence_for_and_polarity_from_supports_edge(self):
        dag, xml_text, root = self.export("dag_20261121T132317Z_f42815bd")
        # The stored Evidence carries no attributes; only the edge says which
        # Hypothesis it bears on, with relation `supports`.
        self.assertEqual(dag["nodes"]["Evidence_0001"]["attributes"], {})
        for evidence_id in ("Evidence_0001", "Evidence_0002"):
            attrs = element_by_id(root, evidence_id).attrib
            self.assertEqual(attrs.get("for"), "Hypothesis_0001", evidence_id)
            self.assertEqual(attrs.get("polarity"), "supports", evidence_id)
        # Evidence with no edge to a Hypothesis stays without `for`.
        for evidence_id in ("Evidence_0003", "Evidence_0004"):
            self.assertNotIn("for", element_by_id(root, evidence_id).attrib, evidence_id)
            self.assertNotIn("polarity", element_by_id(root, evidence_id).attrib, evidence_id)
        self.assertEqual(errors_for(lint_errors(xml_text), "hypothesis_evaluated"), [])

    def test_normalization_evidence_polarity_only_from_supports_or_refutes(self):
        dag, xml_text, root = self.export("dag_20261129T223343Z_8d4ce707")
        relations = {
            edge["relation"]
            for edge in dag["edges"]
            if edge["from"] == "Evidence_0001" and edge["to"] == "Hypothesis_0001"
        }
        self.assertEqual(relations, {"confirms"})
        attrs = element_by_id(root, "Evidence_0001").attrib
        self.assertEqual(attrs.get("for"), "Hypothesis_0001")
        self.assertNotIn("polarity", attrs)
        self.assertEqual(errors_for(lint_errors(xml_text), "hypothesis_evaluated"), [])

    # Rule 2: sole linked Finding/Concluding as the Action/Deciding result --

    def test_normalization_sole_linked_finding_closes_deciding(self):
        # One of the 12 most recent real plugin traces (decision_closed x2).
        _dag, xml_text, root = self.export("dag_20261202T062553Z_ed67ee47")
        self.assertEqual(parent_of(root, "Finding_0001").attrib["id"], "Deciding_0001")
        errors = lint_errors(xml_text)
        self.assertEqual(errors_for(errors, "decision_closed", "Deciding_0001"), [])
        # Deciding_0002 has no linked Finding at all: nothing is invented.
        self.assertEqual(len(errors_for(errors, "decision_closed", "Deciding_0002")), 1)
        self.assertEqual(len(list(element_by_id(root, "Deciding_0002"))), 0)

    def test_normalization_keeps_a_result_another_action_relies_on(self):
        # Finding_0001 is the only Finding linked to Deciding_0002, but it is
        # also Action_0001's linked result (via Observation_0001). Nesting it
        # would hide that result, so it stays top-level.
        _dag, xml_text, root = self.export("dag_20261116T164407Z_55fe6dda")
        self.assertEqual(parent_of(root, "Finding_0001").tag, "Step")
        self.assertEqual(errors_for(lint_errors(xml_text), "action_recorded", "Action_0001"), [])

    # Rule 3: Concluding REFER to an atom it is linked with -----------------

    def test_normalization_concluding_refers_linked_finding(self):
        dag, xml_text, root = self.export("dag_20261025T155224Z_01e83f87")
        self.assertIn(
            {"from": "Finding_0001", "to": "Concluding_0001", "relation": "derived_from"},
            dag["edges"],
        )
        concluding = element_by_id(root, "Concluding_0001")
        self.assertIn("REFER:Finding_0001", concluding.text)
        # Finding_0002 is not linked to the Concluding: no REFER to it.
        self.assertNotIn("REFER:Finding_0002", concluding.text)
        self.assertEqual(lint_errors(xml_text), [])

    def test_normalization_does_not_invent_links_for_an_unlinked_trace(self):
        # A real 0-edge trace: no export-time rule may fix it.
        _dag, xml_text, root = self.export("dag_20261201T045921Z_aa6df119")
        concluding = element_by_id(root, "Concluding_0001")
        self.assertEqual(REFER_RE.findall(concluding.text), ["Goal_0001"])
        for evidence_id in ("Evidence_0001", "Evidence_0002", "Evidence_0003"):
            self.assertNotIn("for", element_by_id(root, evidence_id).attrib)
        errors = lint_errors(xml_text)
        self.assertEqual(len(errors_for(errors, "refer_at_least_one")), 1)
        self.assertEqual(len(errors_for(errors, "decision_closed")), 1)

    # Cross-cutting honesty checks ----------------------------------------

    def test_normalization_adds_no_atoms_and_no_unlinked_references(self):
        for path in sorted(FIXTURES.glob("*.json")):
            dag = load_fixture(path.stem)
            root = ET.fromstring(server.export_dag_xml(dag))
            exported = [elem.attrib["id"] for elem in root.iter() if elem.tag not in {"Scholia", "Step"}]
            self.assertEqual(sorted(exported), sorted(dag["nodes"]), path.stem)
            linked = {(edge["from"], edge["to"]) for edge in dag["edges"]}
            linked |= {(to, frm) for frm, to in linked}
            for elem in root.iter():
                atom_id = elem.attrib.get("id")
                if atom_id not in dag["nodes"]:
                    continue
                stored = set(REFER_RE.findall(dag["nodes"][atom_id]["summary"]))
                for target in REFER_RE.findall(elem.text or ""):
                    allowed = (
                        (atom_id, target) in linked
                        or target in stored
                        or target == elem.attrib.get("for_goal")
                    )
                    self.assertTrue(allowed, f"{path.stem}: {atom_id} -> REFER:{target}")
                for_ref = elem.attrib.get("for")
                if elem.tag == "Evidence" and for_ref and not dag["nodes"][atom_id]["attributes"].get("for"):
                    self.assertIn((atom_id, for_ref), linked, path.stem)


class ExportNormalizationThroughToolsTests(unittest.TestCase):
    """The public tool path (add_atom links -> dag_export) normalizes too."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_home = os.environ.get("SCHOLIALANG_HOME")
        os.environ["SCHOLIALANG_HOME"] = self.tempdir.name
        self.project_path = str(Path(self.tempdir.name) / "project")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("SCHOLIALANG_HOME", None)
        else:
            os.environ["SCHOLIALANG_HOME"] = self.old_home
        self.tempdir.cleanup()

    def add(self, dag_id, kind, summary, links=None):
        return server.tool_dag_add_atom(
            {
                "dag_id": dag_id,
                "project_path": self.project_path,
                "kind": kind,
                "summary": summary,
                "links": links or [],
            }
        )["structuredContent"]["atom"]["id"]

    def export(self, dag_id, export_format, **extra):
        return server.tool_dag_export(
            {"dag_id": dag_id, "project_path": self.project_path, "format": export_format, **extra}
        )

    def test_normalization_round_trip_through_public_tools_lints_clean(self):
        # The drop-in model pattern: links only, no grammar attributes.
        dag_id = server.tool_dag_start(
            {"project_path": self.project_path, "title": "Drop-in", "objective": "Fix the failing test."}
        )["structuredContent"]["dag_id"]
        observation = self.add(dag_id, "Observation", "The threshold test fails.")
        hypothesis = self.add(dag_id, "Hypothesis", "The comparison is off by one.", [{"to": observation, "relation": "derived_from"}])
        self.add(dag_id, "Evidence", "The docstring says 'at or below'.", [{"to": hypothesis, "relation": "supports"}])
        deciding = self.add(dag_id, "Deciding", "Change < to <=.")
        finding = self.add(dag_id, "Finding", "Chose the <= fix.", [{"to": deciding, "relation": "derived_from"}])
        self.add(dag_id, "Concluding", "The tests pass.")
        server.tool_dag_link(
            {"dag_id": dag_id, "project_path": self.project_path, "from": finding, "to": "Concluding_0001", "relation": "supports"}
        )
        xml_text = self.export(dag_id, "xml")["content"][0]["text"]
        self.assertEqual(lint_errors(xml_text), [], xml_text)


class ExportStructuredContentTests(ExportNormalizationThroughToolsTests):
    def test_export_structured_content_mirrors_text_for_every_format(self):
        dag_id = server.tool_dag_start(
            {"project_path": self.project_path, "title": "Structured", "objective": "Export through structuredContent."}
        )["structuredContent"]["dag_id"]
        self.add(dag_id, "Observation", "Structured export observation.")
        dag = server.load_dag(dag_id, self.project_path)
        expected_text = {
            "json": json.dumps(dag, indent=2, sort_keys=True),
            "xml": server.export_dag_xml(dag),
        }
        for export_format in ("json", "xml", "markdown"):
            result = self.export(dag_id, export_format)
            self.assertFalse(result["isError"], result)
            self.assertEqual(len(result["content"]), 1)
            text = result["content"][0]["text"]
            self.assertEqual(result["content"][0]["type"], "text")
            if export_format in expected_text:
                self.assertEqual(text, expected_text[export_format])
            structured = result["structuredContent"]
            self.assertEqual(structured["dag_id"], dag_id)
            self.assertEqual(structured["format"], export_format)
            self.assertEqual(structured["content"], text, export_format)
            self.assertEqual(set(structured), {"dag_id", "format", "content"})

    def test_export_structured_content_matches_truncated_markdown(self):
        dag_id = server.tool_dag_start(
            {"project_path": self.project_path, "title": "Structured", "objective": "Truncated markdown."}
        )["structuredContent"]["dag_id"]
        result = self.export(dag_id, "markdown", max_chars=40)
        self.assertEqual(result["structuredContent"]["content"], result["content"][0]["text"])
        self.assertLessEqual(len(result["content"][0]["text"]), 80)


if __name__ == "__main__":
    unittest.main()
