"""Offline checks for task-independent test compilation and the public entrypoint."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import main
from infrastructure.react_agent.submission import compile_application, partition_contracts
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.test_plan import PLAN_INSTRUCTIONS
from infrastructure.react_agent.browser_tools import prepare_browser


class ReactSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.input = self.root / "requirements"
        self.input.mkdir()
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Show Hello\n", encoding="utf-8")
        self.output = self.root / "application"
        self.cli = self.root / "node_modules/@playwright/test/cli.js"
        self.cli.parent.mkdir(parents=True)
        self.cli.write_text("", encoding="utf-8")
        self.plan = {"cases": [{"requirement_id": "R", "title": "Greeting", "source": "requirements.yaml#/description",
            "steps": [{"op": "goto", "url": "/"},
                      {"op": "expect", "target": {"text": "Hello"}, "check": "visible"}]}]}
        self.tests = Mock()
        self.tests.name, self.tests.reasoning = "scripted-tests", "none"
        self.tests.generate.return_value = (self.plan, {"total_tokens": 15})
        self.implementation = Mock()
        self.implementation.name, self.implementation.reasoning = "scripted-implementation", "none"
        self.implementation.generate.return_value = ({"actions": [{"tool": "verify"}]}, {"total_tokens": 10})

    def compile(self, **options):
        return compile_application(self.input, self.output, playwright_cli=self.cli,
            test_model=self.tests, implementation_model=self.implementation, install=False, **options)

    def test_source_only_test_generation_precedes_application_and_records_total_time(self):
        evidence = {"passed": True, "kind": "ACCEPTANCE_PASSED", "requirements": {"R": {"status": "PASSED"}}}
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": True, "kind": "COLLECTION_PASSED"}):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": evidence})
        request = self.tests.generate.call_args
        self.assertEqual(request.kwargs["instructions"], PLAN_INSTRUCTIONS)
        self.assertNotIn("application_root", json.loads(request.args[0][0]["content"]))
        test_contracts = json.loads(request.args[0][0]["content"])
        implementation_contracts = json.loads(
            self.implementation.generate.call_args.args[0][0]["content"])["requirement_contracts"]
        self.assertIn("workflow_controls", test_contracts["website_defaults"])
        self.assertEqual(test_contracts["website_defaults"], implementation_contracts["website_defaults"])
        self.assertEqual(report["status"], "ACCEPTANCE_PASSED")
        self.assertTrue(report["behavior_verified"])
        self.assertGreaterEqual(report["elapsed_seconds"], report["test_generation"]["elapsed_seconds"])
        self.assertTrue((Path(report["evidence"]) / "tests/acceptance-manifest.json").is_file())
        self.assertEqual(json.loads((self.output / ".arc/react-submission.json").read_text(encoding="utf-8")), report)
        implementation = json.loads((self.output / ".arc/react-report.json").read_text(encoding="utf-8"))
        self.assertTrue(implementation["acceptance_source_hashes"])

    def test_plan_batches_records_a_validated_plan_and_verifies_per_batch(self):
        evidence = {"passed": True, "kind": "ACCEPTANCE_PASSED", "requirements": {"R": {"status": "PASSED"}}}
        plan_model = Mock()
        plan_model.generate.return_value = ({"batches": [{"id": "B1", "requirements": ["R"],
            "goal": "implement R"}]}, {"total_tokens": 3})
        checks = []
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": True, "kind": "COLLECTION_PASSED"}):
            report = self.compile(plan_batches=True, plan_model=plan_model,
                checker=lambda *_: (checks.append(1) or {"passed": True, "acceptance": evidence}))
        self.assertEqual(report["plan"]["source"], "model")
        self.assertEqual(report["plan"]["batches"][0]["id"], "B1")
        self.assertEqual(len(checks), 2)
        saved = json.loads((self.output / ".arc/implementation-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["batches"][0]["tests"], ["R / Greeting"])
        self.assertEqual(report["status"], "ACCEPTANCE_PASSED")

    def test_repeated_failure_reviews_only_the_frozen_case_and_cannot_override_failure(self):
        verify = ({"actions": [{"tool": "verify"}]}, {})
        self.implementation.generate.side_effect = [verify,
            ({"actions": [{"tool": "write", "path": "frontend/src/change.ts", "content": "export {}"}]}, {}),
            verify, verify]
        self.tests.generate.side_effect = [(self.plan, {}), ({"verdict": "TEST_CONFLICT",
            "quote": "Show Hello", "reason": "Check the greeting."}, {"total_tokens": 9})]
        planner = Mock()
        planner.generate.return_value = ({"batches": [{"id": "B1", "requirements": ["R"]}]}, {})
        def checker(*_):
            return {"passed": False, "acceptance": {"kind": "ASSERTION_FAILURE",
                "cases": [{"title": "R / Greeting", "status": "FAILED", "passed": False}]}}
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(plan_batches=True, plan_model=planner, checker=checker, max_steps=4)
        self.assertEqual(report["status"], "STEP_LIMIT")
        self.assertFalse(report["behavior_verified"])
        self.assertEqual(self.tests.generate.call_count, 2)
        request = self.tests.generate.call_args
        self.assertEqual(set(json.loads(request.args[0][0]["content"])), {"case", "contract", "declarations"})
        self.assertLessEqual(request.args[1], 45)
        result = json.loads((self.output / ".arc/react-report.json").read_text(encoding="utf-8"))
        self.assertEqual(result["test_reviews"][0]["usage"]["total_tokens"], 9)
        self.assertNotIn("test_review", result["batch_checks"][0]["result"])
        self.assertEqual(result["batch_checks"][1]["result"]["test_review"]["verdict"], "TEST_CONFLICT")
        self.assertEqual(len(result["batch_checks"]), 2)
        self.assertEqual(result["scheduling"]["duplicate_verifications_avoided"], 1)

    def test_exact_text_conflict_retries_before_freeze_and_records_reason(self):
        bad = json.loads(json.dumps(self.plan))
        bad["cases"][0]["steps"][-1].update(check="contains_text", value="Goodbye")
        self.tests.generate.side_effect = [(bad, {}), (self.plan, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True})
        conflict, = report["test_generation"]["semantic_conflicts"]
        self.assertEqual(conflict["attempt"], 1)
        self.assertIn("contradicts", conflict["error"])
        self.assertEqual(self.tests.generate.call_count, 2)

    def test_collection_failure_prevents_application_generation(self):
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": False, "kind": "TEST_SUITE_ERROR"}):
            report = self.compile()
        self.assertEqual(report["status"], "TEST_SUITE_ERROR")
        self.implementation.generate.assert_not_called()
        self.assertFalse((self.output / "package.json").exists())

    def test_invalid_plan_or_transport_failure_is_retained_without_implementation(self):
        for failure in ("invalid plan", "transport"):
            with self.subTest(failure=failure):
                if failure == "invalid plan":
                    self.tests.generate.return_value = ({"cases": []}, {})
                else:
                    self.tests.generate.side_effect = RuntimeError("provider unavailable")
                with self.assertRaises((ValueError, RuntimeError)):
                    self.compile()
                self.implementation.generate.assert_not_called()
                report = json.loads((self.output / ".arc/react-submission.json").read_text(encoding="utf-8"))
                self.assertEqual(report["status"], "FAILED")
                self.assertFalse(report["behavior_verified"])

    def test_test_generation_exhausts_shared_deadline_before_implementation(self):
        clock = [0]
        def generate(*args, **kwargs):
            clock[0] = 2
            return self.plan, {}
        self.tests.generate.side_effect = generate
        with patch("infrastructure.react_agent.submission.monotonic", side_effect=lambda: clock[0]):
            report = self.compile(time_budget=1)
        self.assertEqual(report["status"], "TIME_LIMIT")
        self.implementation.generate.assert_not_called()

    def test_invalid_proposal_is_retained_and_receives_one_bounded_source_only_correction(self):
        self.tests.generate.side_effect = [({"cases": []}, {}), (self.plan, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": False, "kind": "TEST_SUITE_ERROR"}):
            report = self.compile()
        self.assertEqual(self.tests.generate.call_count, 2)
        self.assertEqual(len(report["test_generation"]["attempts"]), 2)
        self.assertIn("validation_error", self.tests.generate.call_args.args[0][-1]["content"])
        self.assertTrue((Path(report["evidence"]) / "test-proposal-1.json").is_file())
        self.assertTrue((Path(report["evidence"]) / "test-proposal-2.json").is_file())
        self.implementation.generate.assert_not_called()

    def test_public_entrypoint_selects_experiment_and_preserves_default_engine(self):
        args = [str(self.input), "-o", str(self.output)]
        self.assertEqual(main.parse_args(args).engine, "staged")
        with patch.dict("os.environ", {"REACT_PLAYWRIGHT_CLI": str(self.cli)}), patch(
                "infrastructure.react_agent.submission.compile_application",
                return_value={"status": "ACCEPTANCE_PASSED"}) as compile_mock:
            with self.assertRaises(SystemExit) as result:
                main.main([*args, "--engine", "react"])
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(compile_mock.call_args.args, (self.input, self.output))

    def test_release_manifest_selects_engine_for_the_platforms_fixed_invocation(self):
        release = self.root / "agent-release.json"
        release.write_text(json.dumps({"engine": "react"}), encoding="utf-8")
        with patch.object(main, "__file__", str(self.root / "main.py")):
            args = main.parse_args([str(self.input), "-o", str(self.output)])
        self.assertEqual(args.engine, "react")

    def test_runnable_timeout_output_is_handed_to_platform_with_truthful_status(self):
        self.output.mkdir()
        (self.output / "deploy.sh").touch()
        (self.output / "package.json").write_text("{}")
        report = {"status": "TIME_LIMIT"}
        with patch("infrastructure.react_agent.submission.compile_application", return_value=report):
            with self.assertRaises(SystemExit) as result:
                main.main([str(self.input), "-o", str(self.output), "--engine", "react"])
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(report["status"], "TIME_LIMIT")

    def test_runnable_output_is_preserved_after_compiler_error(self):
        self.output.mkdir()
        (self.output / "deploy.sh").touch()
        (self.output / "package.json").write_text("{}")
        with patch("infrastructure.react_agent.submission.compile_application", side_effect=RuntimeError("check failed")):
            with self.assertRaises(SystemExit) as result:
                main.main([str(self.input), "-o", str(self.output), "--engine", "react"])
        self.assertEqual(result.exception.code, 0)

    def test_missing_application_keeps_platform_handoff_failed(self):
        for error in (None, RuntimeError("generation failed")):
            with self.subTest(error=error), patch(
                    "infrastructure.react_agent.submission.compile_application",
                    return_value={"status": "TIME_LIMIT"}, side_effect=error):
                with self.assertRaises(SystemExit) as result:
                    main.main([str(self.input), "-o", str(self.output), "--engine", "react"])
            self.assertEqual(result.exception.code, 1)

    def test_browser_bootstrap_prepares_a_runner_outside_application_without_credentials(self):
        directory = self.root / "browser-tools"
        cli = directory / "node_modules/@playwright/test/cli.js"
        def install(*args, **kwargs):
            cli.parent.mkdir(parents=True)
            cli.write_text("", encoding="utf-8")
            self.assertEqual(kwargs["env"]["DEEPSEEK_API_KEY"], "")
            self.assertIn("@playwright/test@1.55.0", args[0])
            return {"returncode": 0, "output": "prepared"}
        with patch("infrastructure.react_agent.browser_tools.capture_process", side_effect=install):
            prepared, channel = prepare_browser(directory, 10, channel="chrome")
        self.assertEqual(prepared, cli)
        self.assertEqual(channel, "chrome")
        self.assertFalse(self.output.exists())

    def test_large_test_compilation_batches_preserve_sources_and_cover_every_requirement(self):
        source = {"id": "ROOT", "description": "Shared original constraints", "children": [
            {"id": f"R{i}", "description": "Show Hello", "scenarios": [
                {"name": f"Case {j}", "steps": [{"Given": "Home", "When": "Open", "Then": "Hello"}]}
                for j in range(6)]} for i in range(3)]}
        (self.input / "requirements.yaml").write_text(json.dumps(source), encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        batches = partition_contracts(contracts)
        self.assertEqual([batch["implementation_ids"] for batch in batches], [["R0", "R1"], ["R2"]])
        self.assertTrue(all(batch["contracts"][0]["id"] == "ROOT" for batch in batches))
        self.assertTrue(all(batch["contracts"] == contracts["contracts"] for batch in batches))
        self.assertTrue(all(batch["ui_declarations"] == contracts["ui_declarations"] for batch in batches))
        def generate(messages, *args, **kwargs):
            batch = json.loads(messages[0]["content"])
            owners = {item["id"]: item["source"] for item in batch["contracts"]}
            return {"cases": [{**self.plan["cases"][0], "requirement_id": rid, "source": owners[rid]}
                              for rid in batch["implementation_ids"]]}, {}
        self.tests.generate.side_effect = generate
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": False, "kind": "TEST_SUITE_ERROR"}):
            report = self.compile()
        self.assertEqual(report["test_generation"]["batches"], 2)
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual({case["requirement_id"] for case in manifest["cases"]}, {"R0", "R1", "R2"})


if __name__ == "__main__":
    unittest.main()
