"""Regression cases for progress, dependency scheduling and partial acceptance."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from infrastructure.react_agent.batch_control import BatchControl
from infrastructure.react_agent.runner import run
from infrastructure.react_agent.planned.test_plan import FailureReview


VERIFY = {"tool": "verify"}
READ = {"tool": "list"}
EDIT = {"tool": "write", "path": "frontend/src/fix.ts", "content": "export {}"}
DEFER = {"tool": "defer_batch", "reason": "TEST_CONFLICT", "requirements": ["R1"],
         "evidence_steps": [1, 3], "summary": "Contradictory exact text."}


def verdict(**states):
    passed = all(states.values())
    cases = [{"title": rid + " / test", "file": "acceptance.spec.ts", "passed": ok,
              "status": "PASSED" if ok else "FAILED"} for rid, ok in states.items()]
    return {"passed": passed, "acceptance": {"passed": passed, "cases": cases,
        "kind": "ACCEPTANCE_PASSED" if passed else "ASSERTION_FAILURE",
        "requirements": {rid: {"status": case["status"]} for rid, case in zip(states, cases)}}}


class BatchRunnerControlTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.input.mkdir()
        (self.input / "requirements.yaml").write_text(
            "id: ROOT\nchildren:\n  - id: R1\n    description: First\n  - id: R2\n    description: Second\n")
        self.plan = {"batches": [{"id": "B" + i, "requirements": ["R" + i], "depends_on": [],
                                  "tests": ["R" + i + " / test"]} for i in ("1", "2")]}

    def execute(self, actions, results, **options):
        model = Mock(name="test")
        model.name, model.reasoning = "scripted", None
        model.generate.side_effect = [({"actions": [a] if a else []}, {}) for a in actions]
        checker = Mock(side_effect=results)
        report = run(self.input, self.root / "app", model=model, plan=self.plan, checker=checker,
                     max_steps=len(actions), install=False, **options)
        self.assertEqual(checker.call_count, len(results))
        self.assertEqual(json.loads((self.root / "app/.arc/react-report.json").read_text(encoding="utf8")), report)
        return report

    def test_empty_actions_defer_enable_independent_work_then_full_partial(self):
        r = self.execute([VERIFY, None, None, VERIFY, None, None],
                         [verdict(R1=False), verdict(R2=True), verdict(R1=False, R2=True)])
        self.assertEqual(r["status"], "PARTIAL")
        self.assertFalse(r["behavior_verified"])
        self.assertEqual([x["status"] for x in r["plan"]["batches"]], ["PARTIAL", "PASSED"])
        self.assertEqual(r["scheduling"]["duplicate_verifications_avoided"], 4)
        self.assertEqual(r["scheduling"]["deferred_batches"], ["B1"])
        self.assertEqual(r["scheduling"]["batch_coverage"], 1)
        self.assertEqual(r["final_cases"]["R1 / test"], "FAILED")
        self.assertEqual(r["transition_cache"]["requests"], 2)
        self.assertEqual(r["transition_cache"]["missing_usage"], 2)
        messages = json.loads((self.root / "app/.arc/react-session.json").read_text(encoding="utf8"))["messages"]
        self.assertEqual(json.loads(messages[2]["content"])["failed_check"]["step"], 1)
        self.assertEqual([x["batch"] for x in r["batch_events"] if x["event"] == "ENTER"], ["B1", "B2", "B1"])

    def test_valid_defer_recovery_unblocks_dependency(self):
        self.plan["batches"][1]["depends_on"] = ["B1"]
        r = self.execute([VERIFY, EDIT, VERIFY, DEFER, {**EDIT, "content": "export const ok = true"}, VERIFY, VERIFY],
                         [verdict(R1=False), verdict(R1=False), verdict(R1=True),
                          verdict(R2=True), verdict(R1=True, R2=True)])
        self.assertEqual(r["status"], "ACCEPTANCE_PASSED")
        self.assertEqual(r["scheduling"]["blocked_batches"], ["B2"])
        self.assertEqual(r["scheduling"]["recovered_batches"], ["B1"])
        self.assertEqual(r["batch_metrics"]["B1"]["steps"], 6)
        self.assertTrue(r["behavior_verified"])

    def test_no_defer_on_build_error_wrong_owner_or_stale_evidence(self):
        r = self.execute([VERIFY, DEFER, VERIFY, {**DEFER, "requirements": ["R2"]}, EDIT, DEFER],
                         [{"passed": False, "build": "compile error"}, verdict(R1=False)])
        self.assertEqual(sum(x["event"] == "DEFER_REJECTED" for x in r["batch_events"]), 3)
        self.assertEqual(r["plan"]["current_index"], 0)
        self.assertEqual(r["scheduling"]["deferred_batches"], [])

    def test_diagnostics_are_bounded_and_resume_never_promotes_deferred_batch(self):
        r = self.execute([VERIFY] + [READ] * 10, [verdict(R1=False)])
        events = {x["event"]: x["step"] for x in r["batch_events"]}
        self.assertEqual(events["STALL_WARNING"], 7)
        self.assertEqual(events["DEFER"], 11)
        self.assertEqual(r["scheduling"]["no_progress_steps"], 10)
        r = self.execute([VERIFY], [verdict(R2=False)], resume=True)
        self.assertEqual(r["plan"]["batches"][0]["status"], "DEFERRED")

    def test_recovery_is_bounded_and_full_check_runs_even_when_blocked(self):
        self.plan["batches"][1]["depends_on"] = ["B1"]
        r = self.execute([VERIFY, None, None] + [READ] * 6,
                         [verdict(R1=False), verdict(R1=False, R2=False)])
        self.assertEqual(r["status"], "PARTIAL")
        self.assertEqual(r["plan"]["batches"][1]["status"], "BLOCKED")
        self.assertEqual(r["scheduling"]["requirement_coverage"], .5)
        self.assertEqual(r["batch_checks"][-1]["stage"], "FULL")

    def test_unchanged_failed_full_suite_cannot_loop(self):
        r = self.execute([VERIFY, VERIFY, None, None], [verdict(R1=True), verdict(R2=True),
                         verdict(R1=False, R2=True)])
        self.assertEqual(r["status"], "PARTIAL")
        self.assertEqual(r["scheduling"]["duplicate_verifications_avoided"], 2)

    def test_new_full_failure_is_repairable_and_full_retry_does_not_repeat_subset(self):
        r = self.execute([VERIFY, VERIFY, EDIT, VERIFY], [verdict(R1=True), verdict(R2=True),
                         verdict(R1=False, R2=True), verdict(R1=True, R2=True)])
        self.assertEqual(r["status"], "ACCEPTANCE_PASSED")
        self.assertEqual([x["stage"] for x in r["batch_checks"]], ["BATCH", "BATCH", "FULL", "FULL"])


class SchedulingTests(unittest.TestCase):
    def test_review_budget_scales_with_original_scenarios(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "test-plan.json").write_text('{"cases":[]}')
            for n, limit in [(33, 2), (35, 2), (142, 6), (250, 8)]:
                contracts = {"contracts": [{"id": "R", "scenarios": [{}] * n}], "ui_declarations": []}
                self.assertEqual(FailureReview(None, Path(tmp), contracts).limit, limit)

    def test_dependency_needs_fresh_unique_pass_evidence_and_progress_expires(self):
        edge = {"provider_batch": "B1", "consumer_batch": "B2", "case": {"title": "R1 / test"},
                "last_evidence": {"status": "PASSED", "application_sha256": "current"}}
        batches = [{"id": "B1", "status": "IN_PROGRESS"},
                   {"id": "B2", "status": "PENDING", "depends_on": ["B1"]}]
        c = BatchControl({"plan": {"current_index": 0, "batches": batches}, "obligations": [edge]})
        c.enter(0)
        self.assertEqual(c.advance(1, "current", "NO_PROGRESS"), 1)
        self.assertEqual(c._ready(batches[1], "stale"), ["B1"])
        edge["case"] = None
        self.assertEqual(c._ready(batches[1], "current"), ["B1"])
        c.last_progress = 10
        self.assertTrue(c.can_extend(30))
        self.assertFalse(c.can_extend(31))
