"""Offline contracts for experimental implementation planning and batch verification."""

import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from infrastructure.react_agent.obligations import regression_cases, requirement_references
from infrastructure.react_agent.planning import batch_contract_context, fallback_plan, plan_implementation, validate_plan
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.planned.runner import _transition_cache, run
from infrastructure.react_agent.tools import Workspace
from infrastructure.react_agent.planned.verification import BrowserSuite


def requirements_yaml(count=3, scenario_limit=False, with_reference=False):
    lines = ["id: ROOT", "name: Root", "children:"]
    for index in range(1, count + 1):
        lines.extend([f"  - id: R{index}", f"    name: Requirement {index}",
            f"    description: Implement feature {index}"])
        if scenario_limit:
            lines.extend(["    scenarios:", f"      - id: S{index}", "        steps:",
                f"          - id: STEP{index}", "            When: do it", "            Then: done"])
            if with_reference and index == 2:
                lines.extend(["            Given: a record created by the first flow",
                              "            references:", r"              - \ref[requirement](R1)",
                              r"              - \ref[image](IMG-1)"])
    return "\n".join(lines) + "\n"


class ScriptedModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def generate(self, messages, timeout, instructions=None):
        self.requests.append(copy.deepcopy(messages))
        reply = next(self.replies)
        return reply, {"total_tokens": 7, "prompt_tokens": 6, "prompt_cache_hit_tokens": 4}


class PlanningTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.input = self.root / "input"
        self.input.mkdir()
        self.output = self.root / "application"

    def contracts(self, count=3):
        (self.input / "requirements.yaml").write_text(requirements_yaml(count), encoding="utf-8")
        return compile_requirements(self.input)[1]

    def manifest(self, *titles):
        return {"cases": [{"requirement_id": title.split(" ")[0], "title": title} for title in titles]}

    def test_fallback_plan_covers_every_requirement_in_dependency_order(self):
        contracts = self.contracts(3)
        plan = fallback_plan(contracts, scenario_limit=1)
        self.assertEqual([batch["requirements"] for batch in plan["batches"]],
            [["R1"], ["R2"], ["R3"]])
        self.assertEqual(plan["batches"][1]["depends_on"], [plan["batches"][0]["id"]])

    def test_frozen_cases_are_mapped_to_their_requirement_batch(self):
        contracts = self.contracts(2)
        manifest = self.manifest("R1 alpha", "R1 beta", "R2 gamma")
        plan = fallback_plan(contracts, manifest, scenario_limit=1)
        self.assertEqual(plan["batches"][0]["tests"], ["R1 alpha", "R1 beta"])
        self.assertEqual(plan["batches"][1]["tests"], ["R2 gamma"])

    def test_plan_rejects_missing_duplicate_and_cyclic_requirements(self):
        contracts = self.contracts(2)
        base = {"batches": [{"id": "B1", "requirements": ["R1"], "depends_on": []}]}
        with self.assertRaisesRegex(ValueError, "missing implementation ids"):
            validate_plan(base, contracts)
        with self.assertRaisesRegex(ValueError, "more than once"):
            validate_plan({"batches": [{"id": "B1", "requirements": ["R1"]},
                {"id": "B2", "requirements": ["R1", "R2"]}]}, contracts)
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_plan({"batches": [
                {"id": "B1", "requirements": ["R1"], "depends_on": ["B2"]},
                {"id": "B2", "requirements": ["R2"], "depends_on": ["B1"]}]}, contracts)

    def test_batch_context_keeps_current_batch_and_summarizes_other_requirements(self):
        contracts = self.contracts(3)
        plan = fallback_plan(contracts, scenario_limit=1)
        context = batch_contract_context(contracts, plan, plan["batches"][1])
        included = {item["id"] for item in context["contracts"]}
        self.assertIn("ROOT", included)
        self.assertIn("R2", included)
        self.assertNotIn("R1", included)
        self.assertEqual(context["ui_declarations"], contracts["ui_declarations"])
        self.assertEqual(context["website_defaults"], contracts["website_defaults"])
        other = {item["id"]: item for item in context["other_requirements"]}
        self.assertIn("R1", other)
        self.assertNotIn("R2", other)
        self.assertLessEqual(len(other["R1"]["summary"]), 201)

    def test_model_plan_is_validated_and_falls_back_on_rejection(self):
        contracts = self.contracts(2)
        model = Mock()
        model.generate.return_value = ({"batches": [
            {"id": "B1", "requirements": ["R1"]},
            {"id": "B2", "requirements": ["R2"], "depends_on": ["B1"]}]}, {"total_tokens": 5})
        plan, meta = plan_implementation(contracts, {"cases": [
            {"requirement_id": "R1", "title": "R1 / first"},
            {"requirement_id": "R2", "title": "R2 / second"}]}, model=model)
        self.assertEqual(plan["source"], "model")
        self.assertEqual(meta["attempts"][0]["status"], "VALIDATED")
        bad = Mock()
        bad.generate.return_value = ({"batches": [{"id": "B1", "requirements": ["missing"]}]}, {})
        fallback, meta = plan_implementation(contracts, None, model=bad)
        self.assertEqual(fallback["source"], "fallback")
        self.assertTrue(fallback["warnings"])


