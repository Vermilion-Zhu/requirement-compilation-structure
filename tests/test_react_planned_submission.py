"""Offline checks for task-independent test compilation and the public entrypoint."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import main
from infrastructure.react_agent.submission import compile_application, partition_contracts
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.planned.test_plan import PLAN_INSTRUCTIONS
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

    def test_plan_batches_records_a_validated_plan_and_verifies_per_batch(self):
        evidence = {"passed": True, "kind": "ACCEPTANCE_PASSED", "requirements": {"R": {"status": "PASSED"}}}
        plan_model = Mock()
        plan_model.generate.return_value = ({"batches": [{"id": "B1", "requirements": ["R"],
            "goal": "implement R"}]}, {"total_tokens": 3})
        checks = []
        with patch("infrastructure.react_agent.planned.submission.BrowserSuite.collect",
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
        with patch("infrastructure.react_agent.planned.submission.BrowserSuite.collect", return_value={"passed": True}):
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
        with patch("infrastructure.react_agent.planned.submission.BrowserSuite.collect", return_value={"passed": True}):
            report = self.compile(plan_batches=True, plan_model=Mock(), checker=lambda *_: {"passed": True})
        conflict, = report["test_generation"]["semantic_conflicts"]
        self.assertEqual(conflict["attempt"], 1)
        self.assertIn("contradicts", conflict["error"])
        self.assertEqual(self.tests.generate.call_count, 2)
