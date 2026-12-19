"""Offline checks for task-independent test compilation and the public entrypoint."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from openai import APITimeoutError

import main
from infrastructure.react_agent.submission import compile_application, partition_contracts
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.test_plan import PLAN_INSTRUCTIONS
from infrastructure.react_agent.browser_tools import prepare_browser


class ReactSubmissionTests(unittest.TestCase):
    def test_mixed_batch_builds_one_index_and_only_reserves_valid_titles(self):
        from infrastructure.react_agent import test_plan
        from infrastructure.react_agent.submission import accept_cases
        raw, contracts = compile_requirements(self.input)
        source = "requirements.yaml#"
        def case(title, op):
            return {"requirement_id": "R", "title": title, "source": source, "steps": [
                {"op": "goto", "url": "/"}, {"op": op, "check": "visible", "target": {"text": "Hello"}}]}
        proposal = {"cases": [case("A", "bad"), case("A", "expect"), case("B", "expect"),
                              case("C", "bad"), case("B", "expect")]}
        original = json.dumps(proposal)
        plan = {"cases": [], "name_resolutions": {}}
        with patch.object(test_plan, "resolve_names", wraps=test_plan.resolve_names) as resolve:
            errors = accept_cases(raw, contracts, proposal, plan)
        self.assertEqual([c["title"] for c in plan["cases"]], ["A", "B"])
        self.assertEqual(len(errors), 3)
        self.assertIn("Case 1", errors[0])
        self.assertIn("Case 4", errors[1])
        self.assertEqual(json.dumps(proposal), original)
        self.assertEqual(resolve.call_count, 1)
        with self.assertRaisesRegex(ValueError, "Unknown browser-test operation"):
            test_plan.validate_plan(raw, contracts, proposal)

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
        (self.input / "requirements.yaml").write_text(
            'id: R\ndescription: Show Hello in "Report results"(role=region) with report links ranked by date.\n',
            encoding="utf-8")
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
        [collection] = implementation_contracts["ui_declarations"]
        self.assertEqual(collection["label"], "Report results")
        self.assertEqual(collection["destination_role"], "link")
        self.assertEqual(test_contracts["ui_declarations"], implementation_contracts["ui_declarations"])
        self.assertEqual(report["status"], "ACCEPTANCE_PASSED")
        self.assertTrue(report["behavior_verified"])
        self.assertGreaterEqual(report["elapsed_seconds"], report["test_generation"]["elapsed_seconds"])
        self.assertTrue((Path(report["evidence"]) / "tests/acceptance-manifest.json").is_file())
        self.assertEqual(json.loads((self.output / ".arc/react-submission.json").read_text(encoding="utf-8")), report)
        implementation = json.loads((self.output / ".arc/react-report.json").read_text(encoding="utf-8"))
        self.assertTrue(implementation["acceptance_source_hashes"])

    def test_collection_failure_keeps_its_error_and_allows_unverified_implementation(self):
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": False, "kind": "TEST_SUITE_ERROR"}):
            report = self.compile(checker=lambda *_: {"passed": True})
        self.assertEqual(report["collection"]["kind"], "TEST_SUITE_ERROR")
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")
        self.assertFalse(report["behavior_verified"])
        self.implementation.generate.assert_called()
        self.assertTrue((self.output / "package.json").exists())

    def test_invalid_plan_without_any_valid_cases_allows_unverified_implementation(self):
        self.tests.generate.return_value = ({"cases": []}, {})
        report = self.compile(checker=lambda *_: {"passed": True})
        self.implementation.generate.assert_called()
        self.assertEqual(report["collection"]["kind"], "NO_VALID_CASES")
        self.assertEqual(report["uncovered_scenarios"], ["requirements.yaml#"])
        self.assertFalse(report["behavior_verified"])

    def test_unexpected_compiler_error_is_retained_and_propagated(self):
        self.tests.generate.side_effect = RuntimeError("compiler failure")
        with self.assertRaisesRegex(RuntimeError, "compiler failure"):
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
            report = self.compile(checker=lambda *_: {"passed": True})
        self.assertEqual(self.tests.generate.call_count, 2)
        self.assertEqual(len(report["test_generation"]["attempts"]), 2)
        self.assertIn("validation_error", self.tests.generate.call_args.args[0][-1]["content"])
        self.assertTrue((Path(report["evidence"]) / "test-proposal-1.json").is_file())
        self.assertTrue((Path(report["evidence"]) / "test-proposal-2.json").is_file())
        self.implementation.generate.assert_called()

    def write_two_scenarios(self):
        requirement = {"id": "R", "description": "Show Hello", "scenarios": [
            {"name": title, "steps": [{"Given": "Home", "When": title, "Then": "Hello"}]}
            for title in ("First visit", "Return visit")]}
        (self.input / "requirements.yaml").write_text(json.dumps(requirement), encoding="utf-8")
        return [{**self.plan["cases"][0], "title": item["name"], "source": f"requirements.yaml#/scenarios/{index}"}
                for index, item in enumerate(requirement["scenarios"])]

    def test_retry_only_requests_missing_scenario_and_keeps_first_result(self):
        first, second = self.write_two_scenarios()
        self.tests.generate.side_effect = [({"cases": [first]}, {}), ({"cases": [second]}, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": {
                "passed": True, "requirements": {"R": {"status": "PASSED"}}}})
        self.assertEqual(self.tests.generate.call_count, 2)
        retry = self.tests.generate.call_args.args[0]
        self.assertEqual(len(retry), 2)
        self.assertEqual(json.loads(retry[-1]["content"])["missing_scenarios"], [second["source"]])
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([case["scenario_id"] for case in manifest["cases"]], [first["source"], second["source"]])
        self.assertTrue(report["behavior_verified"])

    def test_valid_prose_case_does_not_hide_rejected_sibling(self):
        (self.input / "requirements.yaml").write_text(
            "id: R\ndescription: Show Hello. On dismissal show Goodbye.\n", encoding="utf-8")
        first = self.plan["cases"][0]
        second = {**first, "title": "Dismiss", "steps": [first["steps"][0],
                  {"op": "click", "target": {"role": "button", "name": "Dismiss"}},
                  {"op": "expect", "target": {"text": "Goodbye"}, "check": "visible"}]}
        invalid = {**second, "steps": [first["steps"][0], {"op": "unsupported"}]}
        self.tests.generate.side_effect = [({"cases": [first, invalid]}, {}),
                                           ({"cases": [second, {**first, "title": "Unrequested"}]}, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True})
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([case["title"] for case in manifest["cases"]], ["R / Greeting", "R / Dismiss"])
        self.assertEqual(self.tests.generate.call_count, 2)
        self.assertEqual(report["test_generation"]["unrecovered_siblings"], [])
        self.assertLessEqual(self.tests.generate.call_args.args[1], 75)

    def test_failed_sibling_recovery_hands_off_source_without_generated_claims(self):
        (self.input / "requirements.yaml").write_text(
            "id: R\ndescription: Show Hello. On dismissal show Goodbye.\n", encoding="utf-8")
        first = self.plan["cases"][0]
        bad = {**first, "title": "Unsupported guess", "steps": [{"op": "unsupported"}]}
        self.tests.generate.side_effect = [({"cases": [first, bad]}, {}), ({"cases": [bad]}, {})]
        evidence = {"passed": True, "kind": "ACCEPTANCE_PASSED", "requirements": {"R": {"status": "PASSED"}}}
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": evidence})
        request = self.implementation.generate.call_args_list[0].args[0][0]["content"]
        self.assertNotIn("Unsupported guess", request)
        self.assertEqual(json.loads(request)["frozen_acceptance"]["partial_by_requirement"],
                         {"R": "requirements.yaml#"})
        self.assertEqual(report["uncovered_scenarios"], [])
        self.assertEqual(report["status"], "PARTIAL_ACCEPTANCE_PASSED")
        self.assertFalse(report["behavior_verified"])
        self.assertEqual(self.tests.generate.call_count, 2)

    def test_partial_retry_keeps_other_prose_outcome_from_rejected_batch(self):
        (self.input / "requirements.yaml").write_text(
            "id: R\ndescription: Show Hello. On dismissal show Goodbye.\n", encoding="utf-8")
        first = self.plan["cases"][0]
        second = {**first, "title": "Dismiss", "steps": [first["steps"][0],
                  {"op": "click", "target": {"role": "button", "name": "Dismiss"}},
                  {"op": "expect", "target": {"text": "Goodbye"}, "check": "visible"}]}
        bad = [{**case, "steps": [first["steps"][0], {"op": "unsupported"}]} for case in (first, second)]
        self.tests.generate.side_effect = [({"cases": bad}, {}), ({"cases": [first]}, {}),
                                           ({"cases": [second]}, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True})
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([case["title"] for case in manifest["cases"]], ["R / Greeting", "R / Dismiss"])
        self.assertEqual(self.tests.generate.call_count, 3)
        request = json.loads(self.tests.generate.call_args.args[0][-1]["content"])
        self.assertIn("Dismiss", request["instruction"])
        self.assertNotIn("Greeting", request["instruction"])

    def test_final_recovery_is_scoped_to_a_small_uncovered_remainder(self):
        first, second = self.write_two_scenarios()
        malformed = {**second, "steps": [second["steps"][0], {"op": "expect", "check": "visible"}]}
        self.tests.generate.side_effect = [({"cases": [first, malformed]}, {}), ({"cases": [malformed]}, {}),
                                           ({"cases": [second]}, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": {
                "passed": True, "requirements": {"R": {"status": "PASSED"}}}})
        self.assertEqual(self.tests.generate.call_count, 3)
        recovery = self.tests.generate.call_args
        self.assertLessEqual(recovery.args[1], 75)
        self.assertEqual(json.loads(recovery.args[0][-1]["content"])["missing_scenarios"], [second["source"]])
        self.assertTrue(report["test_generation"]["attempts"][-1]["recovery"])
        self.assertEqual(report["uncovered_scenarios"], [])
        self.assertTrue(report["behavior_verified"])

    def test_recovery_splits_large_remainders_across_batches(self):
        requirement = {"id": "R", "description": "Show Hello", "scenarios": [
            {"name": f"Visit {index}", "steps": [{"When": "Open", "Then": "Hello"}]}
            for index in range(16)
        ]}
        (self.input / "requirements.yaml").write_text(json.dumps(requirement), encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        scenario_ids = list(contracts["scenario_sources"])
        batches = [{**contracts, "scenario_sources": dict.fromkeys(chunk, "R")}
                   for chunk in (scenario_ids[:8], scenario_ids[8:])]
        calls = []

        def generate(messages, timeout, **kwargs):
            batch = json.loads(messages[0]["content"])
            extra = json.loads(messages[1]["content"]) if len(messages) > 1 else {}
            calls.append(extra)
            wanted = extra.get("missing_scenarios", list(batch["scenario_sources"]))
            if not extra:
                wanted = wanted[:1]
            elif extra["instruction"].startswith("Return cases only"):
                wanted = []
            else:
                self.assertLessEqual(timeout, 75)
                self.assertLessEqual(len(wanted), 4)
            return {"cases": [{**self.plan["cases"][0], "source": source, "title": source}
                              for source in wanted]}, {}

        self.tests.generate.side_effect = generate
        with (patch("infrastructure.react_agent.submission.partition_contracts", return_value=batches),
              patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True})):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": {
                "passed": True, "requirements": {"R": {"status": "PASSED"}}}})
        self.assertEqual(report["uncovered_scenarios"], [])
        self.assertEqual(len(calls), 8)
        self.assertEqual([bool(call) for call in calls[:4]], [False, True, False, True])
        self.assertEqual([len(call["missing_scenarios"]) for call in calls[4:]], [4, 3, 4, 3])
        self.assertTrue(report["behavior_verified"])

    def test_optional_recovery_timeout_preserves_later_batch(self):
        first, missing = self.write_two_scenarios()
        path = self.input / "requirements.yaml"
        requirement = json.loads(path.read_text(encoding="utf-8"))
        requirement["scenarios"].append({"name": "Later batch", "steps": [{"When": "Open", "Then": "Hello"}]})
        path.write_text(json.dumps(requirement), encoding="utf-8")
        later = {**first, "title": "Later batch", "source": "requirements.yaml#/scenarios/2"}
        self.tests.generate.side_effect = [
            ({"cases": [first]}, {}), ({"cases": []}, {}),
            ({"cases": [later]}, {}), APITimeoutError(request=Mock()),
        ]
        _, contracts = compile_requirements(self.input)
        sources = contracts["scenario_sources"]
        batches = [{**contracts, "scenario_sources": {case["source"]: sources[case["source"]] for case in cases}}
                   for cases in ((first, missing), (later,))]
        with (patch("infrastructure.react_agent.submission.partition_contracts", return_value=batches),
              patch("infrastructure.react_agent.submission.BrowserSuite.collect", return_value={"passed": True})):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": {
                "passed": True, "requirements": {"R": {"status": "PASSED"}}}})
        self.assertEqual(self.tests.generate.call_count, 4)
        self.assertEqual(report["uncovered_scenarios"], [missing["source"]])
        attempts = report["test_generation"]["attempts"]
        self.assertTrue(attempts[3]["recovery"])
        self.assertIn("transport_error", attempts[3])
        self.assertNotIn("stop_reason", report["test_generation"])
        self.assertFalse(report["behavior_verified"])

    def test_invalid_operation_leaves_partial_suite_without_claiming_full_verification(self):
        first, second = self.write_two_scenarios()
        second["steps"] = [second["steps"][0], {"op": "doubleClick"}]
        self.tests.generate.side_effect = [({"cases": [first, second]}, {}), ({"cases": [second]}, {}),
                                           ({"cases": [second]}, {})]
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": True}):
            report = self.compile(checker=lambda *_: {"passed": True, "acceptance": {
                "passed": True, "requirements": {"R": {"status": "PASSED"}}}})
        self.implementation.generate.assert_called()
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([case["scenario_id"] for case in manifest["cases"]], [first["source"]])
        self.assertEqual(manifest["uncovered_scenarios"], [second["source"]])
        self.assertEqual(report["uncovered_scenarios"], [second["source"]])
        self.assertEqual(report["status"], "PARTIAL_ACCEPTANCE_PASSED")
        self.assertFalse(report["behavior_verified"])
        error = report["test_generation"]["attempts"][0]["validation_error"]
        for detail in (second["source"], "step 2", "doubleClick"):
            self.assertIn(detail, error)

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

    def test_runnable_incomplete_output_is_handed_to_platform_with_truthful_status(self):
        self.output.mkdir()
        (self.output / "deploy.sh").touch()
        (self.output / "package.json").write_text("{}")
        for status in ("TIME_LIMIT", "VERIFICATION_STALLED"):
            report = {"status": status, "behavior_verified": False}
            with self.subTest(status=status), patch(
                    "infrastructure.react_agent.submission.compile_application", return_value=report):
                with self.assertRaises(SystemExit) as result:
                    main.main([str(self.input), "-o", str(self.output), "--engine", "react"])
            self.assertEqual(result.exception.code, 0)
            self.assertEqual(report, {"status": status, "behavior_verified": False})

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
            return {"cases": [{**self.plan["cases"][0], "requirement_id": rid, "source": source, "title": source}
                              for source, rid in batch["scenario_sources"].items()]}, {}
        self.tests.generate.side_effect = generate
        with patch("infrastructure.react_agent.submission.BrowserSuite.collect",
                   return_value={"passed": False, "kind": "TEST_SUITE_ERROR"}):
            report = self.compile(checker=lambda *_: {"passed": True})
        self.assertEqual(report["test_generation"]["batches"], 2)
        manifest = json.loads((Path(report["evidence"]) / "tests/acceptance-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual({case["requirement_id"] for case in manifest["cases"]}, {"R0", "R1", "R2"})


if __name__ == "__main__":
    unittest.main()