def obligation_fixture(input_dir):
    (input_dir / "requirements.yaml").write_text(
        requirements_yaml(2, scenario_limit=True, with_reference=True), encoding="utf-8")
    _, contracts = compile_requirements(input_dir)
    reference, = requirement_references(contracts).values()
    manifest = {"cases": [{"requirement_id": ref["id"], "title": ref["id"] + " / workflow",
                          "source": ref["source"] + "/scenarios/0", "file": "acceptance.spec.ts"}
                         for ref in contracts["contracts"] if ref["id"] in contracts["implementation_ids"]]}
    proposal = {"batches": [{"id": "consumer", "requirements": ["R2"]},
                            {"id": "provider", "requirements": ["R1"]}],
                "obligations": [{"id": reference["id"], "behavior": "A saved record can be reopened.",
                                 "case": "R1 / workflow"}]}
    return contracts, manifest, proposal, reference


class ObligationPlanningTests(unittest.TestCase):
    def test_planning_uses_explicit_source_and_orders_provider_before_consumer(self):
        with TemporaryDirectory() as tmp:
            contracts, manifest, proposal, reference = obligation_fixture(Path(tmp))
        model = ScriptedModel([proposal])
        plan, meta = plan_implementation(contracts, manifest, model=model)
        self.assertEqual(meta["attempts"][0]["status"], "VALIDATED")
        request = json.loads(model.requests[0][0]["content"])
        self.assertEqual(request["requirement_references"], [reference])
        self.assertEqual(request["test_inventory"][0]["source"], manifest["cases"][0]["source"])
        provider, consumer = plan["batches"]
        self.assertEqual(provider["id"], "provider")
        self.assertEqual(consumer["depends_on"], ["provider"])
        handoff, = plan["obligations"]
        self.assertEqual(handoff["consumer_source"], "requirements.yaml#/children/1/scenarios/0/steps/0")
        self.assertEqual(handoff["case"]["title"], "R1 / workflow")

    def test_fallback_and_ambiguous_case_keep_source_without_claiming_evidence(self):
        with TemporaryDirectory() as tmp:
            contracts, manifest, proposal, reference = obligation_fixture(Path(tmp))
        fallback = fallback_plan(contracts, manifest, scenario_limit=1)["obligations"][0]
        self.assertEqual(fallback["id"], reference["id"])
        self.assertIsNone(fallback["behavior"])
        self.assertEqual(fallback["binding"], "single_scenario")
        self.assertEqual(fallback["case"]["title"], "R1 / workflow")

        manifest["cases"][0]["source"] = reference["provider_source"]
        plan = validate_plan(proposal, contracts, manifest)
        self.assertIsNone(plan["obligations"][0]["case"])
        self.assertTrue(plan["warnings"])
        proposal["obligations"][0]["case"] = "R2 / workflow"
        self.assertIsNone(validate_plan(proposal, contracts, manifest)["obligations"][0]["case"])
        proposal["obligations"][0]["id"] = "invented"
        with self.assertRaisesRegex(ValueError, "original requirement references"):
            validate_plan(proposal, contracts, manifest)

    def test_branch_hint_matches_only_the_unique_frozen_scenario(self):
        with TemporaryDirectory() as tmp:
            contracts, manifest, proposal, ref = obligation_fixture(Path(tmp))
        provider = next(c for c in contracts["contracts"] if c["id"] == "R1")
        provider["scenarios"].append({"id": "draft"})
        second = dict(manifest["cases"][0], title="R1 / draft", source=ref["provider_source"] + "/scenarios/1/steps/0")
        manifest["cases"].append(second)
        item = proposal["obligations"][0]
        item["case"] = None
        self.assertEqual(validate_plan(proposal, contracts, manifest)["obligations"][0]["binding"], "ambiguous_scenario")
        item["provider_scenario"] = "draft"
        handoff = validate_plan(proposal, contracts, manifest)["obligations"][0]
        self.assertEqual(handoff["case"]["title"], "R1 / draft")
        self.assertEqual(handoff["binding"], "scenario")
        item["case"] = "R1 / workflow"
        self.assertIsNone(validate_plan(proposal, contracts, manifest)["obligations"][0]["case"])

    def test_regression_limit_deduplicates_and_prefers_failed_or_unverified_cases(self):
        records = [{"case": {"title": title}, "last_evidence": evidence} for title, evidence in [
            ("stale", {"status": "PASSED", "application_sha256": "older"}),
            ("fresh", {"status": "PASSED", "application_sha256": "current"}),
            ("new", None), ("new", None), ("failed", {"status": "FAILED"})]]
        self.assertEqual(regression_cases(records, "current"), (["failed", "new"], ["stale"]))


class BatchRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.input = self.root / "input"
        self.input.mkdir()
        (self.input / "requirements.yaml").write_text(requirements_yaml(3), encoding="utf-8")
        self.output = self.root / "application"
        self.contracts = compile_requirements(self.input)[1]
        self.plan = fallback_plan(self.contracts, scenario_limit=1)

    def test_each_batch_verification_advances_before_the_final_full_check(self):
        model = ScriptedModel([{"actions": [{"tool": "verify"}]}] * 3)
        checks = []
        def checker(output, remaining):
            checks.append(remaining)
            return {"passed": True}
        report = run(self.input, self.output, model=model, install=False,
            plan=self.plan, checker=checker)
        self.assertEqual(report["status"], "BUILD_AND_STARTUP_PASSED")
        self.assertEqual(len(checks), 4)
        self.assertEqual([batch["status"] for batch in report["plan"]["batches"]],
            ["PASSED", "PASSED", "PASSED"])
        payloads = [json.loads(request[-1]["content"]) for request in model.requests]
        self.assertTrue(any("batch_transition" in payload for payload in payloads))
        initial = json.loads(model.requests[0][0]["content"])["requirement_contracts"]
        self.assertEqual({item["id"] for item in initial["contracts"]}, {"ROOT", "R1"})
        self.assertEqual({item["id"] for item in initial["other_requirements"]}, {"R2", "R3"})
        for earlier, later in zip(model.requests, model.requests[1:]):
            self.assertEqual(earlier, later[:len(earlier)])
        for payload, rid in zip(payloads[1:], ["R2", "R3"]):
            transition = payload["batch_transition"]
            self.assertEqual(transition["current_batch"]["requirements"], [rid])
            self.assertEqual([item["id"] for item in transition["additional_contracts"]], [rid])
            self.assertNotIn("ui_declarations", transition)
        self.assertEqual(report["batch_metrics"]["B2"]["first_request_usage"]["total_tokens"], 7)
        self.assertEqual(report["batch_metrics"]["B2"]["first_request_usage"]["cached_tokens"], 4)
        self.assertEqual(report["transition_cache"], {"requests": 2, "missing_usage": 0, "zero_hits": 0,
            "prompt_tokens": 12, "cached_tokens": 8, "uncached_tokens": 4, "hit_rate": 2 / 3})

    def test_transition_cache_separates_missing_usage_from_real_misses(self):
        metrics = {key: {"after_transition": True, "first_request_usage": usage} for key, usage in [
            ("B2", {"prompt_tokens": 20}), ("B3", {"prompt_tokens": 12, "cached_tokens": 0}),
            ("B4", {"prompt_tokens": 8, "cached_tokens": 5})]}
        summary = _transition_cache(metrics)
        self.assertEqual(summary["missing_usage"], 1)
        self.assertEqual(summary["zero_hits"], 1)
        self.assertEqual(summary["hit_rate"], 0.25)

    def test_batch_failure_does_not_advance(self):
        model = ScriptedModel([{"actions": [{"tool": "verify"}]}])
        report = run(self.input, self.output, model=model, install=False,
            plan=self.plan, checker=lambda *_: {"passed": False},
            max_steps=1)
        self.assertEqual(report["status"], "STEP_LIMIT")
        self.assertEqual(report["plan"]["current_index"], 0)
        self.assertEqual(report["plan"]["batches"][0]["status"], "IN_PROGRESS")

    def run_obligation_plan(self, replies, outcomes):
        contracts, manifest, proposal, _ = obligation_fixture(self.input)
        plan = validate_plan(proposal, contracts, manifest)
        acceptance = Mock(manifest=manifest, hashes={}, cli=None)
        model = ScriptedModel(replies)
        results = iter(outcomes)
        checks = []

        def check(output, timeout, *, acceptance, cases=None, run_all_cases=False, build_cache=None):
            self.assertIsInstance(build_cache, Workspace)
            checks.append((cases, run_all_cases))
            states = next(results)
            observed = [{"title": title, "file": "acceptance.spec.ts", "status": status,
                         "passed": status == "PASSED"} for title, status in states.items()]
            passed = all(case["passed"] for case in observed)
            return {"passed": passed, "acceptance": {"passed": passed, "cases": observed,
                "requirements": {title.split()[0]: {"status": status} for title, status in states.items()}}}

        with patch("infrastructure.react_agent.planned.runner.startup_check", side_effect=check):
            report = run(self.input, self.output, model=model, install=False, plan=plan,
                         acceptance=acceptance, max_steps=len(replies))
        return report, model, checks

    def test_obligation_handoff_checks_changed_app_and_blocks_on_prior_regression(self):
        verify = {"actions": [{"tool": "verify"}]}
        create = {"actions": [{"tool": "run", "argv": [sys.executable, "-c",
            "from pathlib import Path; Path('frontend/src/shared.ts').write_text('export {}')"]}]}
        report, model, checks = self.run_obligation_plan([verify, create, verify], [
            {"R1 / workflow": "PASSED"}, {"R2 / workflow": "PASSED", "R1 / workflow": "FAILED"}])
        self.assertEqual(checks, [(["R1 / workflow"], False), (["R2 / workflow", "R1 / workflow"], True)])
        first = json.loads(model.requests[0][0]["content"])
        second = json.loads(model.requests[1][-1]["content"])["batch_transition"]
        self.assertEqual(first["incoming_obligations"], [])
        received, = second["incoming_obligations"]
        self.assertEqual(received["last_evidence"]["status"], "PASSED")
        self.assertNotIn("obligations", first["implementation_plan"])
        self.assertEqual(report["plan"]["batches"][1]["status"], "IN_PROGRESS")
        self.assertEqual(report["regression_only_failures"], 1)
        regression, = report["checks"]["obligation_regressions"]
        self.assertEqual(regression["provider_requirement"], "R1")
        self.assertEqual(report["obligations"][0]["last_evidence"]["status"], "FAILED")
        self.assertNotEqual(report["batch_checks"][0]["application_sha256"], report["batch_checks"][1]["application_sha256"])
        self.assertEqual(report["batch_metrics"]["consumer"]["usage"]["total_tokens"], 14)

    def test_same_application_reuses_evidence_and_still_runs_final_acceptance(self):
        verify = {"actions": [{"tool": "verify"}]}
        report, _, checks = self.run_obligation_plan([verify, verify], [
            {"R1 / workflow": "PASSED"}, {"R2 / workflow": "PASSED"},
            {"R1 / workflow": "PASSED", "R2 / workflow": "PASSED"}])
        self.assertEqual(checks, [(["R1 / workflow"], False), (["R2 / workflow"], False), (None, True)])
        self.assertTrue(report["behavior_verified"])
        self.assertEqual(report["obligations"][0]["last_evidence"]["stage"], "FULL")

    def test_unexecuted_provider_case_has_no_pass_evidence(self):
        verify = {"actions": [{"tool": "verify"}]}
        report, _, _ = self.run_obligation_plan([verify], [{"R1 / workflow": "UNVERIFIED"}])
        self.assertIsNone(report["obligations"][0]["last_evidence"])
        self.assertEqual(report["plan"]["current_index"], 0)


