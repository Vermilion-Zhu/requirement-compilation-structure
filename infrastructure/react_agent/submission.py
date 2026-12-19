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
from infrastructure.react_agent.test_plan import CaseCompiler, PLAN_INSTRUCTIONS, compile_plan
from infrastructure.react_agent.verification import BrowserSuite
from infrastructure.utils.files import save_json
from infrastructure.utils.presentation.model_io import model_display


RECOVERY_CHUNK_SIZE = 4
RECOVERY_CALL_LIMIT = 6
RECOVERY_TIME_LIMIT = 180
RECOVERY_REQUEST_TIMEOUT = 75


def partition_contracts(contracts: dict, scenario_limit=12) -> list[dict]:
    """Bound requested output while retaining complete prerequisite and UI context."""
    sources = contracts["scenario_sources"]
    by_id = {c["id"]: c for c in contracts.get("contracts", []) if isinstance(c, dict) and "id" in c}
    groups, current, count = [], [], 0
    for rid in contracts["implementation_ids"]:
        contract = by_id.get(rid, {})
        has_scenarios = isinstance(contract.get("scenarios"), list) and len(contract["scenarios"]) > 0
        raw_weight = sum(owner == rid for owner in sources.values())
        weight = raw_weight if has_scenarios else max(raw_weight, 2)
        if current and count + weight > scenario_limit:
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
    if not isinstance(proposed_names, dict):
        return ["Name resolutions must be a mapping"]
    names = plan["name_resolutions"]
    previously_used = {uid for case in plan["cases"] for uid in case["ui_checks"]}
    conflicts = [uid for uid, value in proposed_names.items()
                 if uid in (names.keys() | previously_used) and names.get(uid) != value]
    if conflicts:
        return ["Name resolutions would change accepted cases: " + ", ".join(conflicts)]
    resolutions = {**names, **proposed_names}
    titles = {(case["requirement_id"], case["title"]) for case in plan["cases"]}
    errors = []
    try:
        compiler = CaseCompiler(raw, contracts, resolutions)
    except ValueError as error:
        return [str(error)]
    for index, candidate in enumerate(proposal["cases"], 1):
        try:
            case = compiler.compile_case(candidate, proposal.get("entries"))
        except ValueError as error:
            source = candidate.get("source") if isinstance(candidate, dict) else None
            errors.append(f"Case {index} ({source}): {error}")
            continue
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
                        implementation_model=None, install=True, checker=None, model_log=False,
                        plan_batches=False, plan_model=None, scenario_limit=12) -> dict:
    """Include independent test generation and collection in the same run deadline."""
    if plan_batches:
        from infrastructure.react_agent.planned.submission import compile_application as compile_batches
        with model_display("Planned Lite", detailed=model_log):
            return compile_batches(requirements, output, playwright_cli=playwright_cli, channel=channel,
                time_budget=time_budget, max_steps=max_steps, test_model=test_model,
                implementation_model=implementation_model, install=install, checker=checker,
                plan_batches=True, plan_model=plan_model, scenario_limit=scenario_limit)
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
        generation = report["test_generation"] = {"attempts": [], "batches": len(batches),
            "model": {key: getattr(test_model, key, None) for key in ("name", "reasoning")}}
        plan = {"cases": [], "name_resolutions": {}}
        covered = set()

        sibling_queue = []
        pending = []
        rejected_groups = {}
        prose = {c["id"]: c["source"] for c in contracts["contracts"] if not c.get("scenarios")}

        def request_cases(index, batch, initial, missing, errors, attempt, remaining, *, recovery=False, siblings=()):
            messages = [initial]
            if errors is not None:
                instruction = ("Compile only these remaining scenarios from their source. Rebuild the invalid "
                               "steps with supported operations and scoped targets. Keep each original outcome."
                               if recovery else
                               "Return cases only for missing_scenarios. Earlier valid cases have been retained.")
                if siblings:
                    instruction = ("Correct only the rejected cases listed here, preserving each title, requirement_id "
                                   "and source. Other cases from these sources are already accepted. "
                                   + json.dumps(siblings, ensure_ascii=False))
                messages.append({"role": "user", "content": json.dumps({
                    "missing_scenarios": list(missing), "validation_error": errors, "instruction": instruction,
                }, ensure_ascii=False)})
            record = {"batch": index, "attempt": attempt}
            if recovery:
                record.update(recovery=True, requested_scenarios=list(missing))
            generation["attempts"].append(record)
            try:
                with model_display(f"Test batch {index}/{len(batches)} attempt {attempt}", detailed=model_log):
                    proposal, usage = test_model.generate(messages, remaining, instructions=PLAN_INSTRUCTIONS)
            except APIError as error:
                record.update(transport_error=str(error), missing_scenarios=list(missing))
                if not recovery:
                    generation["stop_reason"] = "MODEL_TRANSPORT_ERROR"
                return missing, errors
            except ValueError as error:
                errors = [str(error)]
            else:
                record["usage"] = usage
                prefix = "" if len(batches) == 1 else f"batch-{index}-"
                save_json(evidence / f"test-proposal-{prefix}{attempt}.json", proposal)
                if siblings and isinstance(proposal, dict) and isinstance(proposal.get("cases"), list):
                    proposal = {**proposal, "cases": [
                        case for case in proposal["cases"] if isinstance(case, dict)
                        and any(all(case.get(k) == v for k, v in item.items()) for item in siblings)]}
                errors = accept_cases(raw, {**batch, "scenario_sources": missing}, proposal, plan)
                if errors and not siblings and isinstance(proposal, dict) and isinstance(proposal.get("cases"), list):
                    # A later retry can accept just one of several outcomes at the same source.
                    proposed = {}
                    for case in proposal["cases"]:
                        if not isinstance(case, dict):
                            continue
                        item = {k: case.get(k) for k in ("requirement_id", "title", "source")}
                        if not all(isinstance(v, str) and v for v in item.values()):
                            continue
                        rid = item["requirement_id"]
                        pointer = prose.get(rid)
                        if pointer in missing and (item["source"] == pointer or item["source"].startswith(pointer + "/")):
                            proposed.setdefault(rid, {})[item["title"]] = item
                    if any(len(items) > 1 for items in proposed.values()):
                        rejected_groups.setdefault(index, []).append((proposed, errors))
            covered.update(case["scenario_id"] for case in plan["cases"])
            if not siblings and index in rejected_groups:
                accepted = {(c["requirement_id"], c["title"]) for c in plan["cases"]}
                for proposed, reasons in rejected_groups[index]:
                    # A wholly renamed retry gives no evidence of which outcome is missing.
                    rejected = [item for rid, items in proposed.items()
                                if any((rid, title) in accepted for title in items)
                                for title, item in items.items()
                                if (rid, title) not in accepted and item not in pending]
                    pending.extend(rejected)
                    for start in range(0, len(rejected), RECOVERY_CHUNK_SIZE):
                        group = rejected[start:start + RECOVERY_CHUNK_SIZE]
                        subset = {prose[item["requirement_id"]]: item["requirement_id"] for item in group}
                        sibling_queue.append((index, batch, initial, subset, reasons, group))
            missing = {source: rid for source, rid in missing.items() if source not in covered}
            if errors:
                record["validation_error"] = "\n".join(errors)
            if missing:
                record["missing_scenarios"] = list(missing)
            return missing, errors

        recovery_queue = []
        for index, batch in enumerate(batches, 1):
            missing = batch["scenario_sources"]
            initial = {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}
            errors = None
            for attempt in (1, 2):
                remaining = test_deadline - monotonic()
                if remaining <= 0:
                    generation["stop_reason"] = "IMPLEMENTATION_TIME_RESERVED"
                    break
                missing, errors = request_cases(index, batch, initial, missing, errors, attempt, remaining)
                if not missing or "stop_reason" in generation:
                    break
            if "stop_reason" in generation:
                break
            missing_items = list(missing.items())
            for offset in range(0, len(missing_items), RECOVERY_CHUNK_SIZE):
                chunk = dict(missing_items[offset:offset + RECOVERY_CHUNK_SIZE])
                recovery_queue.append((index, batch, initial, chunk, errors, 3 + offset // RECOVERY_CHUNK_SIZE, ()))

        if (recovery_queue or sibling_queue) and "stop_reason" not in generation:
            # Give each ordinary batch a chance before spending the optional recovery budget.
            collection_reserve = min(30, time_budget / 10) if time_budget is not None else 0
            recovery_deadline = min(test_deadline - collection_reserve, monotonic() + RECOVERY_TIME_LIMIT)
            calls = 0
            while recovery_queue or sibling_queue:
                if recovery_queue:
                    index, batch, initial, missing, errors, attempt, siblings = recovery_queue.pop(0)
                else:
                    index, batch, initial, missing, errors, siblings = sibling_queue.pop(0)
                    attempt = 3 + calls
                remaining = recovery_deadline - monotonic()
                if calls >= RECOVERY_CALL_LIMIT or remaining <= 0:
                    generation["recovery_stop_reason"] = "CALL_LIMIT" if calls >= RECOVERY_CALL_LIMIT else "TIME_LIMIT"
                    break
                request_cases(index, batch, initial, missing, errors, attempt,
                              min(remaining, RECOVERY_REQUEST_TIMEOUT), recovery=True, siblings=siblings)
                calls += 1
        if pending:
            generation["unrecovered_siblings"] = [
                item for item in pending if not any(all(c[k] == v for k, v in item.items()) for c in plan["cases"])]
        generation["elapsed_seconds"] = monotonic() - before
        report["uncovered_scenarios"] = sorted(contracts["scenario_sources"].keys() - covered)
        report["uncovered_requirements"] = sorted({
            contracts["scenario_sources"][source] for source in report["uncovered_scenarios"]})
        # Several independent cases can cite one prose source. A surviving case
        # covers the pointer, but cannot attest to a rejected sibling's outcome.
        partial = {rid: prose[rid] for rid in sorted({
            item["requirement_id"] for item in generation.get("unrecovered_siblings", [])
        }) if prose[rid] in covered}
        if partial:
            report["partial_by_requirement"] = partial
            print(f"[TEST PLAN] Partial prose coverage for {len(partial)} requirements", flush=True)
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
            if partial:
                manifest["partial_by_requirement"] = partial
                save_json(evidence / "tests" / "acceptance-manifest.json", manifest)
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
