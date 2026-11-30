"""Experimental public-input entry with automatic independent test compilation."""

import json
from collections import Counter
from pathlib import Path
import subprocess
from time import monotonic
import math
from uuid import uuid4

from openai import APIError

from infrastructure.react_agent.browser_tools import prepare_browser
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.runner import ConversationModel, run
from infrastructure.react_agent.test_plan import PLAN_INSTRUCTIONS, compile_plan, resolve_names, validate_plan
from infrastructure.react_agent.verification import BrowserSuite
from infrastructure.utils.files import save_json
from infrastructure.utils.presentation.model_io import model_display


def partition_contracts(contracts: dict, scenario_limit=12) -> list[dict]:
    """Bound requested output while retaining complete prerequisite and UI context."""
    sources = contracts["scenario_sources"]
    groups, current, count = [], [], 0
    for rid in contracts["implementation_ids"]:
        weight = sum(owner == rid for owner in sources.values())
        if current and count+weight > scenario_limit:
            groups.append(current)
            current, count = [], 0
        current.append(rid)
        count += weight
    if current:
        groups.append(current)
    return [{**contracts, "implementation_ids": ids,
             "scenario_sources": {source: rid for source, rid in sources.items() if rid in ids}} for ids in groups]


def accept_cases(raw, contracts, proposal, plan):
    """Admit independently valid cases while keeping earlier accepted cases intact."""
    if not isinstance(proposal, dict) or not isinstance(proposal.get("cases"), list):
        return ["A test plan needs a cases list"]
    proposed_names = proposal.get("name_resolutions", {})
    try:
        resolve_names(raw, contracts, proposed_names)
    except ValueError as error:
        return [str(error)]
    names = plan["name_resolutions"]
    previously_used = {uid for case in plan["cases"] for uid in case["ui_checks"]}
    conflicts = [uid for uid, value in proposed_names.items()
                 if uid in (names.keys() | previously_used) and names.get(uid) != value]
    if conflicts:
        return ["Name resolutions would change accepted cases: " + ", ".join(conflicts)]
    resolutions = {**names, **proposed_names}
    titles = {(case["requirement_id"], case["title"]) for case in plan["cases"]}
    errors = []
    candidates = proposal["cases"]
    entries = proposal.get("entries")
    try:
        valid = validate_plan(raw, contracts, {"cases": candidates, "name_resolutions": resolutions, "entries": entries},
                              require_coverage=False)
    except ValueError:
        valid = []
        for index, candidate in enumerate(candidates, 1):
            try:
                valid.extend(validate_plan(raw, contracts, {"cases": [candidate], "name_resolutions": resolutions, "entries": entries},
                                           require_coverage=False))
            except ValueError as error:
                source = candidate.get("source") if isinstance(candidate, dict) else None
                errors.append(f"Case {index} ({source}): {error}")
    for case in valid:
        key = (case["requirement_id"], case["title"])
        if key in titles:
            errors.append(f"{case['source']}: Case titles must be unique within a requirement")
            continue
        titles.add(key)
        plan["cases"].append(case)
        names.update({uid: resolutions[uid] for uid in case["ui_checks"] if uid in resolutions})
    return errors