class BuildReuseTests(unittest.TestCase):
    def test_manual_build_then_verify_checks_real_outputs_and_source_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = Workspace(root, root / "input", reuse_builds=True)
            server = root / "backend/dist/server.js"
            index = root / "frontend/dist/index.html"
            for file in (server, index):
                file.parent.mkdir(parents=True)
                file.write_text("built")
            action = {"tool": "run", "argv": ["npm", "run", "build"]}
            result = {"returncode": 0, "output": "", "elapsed_seconds": 1.}
            with patch("infrastructure.react_agent.tools.capture_process", return_value=result) as build:
                workspace.execute(action, timeout=5)
                (root / "scripts").mkdir()
                (root / "scripts/check-b3.mjs").write_text("check")
                (root / "check2.mts").write_text("check")
                self.assertTrue(workspace.build(5)["build_reused"])
                self.assertEqual(build.call_count, 1)
                index.write_text("altered")
                workspace.build(5)
                (root / "package.json").write_text("{}")
                workspace.build(5)
                self.assertEqual(build.call_count, 3)
                server.unlink()
                build.return_value = {**result, "returncode": 1}
                self.assertEqual(workspace.build(5)["returncode"], 1)
                server.write_text("built")
                self.assertEqual(workspace.build(5)["returncode"], 1)
                self.assertEqual(workspace.build_stats, {"executed": 5, "reused": 1})


