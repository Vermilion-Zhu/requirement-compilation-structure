"""Offline contracts for the lightweight conversation and its real file/process tools."""

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from uuid import uuid4
from unittest.mock import Mock, patch

from infrastructure.react_agent.runner import run, request_with_retries, startup_check
from infrastructure.react_agent.spec_oracle import write_oracle_harness
from openai import APITimeoutError, BadRequestError
import httpx
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.acceptance import generate_tests
from infrastructure.react_agent.test_plan import compile_plan
from infrastructure.react_agent.verification import BrowserSuite, summarize, verification_feedback
from infrastructure.react_agent.tools import Workspace
from infrastructure.react_agent.provenance import fingerprint


class ScriptedModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def generate(self, messages, timeout):
        self.requests.append(copy.deepcopy(messages))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply, {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


class ReactAgentTests(unittest.TestCase):
    def test_repair_context_preserves_effective_alternatives(self):
        from infrastructure.react_agent.requirements import repair_context
        source = "requirements.yaml#/scenarios/0"
        raw = {"scenarios": [{"steps": [{"Then": "Restore resets Threshold to empty or 12."}]}]}
        case = {"source": source, "scenario_id": source, "source_bound_checks": [5]}
        step = {"number": 5, "op": "expect", "check": "value", "allowed_values": ["", "12"]}
        failure = {"source": source, "step": step}
        context = repair_context(raw, case, failure, {})
        self.assertNotIn("identity_from_source", context)
        self.assertEqual(context["generated_step"]["allowed_values"], ["", "12"])
        failure["step"] = {"number": 4, "op": "click", "target": {"name": "History",
                           "one_of_roles": ["button", "link", "menuitem"]}}
        action = repair_context(raw, case, failure, {})["generated_step"]
        self.assertEqual(action["one_of_roles"], ["button", "link", "menuitem"])
        self.assertEqual(action["match_count"], 1)

    def test_repair_context_separates_source_from_generated_expectations(self):
        from infrastructure.react_agent.requirements import repair_context
        source = "requirements.yaml#/scenarios/0"
        case = {"scenario_id": source, "source": source, "requirement_id": "R", "source_bound_checks": [9]}
        raw = {"scenarios": [{"steps": [{"Given": 'Signed in.\n- users: {"reader":{"name":"Rae","password":"secret"}}',
                                        "When": "Open the file", "Then": "Edits stay disabled"}]}]}
        failure = {"source": source, "actor": "reader", "step": {"number": 9, "op": "expect",
                   "target": {"declaration": "UI-1"}, "check": "visible"}}
        declarations = {"UI-1": {"requirement_id": "Login", "evidence": "Example account"}}
        evidence = repair_context(raw, case, failure, declarations)
        self.assertEqual(evidence["source"], source)
        self.assertEqual(evidence["original"][0]["Then"], "Edits stay disabled")
        self.assertTrue(evidence["identity_from_source"])
        self.assertEqual(evidence["generated_step"]["number"], 9)
        self.assertEqual(evidence["selector_owner"], "Login")
        self.assertNotIn("secret", str(evidence))
        self.assertNotIn("identity_from_source", repair_context(raw, case, {**failure, "step": {"number": 8}}, declarations))
        self.assertNotIn("generated_step", repair_context(raw, case, {**failure, "source": "wrong"}, declarations))
        raw["scenarios"][0]["steps"].append({"When": "Reload", "Then": "Access is unchanged"})
        self.assertEqual(repair_context(raw, case, failure, declarations)["original"][1]["When"], "Reload")
        raw["scenarios"][0]["steps"][1]["Then"] = "x" * 1300
        self.assertNotIn("original", repair_context(raw, case, failure, declarations))

    def test_repair_context_handles_prose_and_ambiguous_data(self):
        from infrastructure.react_agent.requirements import repair_context
        source = "requirements.yaml#"
        case = {"source": source, "scenario_id": source, "requirement_id": "R"}
        raw = {"description": {"text": "Open a shared file.\nChanging a cell recalculates the sum."}}
        failure = {"source": source, "actor": "a", "step": {"number": 4, "target": {"name": "sum"}}}
        self.assertIn("recalculates", str(repair_context(raw, case, failure, {})))
        raw = {"steps": [{"Given": '- users: {"a":{"name":"First"}}\n- users: {"a":{"name":"Second"}}'}]}
        self.assertNotIn("identity_from_source", repair_context(raw, case, failure, {}))
        self.assertEqual(repair_context({}, {**case, "scenario_id": "invalid"}, {}, {}), {})

    def test_transient_timeout_retries_the_same_request(self):
        error = APITimeoutError(request=httpx.Request("POST", "https://example.com"))
        error.__cause__ = httpx.ReadTimeout("transport timed out")
        request = Mock(side_effect=[error, "ok"])
        events = []
        with patch("infrastructure.react_agent.runner.sleep"):
            self.assertEqual(request_with_retries(request, 300, events), "ok")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(events), 1)

    def test_proxy_wrapped_connection_reset_retries_the_same_request(self):
        response = httpx.Response(400, request=httpx.Request("POST", "https://example.com"))
        payload = {"type": "model_proxy_error",
                   "upstream": {"code": "proxy_error", "type": "invalid_request_error",
                                "message": 'Post "https://example.com": read: connection reset by peer'}}
        for body in (payload, {"error": payload}):
            with self.subTest(body=body):
                error = BadRequestError("Model proxy error", response=response, body=body)
                request = Mock(side_effect=[error, "ok"])
                events = []
                with patch("infrastructure.react_agent.runner.sleep"):
                    self.assertEqual(request_with_retries(request, 300, events), "ok")
                self.assertEqual(request.call_count, 2)
                self.assertEqual([event["status_code"] for event in events], [400])

    def test_proxy_wrapped_http2_stream_error_retries_the_same_request(self):
        response = httpx.Response(400, request=httpx.Request("POST", "https://example.com"))
        payload = {"type": "model_proxy_error",
                   "upstream": {"code": "proxy_error", "type": "invalid_request_error",
                                "message": "stream error: stream ID 291; PROTOCOL_ERROR; received from peer"}}
        error = BadRequestError("Model proxy error", response=response, body={"error": payload})
        request = Mock(side_effect=[error, "ok"])
        events = []
        with patch("infrastructure.react_agent.runner.sleep"):
            self.assertEqual(request_with_retries(request, 300, events), "ok")
        self.assertEqual(request.call_count, 2)
        self.assertEqual([event["status_code"] for event in events], [400])

    def test_proxy_wrapped_invalid_request_is_not_retried(self):
        response = httpx.Response(400, request=httpx.Request("POST", "https://example.com"))
        for payload in (
            {"type": "model_proxy_error", "upstream": {"code": "invalid_model", "message": "Unknown model"}},
            {"type": "model_proxy_error", "upstream": {"code": "proxy_error", "message": "Malformed JSON"}},
            {"type": "invalid_request_error", "message": "Invalid parameter"},
        ):
            with self.subTest(payload=payload):
                error = BadRequestError("Invalid request", response=response, body=payload)
                request = Mock(side_effect=error)
                with patch("infrastructure.react_agent.runner.sleep"), self.assertRaises(BadRequestError):
                    request_with_retries(request, 300, [])
                self.assertEqual(request.call_count, 1)

    def test_dynamic_loop_extends_when_files_changed(self):
        _, report = self.run_agent([
            {"actions": [{"tool": "write", "path": "a.txt", "content": "first"}]},
            {"actions": [{"tool": "write", "path": "b.txt", "content": "second"}]},
            {"actions": [{"tool": "finish"}]},
        ], checker=lambda *_: {"passed": True})
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")
        self.assertEqual(report["steps"], 3)

    def test_default_loop_stops_at_one_and_a_half_times_initial_steps(self):
        (self.input / "requirements.yaml").write_text(
            "id: R\nscenarios:\n- id: S\n  steps:\n  - id: A\n    Then: The note appears\n", encoding="utf-8")
        writes = [{"actions": [{"tool": "write", "path": "progress.txt", "content": str(index)}]}
                  for index in range(1, 7)]
        model, report = self.run_agent([*writes, {"actions": [{"tool": "finish"}]}],
                                       checker=lambda *_: {"passed": True})
        self.assertEqual(report["absolute_max_steps"], 5)
        self.assertEqual(report["status"], "STEP_LIMIT")
        self.assertEqual(len(model.requests), 5)
        self.assertEqual((self.output / "progress.txt").read_text(encoding="utf-8"), "5")

    def test_identical_writes_do_not_count_as_progress(self):
        workspace = self.workspace()
        action = {"tool": "write", "path": "a.txt", "content": "same"}
        workspace.execute(action, timeout=5)
        workspace.execute(action, timeout=5)
        self.assertEqual(workspace.revision, 1)

    def test_transport_retry_exhaustion_preserves_error(self):
        error = APITimeoutError(request=httpx.Request("POST", "https://example.com"))
        request = Mock(side_effect=error)
        events = []
        with patch("infrastructure.react_agent.runner.sleep"), self.assertRaises(APITimeoutError):
            request_with_retries(request, 300, events)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(len(events), 2)

    def test_nontransient_error_is_not_retried(self):
        request = Mock(side_effect=ValueError("invalid request"))
        with self.assertRaises(ValueError):
            request_with_retries(request, 300, [])
        self.assertEqual(request.call_count, 1)

    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.input = self.root / "input"
        self.input.mkdir()
        (self.input / "requirements.yaml").write_text("description: A notes application\n", encoding="utf-8")
        self.output = self.root / "application"

    def run_agent(self, replies, **options):
        model = ScriptedModel(replies)
        report = run(self.input, self.output, model=model, install=False, **options)
        return model, report

    def test_batched_edits_then_finish_preserve_history_and_usage(self):
        model, report = self.run_agent([
            {"actions": [{"tool": "write", "path": "hello.txt", "content": "hello"},
                         {"tool": "read", "path": "hello.txt"}]},
            {"actions": [{"tool": "finish", "summary": "Built notes"}]},
        ], checker=lambda *_: {"passed": True})
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")
        self.assertFalse(report["behavior_verified"])
        self.assertEqual(report["usage"]["total_tokens"], 30)
        self.assertEqual((self.output / "hello.txt").read_text(), "hello")
        self.assertEqual(model.requests[0], model.requests[1][:len(model.requests[0])])
        self.assertIn("hello", model.requests[1][-1]["content"])

    def test_report_links_framework_input_prompt_and_acceptance_versions(self):
        _, report = self.run_agent([{"actions": [{"tool": "verify"}]}], checker=lambda *_: {"passed": True})
        manifest = json.loads((self.output / ".arc/framework-manifest.json").read_text())
        self.assertEqual(report["framework"]["source_sha256"], manifest["source_sha256"])
        self.assertIn("infrastructure/react_agent/runner.py", manifest["files"])
        self.assertEqual(len(report["input"]["requirement_sha256"]), 64)
        self.assertIsNone(report["acceptance_source_hashes"])
        self.assertTrue((self.output / ".arc/react-instructions.txt").is_file())

    def test_source_identity_survives_export_and_changes_with_code_or_prompt(self):
        root = self.root / "exported"
        module = root / "infrastructure/react_agent/prompt.py"
        module.parent.mkdir(parents=True)
        module.write_text("prompt = 'first'", encoding="utf-8")
        initial = fingerprint("first", root=root)
        self.assertEqual(initial, fingerprint("first", root=root))
        self.assertIsNone(initial["git_commit"])
        changed_prompt = fingerprint("second", root=root)
        self.assertEqual(initial["source_sha256"], changed_prompt["source_sha256"])
        self.assertNotEqual(initial["instructions_sha256"], changed_prompt["instructions_sha256"])
        module.write_text("prompt = 'second'", encoding="utf-8")
        self.assertNotEqual(initial["source_sha256"], fingerprint("first", root=root)["source_sha256"])

    def test_executable_test_batch_keeps_complete_original_context(self):
        (self.input / "requirements.yaml").write_text('id: ROOT\nchildren:\n- id: A\n  description: First workflow\n- id: B\n  description: Prerequisite workflow\n')
        model = Mock()
        model.generate.return_value = ({"files": {"A.spec.ts": "// test source"}, "cases": [
            {"requirement_id": "A", "source": "requirements.yaml#/children/0", "file": "A.spec.ts", "title": "A"}]}, {})
        report = generate_tests(self.input, self.root / "executable-suite", model=model, implementation_ids=["A"])
        payload = json.loads(model.generate.call_args.args[0][0]["content"])["requirement_contracts"]
        self.assertEqual(payload["implementation_ids"], ["A"])
        self.assertEqual({r["id"] for r in payload["contracts"]}, {"ROOT", "A", "B"})
        self.assertEqual(report["uncovered_requirements"], [])

    def test_workflow_role_defaults_preserve_explicit_roles_and_source(self):
        original = ('"Open record"(role=link) opens an editor. '
                    'Create record opens a creation form. Archive may be a link or button.')
        (self.input / "requirements.yaml").write_text(
            "id: R\ndescription: " + json.dumps(original) + "\n", encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        self.assertIn("native buttons", contracts["website_defaults"]["workflow_controls"])
        self.assertEqual(contracts["contracts"][0]["description"], raw["description"])
        self.assertEqual([(item["label"], item["role"]) for item in contracts["ui_declarations"]],
                         [("Open record", "link")])
        self.assertIn("Explicit roles and allowed alternatives", contracts["website_defaults"]["workflow_controls"])

    def test_invalid_executable_test_selection_stops_before_model_or_output(self):
        (self.input / "requirements.yaml").write_text("id: A\ndescription: Workflow\n", encoding="utf-8")
        model = Mock()
        destination = self.root / "executable-suite"
        for selected in ([], ["missing"], ["A", "A"]):
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, "distinct known"):
                generate_tests(self.input, destination, model=model, implementation_ids=selected)
        model.generate.assert_not_called()
        self.assertFalse(destination.exists())

    def test_executable_test_batch_rejects_cases_outside_requested_scope(self):
        (self.input / "requirements.yaml").write_text(
            "id: ROOT\nchildren:\n- id: A\n  description: Requested workflow\n"
            "- id: B\n  description: Prerequisite workflow\n", encoding="utf-8")
        model = Mock()
        model.generate.return_value = ({"files": {"B.spec.ts": "// test source"}, "cases": [
            {"requirement_id": "B", "source": "requirements.yaml#/children/1",
             "file": "B.spec.ts", "title": "B"}]}, {})
        destination = self.root / "executable-suite"
        with self.assertRaisesRegex(ValueError, "known requirement"):
            generate_tests(self.input, destination, model=model, implementation_ids=["A"])
        self.assertFalse(destination.exists())

    def test_failed_finish_returns_observation_and_can_repair(self):
        checker = Mock(side_effect=[{"passed": False, "error": "build failed"}, {"passed": True}])
        model, report = self.run_agent([
            {"actions": [{"tool": "finish"}]},
            {"actions": [{"tool": "write", "path": "fix.txt", "content": "fixed"}]},
            {"actions": [{"tool": "finish"}]},
        ], checker=checker)
        self.assertEqual(checker.call_count, 2)
        self.assertIn("build failed", model.requests[1][-1]["content"])
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")

    def test_format_failure_is_bounded_and_recorded(self):
        _, report = self.run_agent([ValueError("invalid JSON")], max_steps=1)
        self.assertEqual(report["status"], "STEP_LIMIT")
        events = (self.output / ".arc/react-trajectory.jsonl").read_text()
        self.assertIn("invalid JSON", events)

    def test_transport_failure_records_failure_and_propagates(self):
        with self.assertRaisesRegex(RuntimeError, "offline"):
            self.run_agent([RuntimeError("offline")])
        report = json.loads((self.output / ".arc/react-report.json").read_text())
        self.assertEqual(report["status"], "FAILED")

    def test_failed_batch_reports_each_result_and_retains_successful_edits(self):
        model, report = self.run_agent([
            {"actions": [{"tool": "write", "path": "first.txt", "content": "saved"},
                         {"tool": "replace", "path": "first.txt", "old": "absent", "new": "x"}]},
            {"actions": [{"tool": "finish"}]},
        ], checker=lambda *_: {"passed": True})
        self.assertIn("Replacement must match exactly once", model.requests[1][-1]["content"])
        self.assertEqual((self.output / "first.txt").read_text(), "saved")

    def test_finish_cannot_be_mixed_with_edits(self):
        checker = Mock()
        _, report = self.run_agent([{"actions": [{"tool": "finish"},
                                                  {"tool": "write", "path": "later.txt", "content": "yes"}]}],
                                   max_steps=1, checker=checker)
        checker.assert_not_called()
        self.assertEqual(report["status"], "STEP_LIMIT")

    def test_input_output_overlap_is_rejected_before_scaffolding(self):
        with self.assertRaisesRegex(ValueError, "separate"):
            run(self.input, self.input / "output", install=False)
        self.assertFalse((self.input / "output").exists())

    def test_invalid_budgets_are_rejected(self):
        with self.assertRaises(ValueError):
            run(self.input, self.output, max_steps=0)

    def test_invalid_action_is_an_observation(self):
        model, report = self.run_agent([{"actions": [None]}, {"actions": [{"tool": "finish"}]}],
                                       checker=lambda *_: {"passed": True})
        self.assertIn("Each action must be an object", model.requests[1][-1]["content"])

    def workspace(self):
        self.output.mkdir()
        return Workspace(self.output, self.input)

    def test_file_paths_and_input_are_checked(self):
        workspace = self.workspace()
        for path in ("../escape", "input/../escape", ".env", ".arc/private", "input/tests/hidden.ts"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                workspace.path(path)
        with self.assertRaisesRegex(ValueError, "read-only"):
            workspace.path("input/requirements.yaml", write=True)
        self.assertEqual(workspace.path("input/requirements.yaml"), self.input / "requirements.yaml")

    def test_replacement_must_be_unique(self):
        workspace = self.workspace()
        (self.output / "a.txt").write_text("x x")
        with self.assertRaises(ValueError):
            workspace.execute({"tool": "replace", "path": "a.txt", "old": "x", "new": "y"}, timeout=5)
        self.assertEqual((self.output / "a.txt").read_text(), "x x")

    def test_real_process_exit_and_timeout(self):
        workspace = self.workspace()
        result = workspace.execute({"tool": "run", "argv": [sys.executable, "-c", "print('hello')"]}, timeout=5)
        self.assertEqual(result["returncode"], 0)
        self.assertIn("hello", result["output"])
        result = workspace.execute({"tool": "run", "argv": [sys.executable, "-c", "import time; time.sleep(10)"],
                                    "timeout": 1}, timeout=2)
        self.assertEqual(result["returncode"], 124)

    def test_npx_uses_node_cli_without_windows_shell(self):
        workspace = self.workspace()
        with patch("infrastructure.react_agent.tools.npm_command", return_value=["node", "npm/bin/npm-cli.js"]), \
                patch("infrastructure.react_agent.tools.capture_process") as capture:
            capture.return_value = {"returncode": 0, "output": "ok", "elapsed_seconds": .1}
            workspace.execute({"tool": "run", "argv": ["npx", "playwright", "--version"]}, timeout=5)
        self.assertEqual(Path(capture.call_args.args[0][1]).name, "npx-cli.js")
        self.assertEqual(capture.call_args.args[0][-2:], ["playwright", "--version"])

    def test_requirement_compilation_preserves_evidence_metadata_and_sources(self):
        source = {"id": "ROOT", "description": "Parent constraint", "environment": {"locale": "en-US"},
                  "data": [{"entity": "label", "name": "Reminders"}], "children": [
                      {"id": "R1", "description": {"text": "Exact name"}, "dependencies": ["R0"],
                       "scenarios": [{"name": "Create", "steps": [{"Given": "empty", "When": "save", "Then": "persists"}]}]}]}
        import yaml
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(source), encoding="utf-8")
        raw, compiled = compile_requirements(self.input)
        self.assertEqual(raw, source)
        self.assertEqual(compiled["contracts"][0]["data"], source["data"])
        self.assertEqual(compiled["contracts"][1]["scenarios"], source["children"][0]["scenarios"])
        self.assertEqual(compiled["contracts"][1]["source"], "requirements.yaml#/children/0")
        self.assertEqual(compiled["children"]["ROOT"], ["R1"])
        self.assertEqual(compiled["implementation_ids"], ["R1"])

    def test_requirement_duplicate_ids_remain_distinct_with_source_ids(self):
        (self.input / "requirements.yaml").write_text(
            'id: ROOT\nchildren:\n- id: R\n  description: first\n- id: R\n  description: second\n', encoding="utf-8")
        _, compiled = compile_requirements(self.input)
        self.assertEqual(compiled["implementation_ids"], ["R", "R-2"])
        self.assertEqual(compiled["contracts"][2]["source_id"], "R")
        self.assertEqual(compiled["contracts"][2]["description"], "second")

    def acceptance_proposal(self):
        return {"files": {"REQ-1.spec.ts": "import {test,expect} from '@playwright/test';\ntest('notes',async({page})=>{await page.goto('/');await expect(page.getByRole('main')).toBeVisible();});"},
                "cases": [{"requirement_id": "REQ-1", "source": "requirements.yaml#",
                           "file": "REQ-1.spec.ts", "title": "notes"}]}

    def test_acceptance_compiler_uses_one_evidence_only_request_and_records_hashes(self):
        model = Mock()
        model.generate.return_value = (self.acceptance_proposal(), {"total_tokens": 20})
        output = self.root / "acceptance"
        report = generate_tests(self.input, output, model=model)
        model.generate.assert_called_once()
        payload = json.loads(model.generate.call_args.args[0][0]["content"])
        self.assertIn("contracts", payload["requirement_contracts"])
        self.assertNotIn("application_root", payload)
        self.assertEqual(report["uncovered_requirements"], [])
        self.assertEqual(len(report["files"]["REQ-1.spec.ts"]), 64)
        with self.assertRaisesRegex(ValueError, "new acceptance"):
            generate_tests(self.input, output, model=model)
        model.generate.assert_called_once()

    def test_acceptance_proposal_is_validated_before_writing(self):
        for problem in ("path", "evidence", "case"):
            proposal = self.acceptance_proposal()
            if problem == "path":
                proposal["files"]["../escape.ts"] = "bad"
            elif problem == "evidence":
                proposal["cases"][0]["source"] = "application/source.ts"
            else:
                proposal["cases"][0]["requirement_id"] = "unknown"
            model = Mock()
            model.generate.return_value = (proposal, {})
            output = self.root / problem
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                generate_tests(self.input, output, model=model)
            self.assertFalse(output.exists())

    def test_acceptance_cannot_write_inside_original_input(self):
        with self.assertRaisesRegex(ValueError, "separate"):
            generate_tests(self.input, self.input / "tests", model=Mock())

    def test_browser_summary_requires_real_unskipped_cases(self):
        report = {"stats": {"expected": 1}, "suites": [{"specs": [{"title": "case", "file": "REQ-1.spec.ts",
                    "ok": True, "tests": [{"results": [{"status": "passed"}]}]}]}]}
        self.assertTrue(summarize(report, 0)["passed"])
        report["stats"]["skipped"] = 1
        self.assertFalse(summarize(report, 0)["passed"])
        self.assertFalse(summarize({"stats": {"expected": 1}}, 0)["passed"])

    def test_browser_summary_separates_network_failure_from_assertions(self):
        report = {"suites": [{"specs": [{"title": "case", "file": "REQ-1.spec.ts", "ok": False,
                   "tests": [{"results": [{"error": {"message": "ERR_NETWORK_ACCESS_DENIED"}}]}]}]}]}
        self.assertEqual(summarize(report, 1)["kind"], "CHECK_ENVIRONMENT_ERROR")
        report["suites"][0]["specs"][0]["tests"][0]["results"][0]["error"]["message"] = "Expected visible"
        self.assertEqual(summarize(report, 1)["kind"], "ASSERTION_FAILURE")

    def test_failed_browser_step_reaches_implementation_feedback(self):
        location = {
            "source": "requirements.yaml#/description",
            "step": {"number": 4, "op": "expect", "check": "visible", "target": {"role": "heading", "name": "Details"}},
            "previous_step": {"number": 3, "op": "reload"},
            "page_path_before_step": "/records/1/edit",
            "page_path_at_error": "/records/1/edit",
        }
        error = {"message": "Error: expect(locator).toBeVisible() failed", "stack": "plan-runtime.ts:160"}
        attempt = {"status": "failed", "error": error, "annotations": [
            {"type": "arc-plan-step", "description": json.dumps(location)},
        ]}
        raw = {"suites": [{"specs": [{"title": "R / Reopen record", "file": "acceptance.spec.ts", "ok": False,
            "tests": [{"results": [attempt]}]}]}]}
        report = summarize(raw, 1)
        feedback = verification_feedback({"passed": False, "acceptance": report})
        self.assertEqual(feedback["failed_cases"][0]["plan_failure"], location)
        self.assertEqual(feedback["failed_cases"][0]["errors"], [error])

    def test_browser_suite_detects_changed_sources_and_maps_relative_report_paths(self):
        directory = self.root / "acceptance"
        model = Mock()
        model.generate.return_value = (self.acceptance_proposal(), {})
        generate_tests(self.input, directory, model=model)
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub")
        suite = BrowserSuite(directory, cli)
        raw = {"stats": {"expected": 1}, "suites": [{"specs": [{"title": "notes", "file": "REQ-1.spec.ts",
               "ok": True, "tests": [{"results": [{"status": "passed"}]}]}]}]}
        with patch("infrastructure.react_agent.verification.capture_process") as capture:
            capture.return_value = {"returncode": 0, "stdout": json.dumps(raw), "stderr": "", "output": ""}
            result = suite("http://localhost:3000", self.root / "results", 5)
        self.assertEqual(result["requirements"]["REQ-1"]["status"], "PASSED")
        (directory / "REQ-1.spec.ts").write_text("changed")
        self.assertEqual(suite("http://localhost:3000", self.root / "results2", 5)["kind"], "TEST_SUITE_CHANGED")

    def test_verify_feedback_preserves_every_failed_case_and_summarizes_other_cases(self):
        failed = {"passed": False, "acceptance": {
            "kind": "ASSERTION_FAILURE", "cases": [
                {"status": "PASSED", "title": "Other flow"},
                {"status": "FAILED", "title": "Sort rows", "requirement_ids": ["REQ-1"],
                 "errors": [{"message": "Error: expect(locator).toHaveText() failed\n\nExpected string: Alpha\nReceived string: Beta",
                             "location": {"file": "/workspace/suite/acceptance.spec.ts", "line": 12},
                             "stack": "full evidence" * 1000}]},
                {"status": "UNVERIFIED", "title": "Another flow"},
                {"status": "FAILED", "title": "Another failure", "requirement_ids": ["REQ-2"],
                 "errors": [{"message": "Other assertion evidence"}]},
            ],
            "requirements": {"REQ-1": {"status": "FAILED"}, "REQ-2": {"status": "FAILED"}}
        }}
        checker = Mock(side_effect=[failed, {"passed": True}])
        model, report = self.run_agent([{"actions": [{"tool": "verify"}]}, {"actions": [{"tool": "finish"}]}],
                                       checker=checker)
        content = model.requests[1][-1]["content"]
        feedback = json.loads(content)["observations"][0]["result"]
        self.assertEqual(feedback["status"], "ASSERTION_FAILURE")
        self.assertEqual(feedback["stage"], "acceptance")
        self.assertEqual(feedback["first_failure"]["requirement_id"], "REQ-1")
        self.assertEqual(feedback["first_failure"]["expected"], "Alpha")
        self.assertEqual(feedback["first_failure"]["observed"], "Beta")
        self.assertEqual(feedback["first_failure"]["location"]["line"], 12)
        self.assertEqual(feedback["counts"], {"passed": 1, "failed": 2, "unverified": 1})
        self.assertEqual(feedback["failed_cases"], [failed["acceptance"]["cases"][i] for i in (1, 3)])
        self.assertNotIn("report_path", feedback)
        saved = [json.loads(path.read_bytes())
                 for path in (self.output / ".arc/verification").glob("feedback-*.json")]
        self.assertIn(failed, saved)
        self.assertNotIn("Other flow", content)
        self.assertNotIn("Another flow", content)
        self.assertIn("full evidence", (self.output / ".arc/react-trajectory.jsonl").read_text())
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")

    def test_focused_pass_advances_without_model_call_and_requires_full_acceptance(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Open the notes\n", encoding="utf-8")
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R", "title": f"Notes {index}", "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible", "target": {"text": "Notes"}}]}
                         for index in range(13)]}
        cases = compile_plan(self.input, directory, plan)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        focused = {"passed": True, "build": True, "acceptance": {"kind": "ACCEPTANCE_PASSED",
            "cases": [{**cases[0], "status": "PASSED"}], "requirements": {"R": {"status": "UNVERIFIED"}}}}
        failure = {"passed": False, "build": True, "acceptance": {"kind": "ASSERTION_FAILURE",
            "cases": [{**cases[-1], "status": "FAILED", "errors": [{"message": "Heading did not appear"}]}],
            "requirements": {"R": {"status": "FAILED"}}}}
        final = {"passed": True, "build": True, "acceptance": {"kind": "ACCEPTANCE_PASSED",
            "cases": [{**case, "status": "PASSED"} for case in cases], "requirements": {"R": {"status": "PASSED"}}}}
        action = {"actions": [{"tool": "verify"}]}
        with patch("infrastructure.react_agent.runner.startup_check", side_effect=[focused, failure, final]) as check:
            model, report = self.run_agent([action, action], acceptance=suite, max_steps=2)
        self.assertEqual([call.kwargs["selection"] for call in check.call_args_list],
                         [[cases[0]["selection_tag"]], None, None])
        self.assertEqual(report["steps"], 2)
        self.assertEqual(report["usage"]["total_tokens"], 30)
        self.assertIn("Heading did not appear", model.requests[1][-1]["content"])
        self.assertEqual([check["mode"] for check in report["verification_schedule"]], ["sample", "full", "full"])
        self.assertTrue(report["behavior_verified"])

    def test_diagnostics_without_application_changes_trigger_frozen_verification(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Open the notes\n", encoding="utf-8")
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R", "title": "Notes", "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible", "target": {"text": "Notes"}}]}]}
        case, = compile_plan(self.input, directory, plan)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        failure = {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE",
            "cases": [{**case, "status": "FAILED", "errors": [{"message": "Missing heading"}]}],
            "requirements": {"R": {"status": "FAILED"}}}}
        final = {"passed": True, "acceptance": {"kind": "ACCEPTANCE_PASSED",
            "cases": [{**case, "status": "PASSED"}], "requirements": {"R": {"status": "PASSED"}}}}
        verify = {"actions": [{"tool": "verify"}]}
        probes = [{"actions": [{"tool": "write", "path": f"scripts/probe{n}.mjs", "content": f"// Probe {n}"},
                              {"tool": "run", "argv": ["node", f"scripts/probe{n}.mjs"]}]} for n in range(9)]
        edit = {"actions": [{"tool": "write", "path": "frontend/src/notes.ts", "content": "export const notes = [];"}]}
        replies = [*probes[:2], verify, *probes[2:6], edit, *probes[4:]]
        with (patch("infrastructure.react_agent.runner.AcceptanceSchedule.repair_limit", 20),
              patch("infrastructure.react_agent.runner.startup_check", side_effect=[failure, copy.deepcopy(final), final]) as check,
              patch("infrastructure.react_agent.tools.capture_process",
                    return_value={"returncode": 1, "output": "Probe failed", "elapsed_seconds": 0.01})):
            model, report = self.run_agent(replies, acceptance=suite, max_steps=20)
        self.assertEqual([call.kwargs["selection"] for call in check.call_args_list],
                         [None, [case["selection_tag"]], None])
        self.assertEqual(len(model.requests), 13)
        self.assertTrue(report["behavior_verified"])
        self.assertEqual(report["automatic_verifications"], [{"step": 13, "diagnostic_rounds": 5}])

    def test_located_failure_replays_the_exact_frozen_case_after_two_diagnostic_rounds(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Open the notes\n", encoding="utf-8")
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible", "target": {"text": title}}]}
                         for title in ("Persisted note", "Note list")]}
        first, second = compile_plan(self.input, directory, plan)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        failed = [{**case, "status": "FAILED", "plan_failure": {"step": {"number": 2, "op": "expect"}},
                   "errors": [{"message": "Missing heading"}]} for case in (first, second)]
        full_failure = {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE", "cases": failed}}
        replay_failure = {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE", "cases": failed[:1]}}
        final = {"passed": True, "acceptance": {"kind": "ACCEPTANCE_PASSED",
            "cases": [{**case, "status": "PASSED"} for case in (first, second)],
            "requirements": {"R": {"status": "PASSED"}}}}
        verify = {"actions": [{"tool": "verify"}]}
        probe = {"actions": [{"tool": "run", "argv": ["node", "probe.mjs"]}]}
        edit = {"actions": [{"tool": "write", "path": "frontend/src/notes.ts", "content": "export {};"}]}
        with (patch("infrastructure.react_agent.runner.startup_check",
                    side_effect=[full_failure, replay_failure, final]) as check,
              patch("infrastructure.react_agent.tools.capture_process",
                    return_value={"returncode": 0, "output": "Approximate probe passed", "elapsed_seconds": .01})):
            _, report = self.run_agent([verify, probe, probe, edit, verify], acceptance=suite, max_steps=5)
        self.assertEqual([call.kwargs["selection"] for call in check.call_args_list],
                         [None, [first["selection_tag"]], None])
        self.assertEqual(report["automatic_verifications"], [{"step": 3, "diagnostic_rounds": 2}])
        self.assertEqual(report["verification_schedule"][1]["frozen_replay"], first["selection_tag"])
        self.assertTrue(report["behavior_verified"])

    def test_repair_budget_moves_to_other_cases_despite_continuous_code_edits(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Open the notes\n", encoding="utf-8")
        directory = self.root / "acceptance"
        cases = [{"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                  "steps": [{"op": "goto", "url": "/"},
                            {"op": "expect", "check": "visible", "target": {"text": title}}]}
                 for title in ("Filter", "Other workflow")]
        first, other = compile_plan(self.input, directory, {"cases": cases})["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)

        def failing(step, *, final=False):
            failed = {**first, "status": "FAILED", "plan_failure": {"step": {"number": step, "op": "click"}},
                      "errors": [{"message": "filter missing"}]}
            return {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE",
                    "cases": [failed, *([passed] if final else [])], "requirements": {"R": {"status": "FAILED"}}}}

        passed = {**other, "status": "PASSED"}
        other_check = {"passed": True, "acceptance": {"kind": "ACCEPTANCE_PASSED", "cases": [passed]}}
        verify = {"tool": "verify"}
        replies = [{"actions": [verify]}]
        for number in range(1, 7):
            edit = {"tool": "write", "path": "frontend/src/filter.ts", "content": f"export const n = {number};"}
            replies.append({"actions": [edit, verify] if number <= 3 else [edit]})
        build_error = {"passed": False, "stage": "build", "build": "TypeScript error"}
        with patch("infrastructure.react_agent.runner.startup_check",
                   side_effect=[failing(4), failing(5), build_error, failing(4), other_check,
                                failing(5, final=True)]) as check:
            model, report = self.run_agent(replies, acceptance=suite, max_steps=20)
        self.assertEqual([call.kwargs["selection"] for call in check.call_args_list],
                         [None, *([[first["selection_tag"]]] * 3), [other["selection_tag"]], None])
        self.assertTrue(check.call_args.kwargs["exhaustive"])
        self.assertEqual(report["status"], "VERIFICATION_STALLED")
        self.assertFalse(report["behavior_verified"])
        self.assertEqual(report["requirements"]["R"]["status"], "FAILED")
        self.assertEqual(report["case_repairs"][first["selection_tag"]]["repair_rounds"], 6)
        self.assertEqual(report["case_repairs"][first["selection_tag"]]["failed_checks"], 4)
        self.assertEqual(report["case_repairs"][first["selection_tag"]]["last_failed_step"], 5)
        self.assertEqual(report["verification_stall"]["feedback"]["deferred_cases"], ["R / Filter"])
        self.assertEqual(len(model.requests), 7)
        events = [json.loads(line) for line in
                  (self.output / ".arc/react-trajectory.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([event["repair_attempt"]["round"] for event in events if "repair_attempt" in event],
                         list(range(1, 7)))

    def test_diff_context_replaces_one_guard_and_rolls_back_cross_requirement_regression(self):
        (self.input / "requirements.yaml").write_text("""id: ROOT
children:
- id: R
  description: Open the editor and show its tools.
- id: S
  description: 'The "Shared panel"(role=region) shows the overview. Its accessible name is "Workspace summary".'
""", encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        panel = next(item for item in contracts["ui_declarations"] if item["label"] == "Shared panel")
        editor_source = "requirements.yaml#/children/0/description"
        panel_source = "requirements.yaml#/children/1/description"
        plan = {"cases": [
            {"requirement_id": rid, "title": title, "source": source,
             "steps": [{"op": "goto", "url": "/"}, {"op": "expect", "check": "visible", "target": selector}]}
            for rid, title, source, selector in [
                ("R", "Editor", editor_source, {"text": "Editor"}),
                ("R", "Toolbar", editor_source, {"text": "Toolbar"}),
                ("R", "Sidebar", editor_source, {"text": "Sidebar"}),
                ("S", "Overview", panel_source, {"declaration": panel["id"]}),
            ]
        ], "name_resolutions": {panel["id"]: {
            "name": "Workspace summary", "source": panel_source,
            "evidence": 'Its accessible name is "Workspace summary".',
        }}}
        directory = self.root / "acceptance"
        target, first_guard, second_guard, impact = compile_plan(self.input, directory, plan)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        entry = self.output / "frontend/index.html"
        baseline = '<section aria-label="Workspace summary">\n<p>Overview</p>\n</section>'
        fixed = baseline + "\n<h1>Editor</h1>"
        checks = []

        def check(*_, selection=None, **options):
            checks.append(selection)
            content = entry.read_text(encoding="utf-8")
            cases = []
            required_text = {target["selection_tag"]: "Editor", impact["selection_tag"]: "Overview"}
            for case in (target, first_guard, second_guard, impact):
                if selection is not None and case["selection_tag"] not in selection:
                    continue
                if required_text.get(case["selection_tag"], "") not in content:
                    cases.append({**case, "status": "FAILED", "errors": [{"message": "Required content missing"}],
                                  "plan_failure": {"source": case["source"], "step": {"number": 2, "op": "expect"}}})
                else:
                    cases.append({**case, "status": "PASSED"})
            requirements = {case["requirement_id"]: {"status": "PASSED"} for case in cases}
            for case in cases:
                if case["status"] == "FAILED":
                    requirements[case["requirement_id"]]["status"] = "FAILED"
            passed = all(case["status"] == "PASSED" for case in cases)
            return {"passed": passed, "build": True, "health": True, "page": True,
                    "acceptance": {"kind": "ACCEPTANCE_PASSED" if passed else "ASSERTION_FAILURE",
                                   "cases": cases, "requirements": requirements}}

        def edit(content):
            return {"tool": "write", "path": "frontend/index.html", "content": content}

        def replace(old, new):
            return {"tool": "replace", "path": "frontend/index.html", "old": old, "new": new}

        replies = [{"actions": [edit(baseline), {"tool": "verify"}]},
                   {"actions": [replace("<p>Overview</p>", "<h1>Editor</h1>")]},
                   {"actions": [replace(baseline, fixed)]}]
        with patch("infrastructure.react_agent.runner.startup_check", side_effect=check):
            model, report = self.run_agent(replies, acceptance=suite, max_steps=8)

        for request in model.requests[1:3]:
            focus = json.loads(request[-1]["content"])["repair_focus"]
            self.assertEqual(focus["description_excerpt"], "Open the editor and show its tools.")
            self.assertEqual(focus["generated_step"]["number"], 2)
            self.assertFalse(any("description_excerpt" in msg["content"] for msg in request[:-1]))
        selected = [case["selection_tag"] for case in (target, impact, first_guard)]
        self.assertEqual(checks, [None, selected, selected, None])
        rejected, accepted = report["repair_trials"]
        self.assertEqual(rejected["outcome"], "rolled_back")
        self.assertEqual(rejected["target_status"], "PASSED")
        self.assertEqual(rejected["guards"], {impact["selection_tag"]: "FAILED",
                                              first_guard["selection_tag"]: "PASSED"})
        self.assertEqual(rejected["candidate_feedback"]["case"], impact["title"])
        self.assertNotIn(second_guard["selection_tag"], rejected["guards"])
        self.assertEqual(accepted["outcome"], "accepted")
        self.assertEqual(entry.read_text(encoding="utf-8"), fixed)
        self.assertTrue(report["behavior_verified"])

    def test_case_repair_keeps_only_evidence_backed_changes_and_restores_build(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Open the notes\n", encoding="utf-8")
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible", "target": {"text": title}},
                                    {"op": "expect", "check": "visible", "target": {"text": "Ready"}}]}
                         for title in ("Target", "Shared view")]}
        target, guard = compile_plan(self.input, directory, plan)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        entry = self.output / "frontend/src/notes.ts"
        artifact = self.output / "backend/dist/server.js"
        extra = self.output / "frontend/src/experiment.ts"
        failed = {**target, "status": "FAILED",
                  "plan_failure": {"source": target["source"], "step": {"number": 2, "op": "expect"},
                                   "page_path_at_error": "/home"},
                  "errors": [{"message": "Target missing"}]}
        later = {**failed, "plan_failure": {"source": target["source"], "step": {"number": 3}}}
        target_pass, guard_pass = ({**case, "status": "PASSED"} for case in (target, guard))
        unrelated = {"selection_tag": "unrelated", "title": "Other baseline failure", "status": "FAILED",
                     "errors": [{"message": "Full baseline evidence for another case"}]}
        checks = []

        def check(*_, selection=None, **options):
            checks.append(selection)
            if len(checks) == 1:
                self.assertEqual(entry.read_text(), "baseline")
                artifact.parent.mkdir(parents=True)
                artifact.write_text("baseline build")
                cases = [unrelated, failed, guard_pass]
            elif len(checks) == 2:
                self.assertEqual(entry.read_text(), "bad patch")
                self.assertTrue(extra.is_file())
                artifact.write_text("bad build")
                candidate = {**failed, "plan_failure": {**failed["plan_failure"], "page_path_at_error": "/editor",
                    "route_changes": [{"from": "/home", "to": "/editor", "step": 2}]}}
                cases = [{**guard, "status": "FAILED", "errors": [{"message": "Guard failed first in report"}]}, candidate]
            elif len(checks) == 3:
                self.assertEqual(entry.read_text(), "regressing patch")
                self.assertFalse(extra.exists())
                self.assertEqual(artifact.read_text(), "baseline build")
                cases = [later, {**guard, "status": "FAILED", "errors": [{"message": "Guard failed"}],
                                 "plan_failure": {"source": guard["source"], "step": {"number": 2, "op": "expect"}}}]
            elif len(checks) == 4:
                self.assertEqual(entry.read_text(), "build failure")
                artifact.write_text("failed build")
                return {"passed": False, "stage": "build", "build": "TypeScript error"}
            elif len(checks) == 5:
                self.assertEqual(entry.read_text(), "progress patch")
                self.assertEqual(artifact.read_text(), "baseline build")
                artifact.write_text("progress build")
                cases = [later, guard_pass]
            else:
                self.assertEqual(entry.read_text(), "good patch")
                self.assertFalse(extra.exists())
                self.assertEqual(artifact.read_text(), "progress build")
                cases = [target_pass, guard_pass]
            passed = all(case["status"] == "PASSED" for case in cases)
            return {"passed": passed, "build": True, "health": True, "page": True,
                    "acceptance": {"kind": "ACCEPTANCE_PASSED" if passed else "ASSERTION_FAILURE",
                                   "cases": cases, "requirements": {"R": {"status": "PASSED" if passed else "FAILED"}}}}

        def edit(value):
            return {"tool": "write", "path": "frontend/src/notes.ts", "content": value}

        replies = [{"actions": [edit("baseline"), {"tool": "verify"}]},
                   {"actions": [edit("bad patch"), {"tool": "write", "path": "frontend/src/experiment.ts", "content": ""}]},
                   {"actions": [edit("regressing patch")]}, {"actions": [edit("build failure")]},
                   {"actions": [edit("progress patch")]}, {"actions": [edit("good patch")]},
                   {"actions": [{"tool": "verify"}]}]
        with patch("infrastructure.react_agent.runner.startup_check", side_effect=check):
            model, report = self.run_agent(replies, acceptance=suite, max_steps=8)
        selected = [target["selection_tag"], guard["selection_tag"]]
        self.assertEqual(checks, [None, *([selected] * 5), None])
        trials = report["repair_trials"]
        self.assertEqual([attempt["outcome"] for attempt in trials], ["rolled_back"] * 3 + ["progress", "accepted"])
        candidate = trials[0]["candidate_feedback"]
        self.assertEqual(trials[0]["also_failed"][0]["case"], guard["title"])
        self.assertEqual(trials[0]["also_failed"][0]["message"], "Guard failed first in report")
        self.assertEqual(trials[1]["also_failed"][0]["step"]["number"], 3)
        self.assertNotIn("also_failed", trials[2])
        self.assertEqual(candidate["case"], "R / Target")
        self.assertEqual(candidate["plan_failure"]["page_path_at_error"], "/editor")
        self.assertEqual(candidate["plan_failure"]["route_changes"][0]["from"], "/home")
        self.assertEqual(trials[1]["candidate_feedback"]["case"], guard["title"])
        self.assertEqual(trials[1]["candidate_feedback"]["plan_failure"]["step"]["number"], 2)
        self.assertEqual((trials[1]["before_step"], trials[1]["after_step"]), (2, 3))
        self.assertEqual(trials[1]["guards"][guard["selection_tag"]], "FAILED")
        self.assertEqual(trials[2]["result"], "build")
        self.assertEqual(report["case_repairs"][target["selection_tag"]]["repair_rounds"], 5)
        self.assertEqual(report["case_repairs"][target["selection_tag"]]["failed_checks"], 4)
        self.assertEqual(len(model.requests), 6)
        request = json.loads(model.requests[3][-1]["content"])
        result = next(obs["result"] for obs in request["observations"] if obs["tool"] == "verify")
        self.assertEqual(result["repair_trial"]["candidate_feedback"]["case"], guard["title"])
        self.assertEqual(result["repair_trial"]["also_failed"][0]["case"], target["title"])
        self.assertIn("Full baseline evidence for another case", model.requests[1][-1]["content"])
        for request in model.requests[2:5]:
            observations = json.loads(request[-1]["content"])["observations"]
            feedback = next(item["result"] for item in observations if item["tool"] == "verify")
            self.assertEqual(feedback["counts"], {"passed": 1, "failed": 2, "unverified": 0})
            self.assertEqual([case["title"] for case in feedback["failed_cases"]], ["R / Target"])
            self.assertEqual(feedback["first_failure"]["case"], "R / Target")
            self.assertNotIn("Full baseline evidence for another case", request[-1]["content"])
        snapshots = [json.loads(path.read_text(encoding="utf-8"))
                     for path in (self.output / ".arc/verification").glob("feedback-*.json")]
        rolled_back = [snapshot for snapshot in snapshots
                       if snapshot.get("repair_trial", {}).get("outcome") == "rolled_back"]
        self.assertEqual(len(rolled_back), 3)
        for snapshot in rolled_back:
            self.assertIn(unrelated, snapshot["acceptance"]["cases"])
        self.assertIn("rolled_back", model.requests[2][-1]["content"])
        self.assertIn('"/editor"', model.requests[2][-1]["content"])
        self.assertIn('"/home"', model.requests[2][-1]["content"])
        self.assertTrue(report["behavior_verified"])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_initial_sample_reports_other_branches_after_two_failures(self):
        requirements = "id: ROOT\ndescription: Sample independent workflows\nchildren:\n"
        requirements += "".join(f"- id: R{branch}\n  description: Show heading {branch}\n"
                                for branch in range(3))
        (self.input / "requirements.yaml").write_text(requirements, encoding="utf-8")
        directory = self.root / "acceptance"
        cases = [
            {"requirement_id": f"R{branch}", "title": f"Heading {branch} variant {variant}",
             "source": f"requirements.yaml#/children/{branch}/description",
             "steps": [{"op": "goto", "url": "/"},
                       {"op": "expect", "check": "visible", "target": {"role": "heading", "name": f"Expected {branch}"}}]}
            for branch in range(3) for variant in range(5)
        ]
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h1>Overview</h1>")

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def check(_root, timeout, *, selection=None, exhaustive=False, **_):
                    outcome = suite(f"http://127.0.0.1:{server.server_port}", self.root / "browser", min(60, timeout),
                                    selection=selection, exhaustive=exhaustive)
                    return {"passed": outcome["passed"], "build": True, "health": True, "page": True,
                            "acceptance": outcome}

                replies = [{"actions": [{"tool": "verify"}]}, {"actions": [{"tool": "read", "path": "package.json"}]}]
                with patch("infrastructure.react_agent.runner.startup_check", side_effect=check):
                    model, report = self.run_agent(replies, acceptance=suite, max_steps=2)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        sample, = report["verification_schedule"]
        self.assertEqual((sample["mode"], sample["executed"], sample["selected"]), ("sample", 3, 3))
        feedback = json.loads(model.requests[1][-1]["content"])["observations"][0]["result"]
        self.assertEqual([case["requirement_ids"] for case in feedback["failed_cases"]], [["R0"], ["R1"], ["R2"]])
        self.assertFalse(report["behavior_verified"])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_repair_trial_restores_a_view_after_a_real_guard_regression(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Show two headings\n", encoding="utf-8")
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible",
                                     "target": {"role": "heading", "name": title}}]}
                         for title in ("Shared view", "Target")]}
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        page = self.output / "frontend/index.html"
        baseline = "<h1>Shared view</h1>"
        good = baseline + "<h2>Target</h2>"
        served = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(page.read_bytes())

            def log_message(self, *_):
                pass

        def edit(value):
            return {"tool": "write", "path": "frontend/index.html", "content": value}

        def check(_root, _timeout, *, selection=None, **_):
            served.append(page.read_text())
            outcome = suite(f"http://127.0.0.1:{server.server_port}", self.root / f"browser-{len(served)}", 60,
                            selection=selection)
            return {"passed": outcome["passed"], "build": True, "health": True, "page": True, "acceptance": outcome}

        replies = [{"actions": [edit(baseline), {"tool": "verify"}]}, {"actions": [edit("<h1>Target</h1>")]},
                   {"actions": [{"tool": "read", "path": "frontend/index.html"}, edit(good)]}]
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("infrastructure.react_agent.runner.startup_check", side_effect=check):
                    model, report = self.run_agent(replies, acceptance=suite, max_steps=8)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(served, [baseline, "<h1>Target</h1>", good, good, good])
        self.assertEqual(len(report["shared_state_checks"]), 1)
        self.assertEqual([trial["outcome"] for trial in report["repair_trials"]], ["rolled_back", "accepted"])
        self.assertIn("Shared view", model.requests[2][-1]["content"])
        self.assertTrue(report["behavior_verified"])

    def failed_named_record_check(self, field="book"):
        error = "locator.click: Timeout 10000ms exceeded.\nCall log:\n- waiting for " + field + " [" + str(uuid4()) + "]"
        return {"passed": False, "build": True, "health": True, "page": True, "acceptance": {
            "kind": "ASSERTION_FAILURE",
            "cases": [{"file": "acceptance.spec.ts", "title": "REQ-1 / Open record", "status": "FAILED",
                       "requirement_ids": ["REQ-1"], "errors": [{"message": error}]}],
            "requirements": {"REQ-1": {"status": "FAILED"}},
        }}

    def test_repeated_same_verify_failure_on_unchanged_application_stops(self):
        checker = Mock(side_effect=lambda *_: self.failed_named_record_check())
        actions = [{"actions": [{"tool": "finish"}]}] * 7
        model, report = self.run_agent(actions, max_steps=7, checker=checker)
        self.assertEqual(checker.call_count, 3)
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(report["status"], "VERIFICATION_STALLED")
        self.assertFalse(report["behavior_verified"])
        self.assertEqual(report["verification_stall"]["consecutive_checks"], 3)
        self.assertEqual(report["checks"]["acceptance"]["requirements"]["REQ-1"]["status"], "FAILED")

    def test_changed_file_or_changed_failure_resets_repeated_verify_guard(self):
        verify = {"actions": [{"tool": "verify"}]}
        edit = {"actions": [{"tool": "write", "path": "notes.txt", "content": "changed"}]}
        passed = {"passed": True, "acceptance": {"kind": "ACCEPTANCE_PASSED",
                                                "requirements": {"REQ-1": {"status": "PASSED"}}}}
        checker = Mock(side_effect=[self.failed_named_record_check() for _ in range(4)]
                                   + [self.failed_named_record_check("shelf"), passed])
        _, report = self.run_agent([verify, verify, edit, verify, verify, verify, verify], max_steps=7, checker=checker)
        self.assertEqual(checker.call_count, 6)
        self.assertEqual(report["status"], "ACCEPTANCE_PASSED")

    def test_feedback_keeps_locator_evidence_beyond_the_short_preview(self):
        failed = self.failed_named_record_check()
        case = failed["acceptance"]["cases"][0]
        case["errors"][0]["message"] += "\n" + "\n".join(
            [f"- locator resolution {index}" for index in range(6)] + ["- final locator timed out"])
        model, _ = self.run_agent([{"actions": [{"tool": "verify"}]}, {"actions": [{"tool": "finish"}]}],
                                  checker=Mock(side_effect=[failed, {"passed": True}]))
        feedback = json.loads(model.requests[1][-1]["content"])["observations"][0]["result"]
        self.assertEqual(feedback["failed_cases"], [case])
        self.assertIn("final locator timed out", feedback["failed_cases"][0]["errors"][0]["message"])

    def test_startup_success_without_acceptance_keeps_requirements_unverified(self):
        _, report = self.run_agent([{"actions": [{"tool": "finish"}]}], checker=lambda *_: {"passed": True})
        self.assertTrue(all(item["status"] == "UNVERIFIED" for item in report["requirements"].values()))

    def test_external_acceptance_failure_is_returned_for_application_repair(self):
        result = {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE", "requirements": {"REQ-1": {"status": "FAILED"}}}}
        model, report = self.run_agent([{"actions": [{"tool": "finish"}]}],
                                       max_steps=1, checker=lambda *_: result)
        self.assertEqual(report["requirements"]["REQ-1"]["status"], "FAILED")
        self.assertEqual(report["status"], "STEP_LIMIT")

    def test_ui_role_annotations_keep_exact_evidence_and_conditional_name_default(self):
        (self.input / "requirements.yaml").write_text('''id: R
description: 'Show "Saved"(role=status) with "Undo"(role=button).'
''', encoding="utf-8")
        _, compiled = compile_requirements(self.input)
        status, button = compiled["ui_declarations"]
        self.assertEqual(status["evidence"], '"Saved"(role=status)')
        self.assertEqual(status["default_accessible_name"], "Saved")
        self.assertEqual(status["source"], "requirements.yaml#/description")
        self.assertNotIn("default_accessible_name", button)
        self.assertEqual(button["container"], status["id"])
        self.assertEqual(button["container_evidence"], '"Saved"(role=status) with "Undo"(role=button)')
        self.assertIn("Explicit requirements", compiled["website_defaults"]["feedback_names"])

    def test_expected_failure_cannot_count_as_passing_acceptance(self):
        raw = {"stats": {"expected": 1}, "suites": [{"specs": [{"title": "case", "file": "R.spec.ts", "ok": True,
               "tests": [{"expectedStatus": "failed", "results": [{"status": "failed"}]}]}]}]}
        self.assertFalse(summarize(raw, 0)["passed"])

    def test_skipped_cases_remain_unverified(self):
        raw = {"stats": {"skipped": 1}, "suites": [{"specs": [{"title": "case", "file": "R.spec.ts", "ok": True,
               "tests": [{"results": [{"status": "skipped"}]}]}]}]}
        report = summarize(raw, 0)
        self.assertFalse(report["passed"])
        self.assertEqual(report["cases"][0]["status"], "UNVERIFIED")

    def test_case_cannot_claim_unknown_ui_coverage(self):
        proposal = self.acceptance_proposal()
        proposal["cases"][0]["ui_checks"] = ["invented"]
        model = Mock()
        model.generate.return_value = (proposal, {})
        with self.assertRaisesRegex(ValueError, "declaration IDs"):
            generate_tests(self.input, self.root / "invalid-ui", model=model)

    def test_verify_action_runs_the_acceptance_gate(self):
        _, report = self.run_agent([{"actions": [{"tool": "verify"}]}], checker=lambda *_: {"passed": True})
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")

    def test_batch_can_verify_after_writing_and_skips_verify_after_failed_edit(self):
        def check(*_):
            self.assertEqual((self.output / "result.txt").read_text(), "ready")
            return {"passed": True}

        checker = Mock(side_effect=check)
        model, report = self.run_agent([
            {"actions": [{"tool": "replace", "path": "package.json", "old": "not there", "new": "bad"},
                         {"tool": "verify"}]},
            {"actions": [{"tool": "write", "path": "result.txt", "content": "ready"}, {"tool": "verify"}]},
        ], checker=checker, max_steps=2)
        checker.assert_called_once()
        self.assertIn("preceding action failed", model.requests[1][-1]["content"])
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")

    def test_verify_reuses_standard_build_for_identical_files_only(self):
        for change in ("none", "source", "artifact", "command", "failed build", "custom hook"):
            with self.subTest(change=change):
                self.output = self.root / change

                def command(_argv, *, cwd, **_):
                    if change == "failed build":
                        return {"returncode": 1, "output": "failed", "elapsed_seconds": 0}
                    for name in ("frontend/dist/index.html", "backend/dist/server.js"):
                        target = cwd / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text("built", encoding="utf-8")
                    return {"returncode": 0, "output": "", "elapsed_seconds": 0}

                actions = [{"tool": "run", "argv": ["npm", "run", "build"]}]
                if change == "source":
                    actions.append({"tool": "write", "path": "frontend/new.ts", "content": "changed"})
                elif change == "command":
                    actions.append({"tool": "run", "argv": ["node", "script.js"]})
                model = ScriptedModel([{"actions": actions}, {"actions": [{"tool": "verify"}]}])
                generate = model.generate

                def propose(messages, timeout):
                    if change == "artifact" and model.requests:
                        (self.output / "backend/dist/server.js").write_text("modified", encoding="utf-8")
                    if change == "custom hook" and not model.requests:
                        package = self.output / "package.json"
                        data = json.loads(package.read_text(encoding="utf-8"))
                        data["scripts"]["prebuild"] = "node prepare.mjs"
                        package.write_text(json.dumps(data), encoding="utf-8")
                    return generate(messages, timeout)

                model.generate = propose
                with patch("infrastructure.react_agent.tools.capture_process", side_effect=command), \
                     patch("infrastructure.react_agent.runner.startup_check", return_value={"passed": True}) as check:
                    run(self.input, self.output, model=model, install=False)
                self.assertEqual(check.call_args.kwargs.get("reuse_build", False), change == "none")

    def test_reused_build_still_starts_the_application(self):
        workspace = self.workspace()
        with patch("infrastructure.react_agent.runner.capture_process") as build, \
             patch("infrastructure.react_agent.runner.start_process", side_effect=OSError("launch attempted")) as start:
            with self.assertRaisesRegex(OSError, "launch attempted"):
                startup_check(workspace.output, 20, reuse_build=True)
        build.assert_not_called()
        start.assert_called_once()

    def test_collection_detects_a_case_claim_that_has_no_executable_test(self):
        directory = self.root / "acceptance"
        proposal = self.acceptance_proposal()
        proposal["cases"].append({**proposal["cases"][0], "title": "invented test"})
        model = Mock()
        model.generate.return_value = (proposal, {})
        generate_tests(self.input, directory, model=model)
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub")
        suite = BrowserSuite(directory, cli)
        raw = {"stats": {}, "suites": [{"specs": [{"title": "notes", "file": "REQ-1.spec.ts",
               "ok": True, "tests": [{"results": []}]}]}]}
        with patch("infrastructure.react_agent.verification.capture_process") as capture:
            capture.return_value = {"returncode": 0, "stdout": json.dumps(raw), "stderr": "", "output": ""}
            result = suite.collect(self.root / "results")
        self.assertFalse(result["passed"])
        self.assertEqual(result["kind"], "TEST_SUITE_ERROR")
        self.assertEqual(result["missing_case_claims"][0]["title"], "invented test")

    def test_collection_normalizes_relative_artifact_paths_before_process_start(self):
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub")
        directory = self.root / "suite"
        directory.mkdir()
        suite = BrowserSuite(directory, cli)
        with TemporaryDirectory(dir=Path.cwd()) as temporary:
            relative = Path(temporary).relative_to(Path.cwd()) / "results"
            with patch("infrastructure.react_agent.verification.capture_process") as capture:
                capture.return_value = {"returncode": 0, "stdout": '{"suites":[]}', "stderr": "", "output": ""}
                suite.collect(relative)
            self.assertTrue(Path(capture.call_args.kwargs["cwd"]).is_absolute())
            self.assertTrue(Path(capture.call_args.args[0][4]).is_absolute())

    def test_resume_keeps_saved_actions_and_observations(self):
        self.run_agent([{"actions": [{"tool": "write", "path": "saved.txt", "content": "original"}]}], max_steps=1)
        model = ScriptedModel([{"actions": [{"tool": "verify"}]}])
        report = run(self.input, self.output, model=model, install=False, resume=True,
                     checker=Mock(side_effect=[{"passed": False, "error": "Recheck saved application"}, {"passed": True}]))
        self.assertIn("original", json.dumps(model.requests[0]))
        self.assertEqual(report["previous_runs"][0]["status"], "STEP_LIMIT")
        self.assertGreaterEqual(report["total_elapsed_seconds"], report["elapsed_seconds"])
        self.assertEqual((self.output / "saved.txt").read_text(), "original")

    def test_resume_supplies_current_failure_before_requesting_model_actions(self):
        self.run_agent([{"actions": [{"tool": "write", "path": "saved.txt", "content": "original"}]}], max_steps=1)
        model = ScriptedModel([{"actions": [{"tool": "verify"}]}])
        checker = Mock(side_effect=[{"passed": False, "error": "Current suite fails on prefilled field"}, {"passed": True}])
        report = run(self.input, self.output, model=model, install=False, resume=True, checker=checker)
        self.assertIn("Current suite fails on prefilled field", json.dumps(model.requests[0]))
        self.assertEqual(checker.call_count, 2)
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")

    def test_empty_actions_with_frozen_acceptance_run_actual_verification(self):
        checker = Mock(return_value={"passed": False, "error": "Still broken"})
        _, report = self.run_agent([{"actions": [], "progress": "Complete"}], max_steps=1,
                                   acceptance=lambda *_: None, checker=checker)
        checker.assert_called_once()
        self.assertEqual(report["status"], "STEP_LIMIT")
        self.assertFalse(report["behavior_verified"])

    def test_resume_rejects_changed_original_requirements(self):
        self.run_agent([{"actions": [{"tool": "write", "path": "saved.txt", "content": "original"}]}], max_steps=1)
        snapshot = (self.output / ".arc/requirements.json").read_bytes()
        (self.input / "requirements.yaml").write_text('description: changed\n')
        with self.assertRaisesRegex(ValueError, "source changed"):
            run(self.input, self.output, install=False, resume=True, model=Mock())
        self.assertEqual((self.output / ".arc/requirements.json").read_bytes(), snapshot)

    def test_fail_fast_notice_does_not_hide_the_actual_application_assertion(self):
        raw = {"stats": {"unexpected": 1, "skipped": 1},
               "errors": [{"message": "\u001b[31mTesting stopped early after 1 maximum allowed failures.\u001b[39m"}],
               "suites": [{"specs": [
                   {"title": "failed", "file": "R.spec.ts", "ok": False,
                    "tests": [{"results": [{"status": "failed", "error": {"message": "Expected visible"}}]}]},
                   {"title": "later", "file": "R2.spec.ts", "ok": True,
                    "tests": [{"results": [{"status": "skipped"}]}]},
               ]}]}
        result = summarize(raw, 1)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE")
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["runner_notes"]), 1)
        self.assertEqual(result["cases"][1]["status"], "UNVERIFIED")

    def test_compiled_requirement_fingerprint_ignores_yaml_comments(self):
        _, before = compile_requirements(self.input)
        with (self.input / "requirements.yaml").open("a", encoding="utf-8") as stream:
            stream.write("# formatting-only revision\n")
        _, after = compile_requirements(self.input)
        self.assertNotEqual(before["source_sha256"], after["source_sha256"])
        self.assertEqual(before["requirement_sha256"], after["requirement_sha256"])

    def test_wrong_requirement_version_is_rejected_before_model_or_output(self):
        model = Mock()
        acceptance = Mock(manifest={"requirement_sha256": "different"})
        with self.assertRaisesRegex(ValueError, "different requirements"):
            run(self.input, self.output, model=model, acceptance=acceptance, install=False)
        model.generate.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_expected_business_text_cannot_be_misclassified_as_infrastructure(self):
        raw = {"stats": {"unexpected": 1}, "suites": [{"specs": [{"title": "message", "file": "R.spec.ts", "ok": False,
            "tests": [{"results": [{"status": "failed", "error": {
                "message": "Error: expect(locator).toBeVisible() failed\nLocator: getByText('Cannot find module')"}}]}]}]}]}
        self.assertEqual(summarize(raw, 1)["kind"], "ASSERTION_FAILURE")

    def test_an_application_startup_error_is_returned_for_implementation_repair(self):
        raw = {"stats": {"unexpected": 1}, "suites": [{"specs": [{"title": "start", "file": "R.spec.ts", "ok": False,
            "tests": [{"results": [{"status": "failed", "error": {
                "message": "Error: Application did not start: Cannot find module backend.js"}}]}]}]}]}
        self.assertEqual(summarize(raw, 1)["kind"], "ASSERTION_FAILURE")

    def test_mass_failure_feedback_caps_inline_cases_and_truncates_giant_locator_dumps(self):
        giant = "\x1b[31mError: strict mode violation\x1b[39m\n" + ("Locator: .or(getByRole('region'))\n" * 160) + "at tail:1"
        cases = [{
            "file": "acceptance.spec.ts",
            "title": f"REQ-{i} / Case {i}",
            "selection_tag": f"@arc-{i:064x}",
            "status": "FAILED",
            "plan_failure": {"step": {"number": i + 1, "op": "click"}},
            "errors": [{"message": giant if i == 0 else f"Missing item {i}", "stack": "long stack"}],
        } for i in range(14)]
        feedback = verification_feedback({"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE", "cases": cases}})
        self.assertEqual(len(feedback["failed_cases"]), 8)
        self.assertEqual(feedback["omitted_failure_count"], 6)
        self.assertEqual(len(feedback["other_failed_cases"]), 6)
        self.assertEqual(feedback["other_failed_cases"][0], {"title": "REQ-8 / Case 8", "step": 9})
        first_msg = feedback["failed_cases"][0]["errors"][0]["message"]
        self.assertLessEqual(len(first_msg), 2500)
        self.assertIn("strict mode violation", first_msg)
        self.assertIn("at tail:1", first_msg)
        self.assertNotIn("stack", feedback["failed_cases"][0]["errors"][0])

    def test_shared_state_audit_replays_frozen_cases_and_reports_state_dependent_failure(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Show saved records\n", encoding="utf-8")
        directory = self.root / "acceptance"
        cases = compile_plan(self.input, directory, {"cases": [
            {"requirement_id": "R", "source": "requirements.yaml#/description", "title": title,
             "steps": [{"op": "goto", "url": "/"}, {"op": "expect", "check": "visible", "target": {"text": title}}]}
            for title in ("Saved records", "Workspace identity")
        ]})["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)
        def build_artifacts(root):
            for artifact in ("frontend/dist/index.html", "backend/dist/server.js"):
                path = root / artifact
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("// intentionally minimal build artifact", encoding="utf-8")

        passing = {"passed": True, "build": True, "health": True, "page": True,
                   "acceptance": {"kind": "ACCEPTANCE_PASSED", "stats": {"duration": 10000},
                                  "cases": [{**case, "status": "PASSED"} for case in cases],
                                  "requirements": {"R": {"status": "PASSED"}}}}
        failing = {**passing, "passed": False, "acceptance": {
            "kind": "ASSERTION_FAILURE", "cases": [
                {**cases[0], "status": "PASSED"},
                {**cases[1], "status": "FAILED", "plan_failure": {"step": {"number": 2, "op": "expect"}},
                 "errors": [{"message": "Strict lookup matched two workspace identities"}]},
            ],
        }}
        verify = {"tool": "verify"}
        replies = [{"actions": [verify]}, {"actions": [
            {"tool": "write", "path": "frontend/src/workspace.ts", "content": "export const scoped = true;"},
            verify,
        ]}]
        checks = iter((passing, failing, passing, passing))

        def startup(root, _timeout, *, acceptance, **_):
            if acceptance is suite:
                build_artifacts(root)
            return copy.deepcopy(next(checks))

        with patch("infrastructure.react_agent.runner.startup_check", side_effect=startup) as check:
            model, report = self.run_agent(replies, acceptance=suite, max_steps=4)
        self.assertEqual(check.call_count, 4)
        self.assertIs(check.call_args_list[0].kwargs["acceptance"], suite)
        self.assertIs(check.call_args_list[2].kwargs["acceptance"], suite)
        self.assertFalse(hasattr(check.call_args_list[1].kwargs["acceptance"], "for_application"))
        self.assertFalse(hasattr(check.call_args_list[3].kwargs["acceptance"], "for_application"))
        feedback = json.loads(model.requests[1][-1]["content"])["observations"][-1]["result"]
        self.assertEqual(feedback["status"], "CONTRACT_AUDIT_REQUIRED")
        findings = feedback["contract_audit"]["shared_state_failures"]
        self.assertEqual([case["title"] for case in findings], ["R / Workspace identity"])
        self.assertIn("Strict lookup matched two", findings[0]["errors"][0]["message"])
        self.assertEqual([result["status"] for result in report["shared_state_checks"]],
                         ["ASSERTION_FAILURE", "ACCEPTANCE_PASSED"])
        self.assertTrue(report["behavior_verified"])

        for shared_result, expected_calls, expected_reqs in ((failing, 2, 2), ({"passed": False, "stage": "startup"}, 2, 1)):
            with self.subTest(shared_result=shared_result.get("stage", "unchanged")):
                self.output = self.root / f"shared-{expected_reqs}"
                checks = iter((passing, shared_result, passing))
                with patch("infrastructure.react_agent.runner.startup_check", side_effect=startup) as check:
                    model, report = self.run_agent([{"actions": [verify]}] * 2, acceptance=suite, max_steps=4)
                self.assertEqual(check.call_count, expected_calls)
                self.assertEqual(len(model.requests), expected_reqs)
                self.assertEqual(len(report["shared_state_checks"]), 1)
                self.assertEqual(report["status"], "ACCEPTANCE_PASSED")
                self.assertTrue(report["behavior_verified"])

    def test_shared_progress_checkpoint_and_bounded_followup(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Save items\n", encoding="utf8")
        directory = self.root / "acceptance"
        cases = compile_plan(self.input, directory, {"cases": [
            {"requirement_id": "R", "source": "requirements.yaml#/description", "title": name,
             "steps": [{"op": "goto", "url": "/"}, {"op": "expect", "check": "visible", "target": {"text": name}}]}
            for name in ("First", "Second", "Guard")
        ]})["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf8")
        suite = BrowserSuite(directory, cli)

        def result(*numbers):
            rows = []
            for index, (case, number) in enumerate(zip(cases, numbers)):
                row = {**case, "status": "PASSED"}
                if number:
                    row.update(status="FAILED", plan_failure={"source": f"requirements.yaml#/scenarios/{index}",
                               "step": {"number": number, "op": "expect", "target": {"text": f"Saved {number}"}}})
                rows.append(row)
            return {"passed": not any(numbers), "build": True, "health": True, "page": True,
                    "acceptance": {"stats": {"duration": 100}, "cases": rows,
                                   "kind": "ASSERTION_FAILURE" if any(numbers) else "ACCEPTANCE_PASSED",
                                   "requirements": {"R": {"status": "PASSED"}}}}

        def change(value):
            return {"actions": [{"tool": "write", "path": "frontend/src/revision.ts", "content": value},
                                {"tool": "verify"}]}

        green = result(0, 0, 0)
        later = result(4, 4, 0)
        for name, second, third, kept in [
            ("no_shift", result(2, 2, 0), None, "first"),
            ("single", result(4, 0, 0), None, "first"),
            ("recovered", later, green, "next"),
            ("partial", later, result(0, 4, 0), "next"),
            ("earlier", later, result(0, 2, 0), "first"),
            ("stuck", later, later, "first"),
            ("regressed", later, result(0, 0, 3), "first"),
            ("incomplete", later, result(0, 0), "first"),
        ]:
            with self.subTest(name=name):
                self.output = self.root / name
                replies = [{"actions": [{"tool": "verify"}]}, change("first"), change("next")]
                checks = [green, result(2, 2, 0), green, second, green, third]
                with patch("infrastructure.react_agent.runner.startup_check", side_effect=copy.deepcopy(checks)) as check:
                    model, report = self.run_agent(replies, acceptance=suite, max_steps=6)
                self.assertEqual((self.output / "frontend/src/revision.ts").read_text(), kept)
                self.assertEqual(check.call_count, 6 if third else 4)
                self.assertEqual(len(model.requests), 3 if third else 2)
                self.assertTrue(report["behavior_verified"])
                if third:
                    self.assertEqual(report["shared_followup"]["advanced_cases"], 2)

        for limit in (3, 6):
            self.output = self.root / f"limit-{limit}"
            pending = change("unverified")
            pending["actions"].pop()
            replies = [{"actions": [{"tool": "verify"}]}, change("first"), pending, TimeoutError()]
            with patch("infrastructure.react_agent.runner.startup_check",
                       side_effect=copy.deepcopy([green, result(2, 2, 0), green, later])):
                model, report = self.run_agent(replies, acceptance=suite, max_steps=limit)
            self.assertEqual(len(model.requests), 2 if limit == 3 else 4)
            self.assertTrue(report["behavior_verified"])
            self.assertEqual((self.output / "frontend/src/revision.ts").read_text(), "first")
            if limit == 6:
                self.assertEqual(report["contract_audit_outcome"]["reason"], "TimeoutError")

    def test_contract_completeness_gate_audits_gaps_and_restores_verified_snapshot_on_regression(self):
        (self.input / "requirements.yaml").write_text(
            'id: ROOT\nchildren:\n- id: R1\n  description: \'Show "Header"(role=region) and "Export"(role=button).\'\n'
            '- id: R2\n  description: Secondary workflow.\n',
            encoding="utf-8",
        )
        directory = self.root / "acceptance"
        plan = {"cases": [{"requirement_id": "R1", "title": "Header", "source": "requirements.yaml#/children/0/description",
                           "steps": [{"op": "goto", "url": "/"},
                                     {"op": "expect", "check": "visible", "target": {"declaration": "UI-1"}}]}]}
        case, = compile_plan(self.input, directory, plan, require_coverage=False)["cases"]
        cli = self.root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub", encoding="utf-8")
        suite = BrowserSuite(directory, cli)

        passing = {"passed": True, "build": True, "health": True, "page": True,
                   "acceptance": {"kind": "ACCEPTANCE_PASSED", "cases": [{**case, "status": "PASSED"}],
                                  "requirements": {"R1": {"status": "PASSED"}}}}
        failing = {"passed": False, "build": True, "health": True, "page": True,
                   "acceptance": {"kind": "ASSERTION_FAILURE",
                                  "cases": [{**case, "status": "FAILED", "errors": [{"message": "Broken header"}]}],
                                  "requirements": {"R1": {"status": "FAILED"}}}}

        with self.subTest("completes_audit_and_delivers_upgraded_app"):
            self.output = self.root / "app_upgraded"
            replies = [
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const u = 'seed@example.com';"},
                             {"tool": "verify"}]},
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const clean = true;"},
                             {"tool": "verify"}]},
            ]
            with patch("infrastructure.react_agent.runner.startup_check",
                       side_effect=[copy.deepcopy(passing), copy.deepcopy(passing)]) as check:
                model, report = self.run_agent(replies, acceptance=suite, max_steps=8)
            self.assertEqual(check.call_count, 2)
            handoff = json.loads(model.requests[0][0]["content"])["frozen_acceptance"]
            self.assertEqual(handoff["uncovered_by_requirement"], {"R2": ["requirements.yaml#/children/1"]})
            self.assertNotIn("R1", handoff["uncovered_by_requirement"])
            obs = json.loads(model.requests[1][-1]["content"])["observations"][-1]["result"]
            self.assertEqual(obs["status"], "CONTRACT_AUDIT_REQUIRED")
            self.assertEqual(obs["contract_audit"]["uncovered_requirements"], ["R2"])
            self.assertEqual(obs["contract_audit"]["unchecked_ui_declarations"][0]["label"], "Export")
            self.assertTrue(obs["contract_audit"]["hygiene_warnings"])
            self.assertEqual((self.output / "frontend/src/App.tsx").read_text(encoding="utf-8"),
                             "export const clean = true;")
            self.assertEqual(report["status"], "PARTIAL_ACCEPTANCE_PASSED")

        with self.subTest("restores_verified_snapshot_if_audit_regresses_until_step_limit"):
            self.output = self.root / "app_restored"
            replies = [
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const good = 1;"},
                             {"tool": "verify"}]},
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const broken = 2;"},
                             {"tool": "verify"}]},
                {"actions": [{"tool": "read", "path": "frontend/src/App.tsx"}]},
            ]
            with patch("infrastructure.react_agent.runner.startup_check",
                       side_effect=[copy.deepcopy(passing), copy.deepcopy(failing)]):
                _, report = self.run_agent(replies, acceptance=suite, max_steps=3)
            self.assertTrue(report.get("restored_verified_snapshot"))
            self.assertEqual((self.output / "frontend/src/App.tsx").read_text(encoding="utf-8"),
                             "export const good = 1;")
            self.assertEqual(report["status"], "PARTIAL_ACCEPTANCE_PASSED")

        with self.subTest("restores_verified_application_after_model_error"):
            self.output = self.root / "app_transport_error"
            replies = [
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const good = 1;"},
                             {"tool": "verify"}]},
                {"actions": [{"tool": "write", "path": "frontend/src/App.tsx",
                              "content": "export const broken = 2;"}]},
                RuntimeError("model transport failed during audit"),
            ]
            with patch("infrastructure.react_agent.runner.startup_check", return_value=copy.deepcopy(passing)):
                with self.assertRaisesRegex(RuntimeError, "model transport failed"):
                    self.run_agent(replies, acceptance=suite, max_steps=8)
            report = json.loads((self.output / ".arc/react-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "FAILED")
            self.assertTrue(report["restored_verified_snapshot"])
            self.assertEqual((self.output / "frontend/src/App.tsx").read_text(encoding="utf-8"),
                             "export const good = 1;")

        stalled_dir = self.root / "stalled_acceptance"
        stalled_plan = {"cases": [{**plan["cases"][0], "title": title} for title in ("P1", "P2", "D1")]}
        p1, p2, d1 = compile_plan(self.input, stalled_dir, stalled_plan, require_coverage=False)["cases"]
        stalled_suite = BrowserSuite(stalled_dir, cli)

        def evidence(p1_status, p2_status, d1_status, *, duration=10000):
            passed = p1_status == p2_status == d1_status == "PASSED"
            return {"passed": passed, "build": True, "health": True, "page": True,
                    "acceptance": {"kind": "ACCEPTANCE_PASSED" if passed else "ASSERTION_FAILURE",
                                   "stats": {"duration": duration},
                                   "cases": [{**p1, "status": p1_status}, {**p2, "status": p2_status}, {**d1, "status": d1_status}],
                                   "requirements": {"R1": {"status": "PASSED" if passed else "FAILED"}}}}

        app_path = "frontend/src/App.tsx"
        baseline, fixed = "export const fixed = false;", "export const fixed = true;"
        verify_action = {"tool": "verify"}
        for regresses in (False, "isolated", "swapped", "incomplete", "timeout"):
            with self.subTest(stalled_shared_audit_regresses=regresses):
                self.output = self.root / f"app_stalled_{regresses}"
                replies = [
                    {"actions": [{"tool": "write", "path": app_path, "content": baseline}, verify_action]},
                    {"actions": [verify_action]},
                    {"actions": [{"tool": "write", "path": app_path, "content": fixed},
                                 {"tool": "write", "path": "scripts/oracle_probe.mjs", "content": "// probe"},
                                 verify_action]},
                ]
                baseline_res = evidence("PASSED", "PASSED", "FAILED")
                shared_bad = {"passed": False, "build": True, "health": True, "page": True,
                              "acceptance": {"kind": "ASSERTION_FAILURE", "cases": [
                                  {**p1, "status": "PASSED"},
                                  {**p2, "status": "FAILED", "plan_failure": {"step": {"number": 2}},
                                   "errors": [{"message": "Shared identity collision"}]},
                              ]}}
                candidate = evidence("FAILED" if regresses == "isolated" else "PASSED", "PASSED", "PASSED")
                shared_ok = evidence("PASSED", "PASSED", "PASSED")
                if regresses == "swapped":
                    shared_ok = evidence("FAILED", "PASSED", "PASSED")
                    shared_ok["acceptance"]["cases"][0]["plan_failure"] = {"step": {"number": 2}}
                elif regresses == "incomplete":
                    shared_ok["acceptance"]["cases"].pop(0)
                elif regresses == "timeout":
                    shared_ok = {"passed": False, "stage": "budget"}
                side_effects = [baseline_res, baseline_res, shared_bad, candidate]
                if regresses != "isolated":
                    side_effects.append(shared_ok)
                with (patch("infrastructure.react_agent.runner.AcceptanceSchedule.repair_limit", 1),
                      patch("infrastructure.react_agent.runner.startup_check", side_effect=side_effects) as check):
                    model, report = self.run_agent(replies, acceptance=stalled_suite, max_steps=6)
                self.assertTrue(check.call_args_list[1].kwargs["exhaustive"])
                self.assertIsNone(check.call_args_list[2].kwargs.get("selection"))
                self.assertFalse(hasattr(check.call_args_list[2].kwargs["acceptance"], "for_application"))
                obs = json.loads(model.requests[2][-1]["content"])["observations"][-1]["result"]
                self.assertEqual(obs["status"], "CONTRACT_AUDIT_REQUIRED")
                self.assertEqual([item["title"] for item in obs["contract_audit"]["deferred_cases"]], [d1["title"]])
                self.assertEqual([item["title"] for item in obs["contract_audit"]["shared_state_failures"]], [p2["title"]])
                outcome = report["contract_audit_outcome"]
                if regresses:
                    self.assertEqual(outcome["outcome"], "rolled_back")
                    self.assertTrue(report["restored_verified_snapshot"])
                    self.assertEqual(report["status"], "VERIFICATION_STALLED")
                    self.assertEqual(report["verification_stall"]["deferred_cases"], [d1["selection_tag"]])
                    self.assertEqual((self.output / app_path).read_text(encoding="utf-8"), baseline)
                else:
                    self.assertEqual(outcome["outcome"], "committed")
                    self.assertEqual(report["status"], "PARTIAL_ACCEPTANCE_PASSED")
                    self.assertNotIn("verification_stall", report)
                    self.assertEqual((self.output / app_path).read_text(encoding="utf-8"), fixed)
                for scratch in ("_arc_oracle_harness.mjs", "oracle_probe.mjs", "oracle-probe-report.json"):
                    self.assertFalse((self.output / "scripts" / scratch).exists())

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_oracle_harness_probes_api_and_browser(self):
        server = self.output / "backend/dist/server.js"
        server.parent.mkdir(parents=True)
        server.write_text("""\
const http = require('node:http');
const server = http.createServer((req, res) => {
  if (req.url === '/api/health') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({status: 'ok'}));
  } else if (req.url === '/') {
    res.setHeader('Content-Type', 'text/html');
    res.end('<html><body><h1>Oracle Ready</h1></body></html>');
  } else {
    res.writeHead(404).end();
  }
});
server.listen(Number(process.env.PORT), '127.0.0.1', () => {
  console.log(`Application listening at http://127.0.0.1:${server.address().port}`);
});
""", encoding="utf-8")
        cli = Path(os.environ["REACT_PLAYWRIGHT_CLI"]).resolve()
        write_oracle_harness(self.output, playwright_module=(cli.parents[2] / "playwright/index.mjs").as_uri(),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        (self.output / "scripts/oracle_probe.mjs").write_text("""\
import { runOracleProbe } from './_arc_oracle_harness.mjs';

await runOracleProbe(async ({ baseURL, api, withBrowser, check }) => {
  const response = await api('/api/health');
  check('R', 'health', response.ok && (await response.json()).status === 'ok');
  await withBrowser(async (page) => {
    await page.goto(baseURL + '/');
    check('R', 'heading', await page.getByRole('heading', { name: 'Oracle Ready' }).isVisible());
  });
});
""", encoding="utf-8")
        result = subprocess.run(["node", "scripts/oracle_probe.mjs"], cwd=self.output,
                                capture_output=True, text=True, check=True, timeout=90)
        for relative in (".arc/oracle-probe-report.json", "scripts/oracle-probe-report.json"):
            path = self.output / relative
            self.assertTrue(path.is_file(), result.stdout + result.stderr)
            report = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(report["passed"], 2, report)
            self.assertEqual(report["failed"], 0, report)

    def test_initialize_react_project_injects_plugin_idempotently_and_degrades_cleanly(self):
        from infrastructure.react_agent.runner import initialize_react_project
        from infrastructure.react_agent.tools import Workspace

        fresh = self.root / "fresh-app"
        created = initialize_react_project(fresh)
        self.assertIn("frontend/vite.config.ts", created)
        self.assertIn("frontend/record_fields.ts", created)
        vite_cfg = (fresh / "frontend/vite.config.ts").read_text(encoding="utf-8")
        self.assertEqual(vite_cfg.count("recordFields"), 2)
        custom = "// custom\n" + vite_cfg
        (fresh / "frontend/vite.config.ts").write_text(custom, encoding="utf-8")
        self.assertEqual(initialize_react_project(fresh), [])
        self.assertEqual((fresh / "frontend/vite.config.ts").read_text(encoding="utf-8"), custom)

        (fresh / "frontend/dist").mkdir(parents=True)
        (fresh / "frontend/dist/index.html").write_text("<html></html>", encoding="utf-8")
        (fresh / "backend/dist").mkdir(parents=True)
        (fresh / "backend/dist/server.js").write_text("console.log('ok');", encoding="utf-8")
        snap1 = Workspace(fresh, self.input).build_snapshot()
        self.assertIsNotNone(snap1)
        (fresh / "frontend/record_fields.ts").write_text(
            (fresh / "frontend/record_fields.ts").read_text(encoding="utf-8") + "\n// bump\n", encoding="utf-8")
        snap2 = Workspace(fresh, self.input).build_snapshot()
        self.assertIsNotNone(snap2)
        self.assertNotEqual(snap1[0], snap2[0])

        fallback = self.root / "missing-plugin-app"
        with patch("infrastructure.react_agent.runner.Path.is_file", return_value=False):
            # Restore templates check while hiding only record_fields.ts lookup
            pass
        original_is_file = Path.is_file
        def hide_plugin(path_self):
            if path_self.name == "record_fields.ts" and "react_agent" in str(path_self):
                return False
            return original_is_file(path_self)
        with patch.object(Path, "is_file", hide_plugin):
            degraded = initialize_react_project(fallback)
        self.assertIn("frontend/vite.config.ts", degraded)
        self.assertFalse((fallback / "frontend/record_fields.ts").exists())

    def test_record_fields_ts_protects_currency_units_routes_and_roles(self):
        node_modules = Path("E:/D-download/se/team-requirement-compiler-react/output/repair-yield-20261202/node_modules")
        ts_path = node_modules / "typescript"
        if not ts_path.is_dir():
            self.skipTest("Local TypeScript runtime not present")
        plugin_src = (Path(__file__).resolve().parents[1] / "infrastructure/react_agent/record_fields.ts").as_posix()
        probe = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require(%s);
const raw = fs.readFileSync(%s, "utf8");
const js = ts.transpileModule(raw, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText;
const mod = { exports: {} };
const fn = new Function("require", "module", "exports", js);
fn((id) => (id === "typescript" ? ts : {}), mod, mod.exports);
const { renderFields, recordFields } = mod.exports;

assert.ok(renderFields(`<p>{o.flight} · {o.date}</p>`)?.includes("<span>{o.flight}</span> · <span>{o.date}</span>"));
assert.ok(renderFields(`<div>{i.type} · {i.taxpayerId}</div>`)?.includes("<span>{i.type}</span> · <span>{i.taxpayerId}</span>"));
const mixed = renderFields(`<header><strong>{o.number}</strong> — {o.status}</header>`);
assert.ok(mixed?.includes("<strong>{o.number}</strong> — <span>{o.status}</span>"));

assert.equal(renderFields(`<p>Total ¥ {o.total} · {o.status}</p>`), `<p>Total ¥ {o.total} · <span>{o.status}</span></p>`);
assert.equal(renderFields(`<p>$ {o.total} · {o.status}</p>`), `<p>$ {o.total} · <span>{o.status}</span></p>`);
assert.equal(renderFields(`<p>CNY {o.total} · {o.status}</p>`), `<p>CNY {o.total} · <span>{o.status}</span></p>`);
assert.equal(renderFields(`<p>{o.name} · {o.weight} kg</p>`), `<p><span>{o.name}</span> · {o.weight} kg</p>`);
assert.equal(renderFields(`<p>{r.departure} – {r.arrival} · {r.status}</p>`), `<p>{r.departure} – {r.arrival} · <span>{r.status}</span></p>`);

for (const sample of [
  `<p>{o.weight} kg · {o.status}</p>`,
  `<p>{o.price} CNY · {o.status}</p>`,
  `<p>{o.count} votes · {o.status}</p>`,
  `<p>{order.fromStation} → {order.toStation} on {order.departureDate}</p>`,
  `<td><span>{o.trainNumber}</span> {o.fromStation} → {o.toStation} {o.departureDate}</td>`,
  `<div role="option">{r.city} · {r.code}</div>`,
  `<div role="button">{r.city} · {r.code}</div>`,
  `<h3>{r.title} · {r.date}</h3>`,
  `<th>{r.title} · {r.date}</th>`,
]) {
  const out = renderFields(sample);
  assert.equal(out, undefined, "Unexpected rewrite for: " + sample + " => " + out);
}

const ctripOrder = renderFields(`<p>{o.flight} · {o.date} · {o.origin} → {o.destination} · Total ¥{o.total}</p>`);
assert.ok(ctripOrder?.includes("<span>{o.flight}</span> · <span>{o.date}</span> · <span>{o.origin}</span> → <span>{o.destination}</span> · Total ¥{o.total}"));
assert.ok(recordFields.transform("<p>{a.x} · {a.y}</p>", "C:\\app\\frontend\\src\\App.tsx?t=123").code.includes("<span>{a.x}</span>"));
console.log("RECORD_FIELDS_AST_OK");
""" % (json.dumps(ts_path.as_posix()), json.dumps(plugin_src))
        res = subprocess.run(["node", "-e", probe], capture_output=True, text=True, check=True)
        self.assertIn("RECORD_FIELDS_AST_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