def compile_application(requirements: Path, output: Path, *, playwright_cli: Path | None = None,
                        channel=None, time_budget=None, max_steps=None, test_model=None,
                        implementation_model=None, install=True, checker=None, model_log=False) -> dict:
    """Include independent test generation and collection in the same run deadline."""
    requirements, output = requirements.resolve(), output.resolve()
    if (time_budget is not None and time_budget <= 0) or (max_steps is not None and max_steps < 1):
        raise ValueError("time_budget and max_steps must be positive")
    if output == requirements or output.is_relative_to(requirements) or requirements.is_relative_to(output):
        raise ValueError("Input and output directories must be separate")
    if playwright_cli is not None and not playwright_cli.is_file():
        raise ValueError("A prepared Playwright CLI is required for independent acceptance")
    started = monotonic()
    deadline = started + time_budget if time_budget is not None else math.inf
    raw, contracts = compile_requirements(requirements)
    evidence = output.parent / (output.name + ".react-evidence") / uuid4().hex
    evidence.mkdir(parents=True)
    report = {"status": "COMPILING_TESTS", "behavior_verified": False,
              "requirement_sha256": contracts["requirement_sha256"], "evidence": str(evidence)}
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / ".arc/react-submission.json"
    try:
        save_json(report_path, report)
        test_model = test_model or ConversationModel()
        before = monotonic()
        batches = partition_contracts(contracts)
        test_deadline = deadline - min(120, time_budget / 3) if time_budget is not None else deadline
        report["test_generation"] = {"attempts": [], "batches": len(batches),
            "model": {key: getattr(test_model, key, None) for key in ("name", "reasoning")}}
        plan = {"cases": [], "name_resolutions": {}}
        covered = set()
        recovered_once = False
        for index, batch in enumerate(batches, 1):
            missing = batch["scenario_sources"]
            messages = [{"role": "user", "content": json.dumps(batch, ensure_ascii=False)}]
            for attempt in range(1, 4):
                remaining = test_deadline-monotonic()
                if remaining <= 0:
                    report["test_generation"]["stop_reason"] = "IMPLEMENTATION_TIME_RESERVED"
                    break
                record = {"batch": index, "attempt": attempt}
                if attempt == 3:
                    if recovered_once or not covered or len(missing) > 3:
                        break
                    recovered_once = True
                    record["recovery"] = True
                    remaining = min(remaining, 75)
                    messages = [messages[0], {"role": "user", "content": json.dumps({
                        "missing_scenarios": list(missing),
                        "validation_error": errors,
                        "instruction": "Compile only these remaining scenarios from their source. Rebuild the invalid "
                                       "steps with supported operations and scoped targets. Keep each original outcome.",
                    }, ensure_ascii=False)}]
                report["test_generation"]["attempts"].append(record)
                try:
                    with model_display(f"Test batch {index}/{len(batches)} attempt {attempt}", detailed=model_log):
                        proposal, usage = test_model.generate(messages, remaining, instructions=PLAN_INSTRUCTIONS)
                except APIError as error:
                    record["transport_error"] = str(error)
                    record["missing_scenarios"] = list(missing)
                    if not record.get("recovery"):
                        report["test_generation"]["stop_reason"] = "MODEL_TRANSPORT_ERROR"
                    break
                except ValueError as error:
                    errors = [str(error)]
                else:
                    record["usage"] = usage
                    prefix = "" if len(batches) == 1 else f"batch-{index}-"
                    save_json(evidence / f"test-proposal-{prefix}{attempt}.json", proposal)
                    errors = accept_cases(raw, {**batch, "scenario_sources": missing}, proposal, plan)
                covered = {case["scenario_id"] for case in plan["cases"]}
                missing = {source: rid for source, rid in missing.items() if source not in covered}
                if errors:
                    record["validation_error"] = "\n".join(errors)
                if not missing:
                    break
                record["missing_scenarios"] = list(missing)
                messages = [messages[0], {"role": "user", "content": json.dumps({
                    "missing_scenarios": list(missing),
                    "validation_error": errors,
                    "instruction": "Return cases only for missing_scenarios. Earlier valid cases have been retained.",
                }, ensure_ascii=False)}]
            if "stop_reason" in report["test_generation"]:
                break
        report["test_generation"]["elapsed_seconds"] = monotonic()-before
        report["uncovered_scenarios"] = sorted(contracts["scenario_sources"].keys() - covered)
        report["uncovered_requirements"] = sorted({
            contracts["scenario_sources"][source] for source in report["uncovered_scenarios"]})
        record_cases = Counter()
        for case in plan["cases"]:
            identities = set()
            for step in case["steps"]:
                target = step.get("target")
                while target:
                    record = target.get("record")
                    if record is True:
                        identities.add("name")
                    elif isinstance(record, dict):
                        identities.add("column" if "column" in record else "text")
                    target = target.get("within")
            record_cases.update(identities)
        report["test_generation"]["record_cases"] = dict(record_cases)
        print(f"[TEST PLAN] {len(covered)}/{len(contracts['scenario_sources'])} scenarios compiled | "
              f"records by name {record_cases['name']}, visible text {record_cases['text']}, "
              f"column {record_cases['column']}", flush=True)
        (evidence / "test-instructions.txt").write_text(PLAN_INSTRUCTIONS, encoding="utf-8")
        suite = None
        if plan["cases"]:
            manifest = compile_plan(requirements, evidence / "tests", plan, require_coverage=False)
            report["test_compiler"] = {key: value for key, value in manifest["compiler"].items() if key != "files"}
            if playwright_cli is None and monotonic() < test_deadline:
                before_browser = monotonic()
                try:
                    playwright_cli, channel = prepare_browser(evidence / "tools", test_deadline-monotonic(), channel=channel)
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                    report["collection"] = {"passed": False, "kind": "BROWSER_PREPARATION_FAILED", "error": str(error)}
                finally:
                    report["browser_preparation_seconds"] = monotonic()-before_browser
            if playwright_cli is not None and monotonic() < test_deadline:
                candidate = BrowserSuite(evidence / "tests", playwright_cli, channel=channel)
                collection = candidate.collect(evidence / "collection", timeout=min(30, test_deadline-monotonic()))
                report["collection"] = collection
                if collection["passed"]:
                    suite = candidate
        if suite is None:
            report.setdefault("collection", {"passed": False, "kind": "NO_VALID_CASES" if not plan["cases"] else "NOT_RUN"})
        if monotonic() >= deadline:
            report["status"] = "TIME_LIMIT"
            return report
        report["status"] = "IMPLEMENTING"
        save_json(report_path, report)
        application = run(requirements, output, model=implementation_model, acceptance=suite,
                          install=install, checker=checker, max_steps=max_steps, model_log=model_log,
                          time_budget=deadline-monotonic() if math.isfinite(deadline) else None)
        report.update(status=application["status"], behavior_verified=application["behavior_verified"],
                      application_report=".arc/react-report.json")
        return report
    except BaseException as error:
        report.update(status="INTERRUPTED" if isinstance(error, KeyboardInterrupt) else "FAILED", error=str(error))
        raise
    finally:
        report["elapsed_seconds"] = monotonic()-started
        save_json(report_path, report)
        save_json(evidence / "submission-report.json", report)