class BrowserSubsetTests(unittest.TestCase):
    def test_browser_suite_passes_selected_cases_to_grep_and_ignores_unselected_claims(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        directory = root / "acceptance"
        directory.mkdir()
        (directory / "acceptance.spec.ts").write_text("// stub")
        manifest = {"cases": [
            {"requirement_id": "R1", "title": "R1 / first", "file": "acceptance.spec.ts"},
            {"requirement_id": "R2", "title": "R2 / second", "file": "acceptance.spec.ts"}]}
        (directory / "acceptance-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cli = root / "node_modules/@playwright/test/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stub")
        suite = BrowserSuite(directory, cli)
        raw = {"stats": {"expected": 1}, "suites": [{"specs": [{"title": "R1 / first",
            "file": "acceptance.spec.ts", "ok": True, "tests": [{"results": [{"status": "passed"}]}]}]}]}
        with patch("infrastructure.react_agent.planned.verification.capture_process") as capture:
            capture.return_value = {"returncode": 0, "stdout": json.dumps(raw), "stderr": "", "output": ""}
            result = suite("http://localhost:3000", root / "results", 5, cases=["R1 / first"], run_all_cases=True)
        command = capture.call_args.args[0]
        self.assertIn("--grep", command)
        self.assertIn("R1", command[command.index("--grep") + 1])
        config = (root / "results/playwright.config.cjs").read_text(encoding="utf-8")
        self.assertEqual(json.loads(config.removeprefix("module.exports="))["maxFailures"], 0)
        self.assertTrue(result["passed"])
        self.assertEqual(result["cases"][0]["manifest_file"], "acceptance.spec.ts")
        self.assertEqual(result["requirements"]["R1"]["status"], "PASSED")
        self.assertNotIn("R2", result["requirements"])


if __name__ == "__main__":
    unittest.main()
