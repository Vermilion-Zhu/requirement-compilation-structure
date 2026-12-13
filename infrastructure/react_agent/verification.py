"""Execute a separately prepared Playwright suite and retain requirement-level evidence."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from infrastructure.utils.files import save_json
from infrastructure.utils.processes import capture_process


def plan_failure_details(attempts: list[dict]) -> dict | None:
    for attempt in attempts:
        if attempt.get("status") not in {"failed", "timedOut", "interrupted"}:
            continue
        for annotation in attempt.get("annotations", []):
            if annotation.get("type") != "arc-plan-step":
                continue
            try:
                details = json.loads(annotation.get("description", ""))
            except (TypeError, ValueError):
                continue
            if isinstance(details, dict) and isinstance(details.get("step"), dict):
                return details
    return None


def summarize(report: dict, returncode: int) -> dict:
    """Keep assertions, suite errors, skipped cases and infrastructure failures distinguishable."""
    cases = []

    def visit(suite):
        for spec in suite.get("specs", []):
            tests = spec.get("tests", [])
            executed = bool(tests) and all(test.get("expectedStatus", "passed") == "passed" and
                bool(test.get("results")) and all(result.get("status") == "passed" for result in test["results"])
                for test in tests)
            attempts = [attempt for test in tests for attempt in test.get("results", [])]
            states = [attempt.get("status") for attempt in attempts]
            status = "PASSED" if executed else "FAILED"
            if not states or all(state == "skipped" for state in states):
                status = "UNVERIFIED"
            case = {"title": spec.get("title"), "file": spec.get("file"), "status": status,
                "passed": spec.get("ok", False) and executed,
                "errors": [attempt["error"] for attempt in attempts if attempt.get("error")]}
            if location := plan_failure_details(attempts):
                case["plan_failure"] = location
            warnings = dict.fromkeys(annotation["description"]
                                     for attempt in attempts for annotation in attempt.get("annotations", [])
                                     if annotation.get("type") == "arc-dom-warning" and annotation.get("description"))
            if warnings:
                case["dom_warnings"] = list(warnings)
            cases.append(case)
        for child in suite.get("suites", []):
            visit(child)

    for suite in report.get("suites", []):
        visit(suite)
    stats = report.get("stats", {})
    errors, runner_notes = [], []
    for error in report.get("errors", []):
        message = re.sub(r"\x1b\[[0-9;]*m", "", error.get("message", ""))
        if stats.get("unexpected", 0) and re.fullmatch(r"Testing stopped early after \d+ maximum allowed failures\.", message):
            runner_notes.append(error)
        else:
            errors.append(error)
    passed = returncode == 0 and bool(cases) and all(case["passed"] for case in cases) and bool(stats.get("expected")) and not any(
        stats.get(key, 0) for key in ("unexpected", "skipped", "flaky")) and not errors
    error_records = [*errors, *(error for case in cases for error in case["errors"])]
    headlines = [re.sub(r"\x1b\[[0-9;]*m", "", error.get("message", "")).strip().split("\n", 1)[0]
                 for error in error_records]
    infrastructure = any(re.search(
        r"^(?:Error:\s*)?(?:browserType\.launch|Cannot find module|Executable doesn't exist|ERR_NETWORK_ACCESS_DENIED|page\.goto:.*ERR_NETWORK_ACCESS_DENIED)",
        headline) for headline in headlines)
    kind = "ACCEPTANCE_PASSED" if passed else "ASSERTION_FAILURE"
    if errors or not cases:
        kind = "TEST_SUITE_ERROR"
    if infrastructure:
        kind = "CHECK_ENVIRONMENT_ERROR"
    return {"passed": passed, "kind": kind, "stats": stats, "cases": cases, "errors": errors,
            "runner_notes": runner_notes}


def record_failure_details(headline: str) -> dict | None:
    prefix = "Error: Record keys: "
    if not headline.startswith(prefix):
        return None
    try:
        details = json.loads(headline.removeprefix(prefix))
    except ValueError:
        return None
    if (not isinstance(details, dict) or details.get("check") != "record_keys"
            or not isinstance(details.get("column"), str)
            or details.get("comparison") not in ("ordered", "members")
            or not {"expected", "observed"} <= details.keys()):
        return None
    return details


MAX_INLINE_FAILURES = 8
MAX_CASE_ERROR_CHARS = 2400


def compact_failed_case(case: dict) -> dict:
    """Bound oversized Playwright locator dumps while keeping normal case errors intact."""
    errors = case.get("errors")
    if not isinstance(errors, list) or not any(
            isinstance(err, dict) and len(err.get("message", "")) > MAX_CASE_ERROR_CHARS for err in errors):
        return case
    trimmed = []
    for err in errors[:2]:
        if not isinstance(err, dict) or not isinstance(err.get("message"), str):
            trimmed.append(err)
            continue
        clean = re.sub(r"\x1b\[[0-9;]*m", "", err["message"])
        if len(clean) > MAX_CASE_ERROR_CHARS:
            clean = clean[:1600] + "\n…[truncated]…\n" + clean[-600:]
        trimmed.append({key: (clean if key == "message" else val) for key, val in err.items() if key != "stack"})
    return {**case, "errors": trimmed}


def verification_feedback(result: dict, *, deferred_tags=(), only_failed_tag=None) -> dict:
    """Summarize case inventory while keeping failure evidence available inline."""
    feedback = {"passed": bool(result.get("passed"))}
    if "repair_trial" in result:
        trial = result["repair_trial"]
        feedback["repair_trial"] = {key: value for key, value in trial.items() if key != "changed_files"}
        feedback["repair_trial"]["changed_paths"] = list(trial["changed_files"])[:12]
    acceptance = result.get("acceptance")
    if not acceptance:
        stage = result.get("stage") or ("build" if isinstance(result.get("build"), str) else "startup")
        feedback.update(stage=stage, status=(
            "BUILD_AND_STARTUP_PASSED" if feedback["passed"] else {
                "build": "BUILD_FAILED", "startup": "STARTUP_FAILED", "budget": "CHECK_TIMEOUT",
                "tool": "VERIFICATION_ERROR",
            }.get(stage, "VERIFICATION_ERROR")))
        if not feedback["passed"]:
            feedback["diagnostics"] = result
        return feedback

    feedback.update(stage="acceptance", status=acceptance.get("kind", "ACCEPTANCE_RESULT"))
    if selection := result.get("verification_selection"):
        feedback["selection"] = selection
        if feedback["passed"] and selection["mode"] != "full":
            feedback["status"] = "SELECTED_CASES_PASSED"
    cases = acceptance.get("cases", [])
    counts = Counter(case.get("status") for case in cases)
    if cases:
        feedback["counts"] = {status.lower(): counts[status] for status in ("PASSED", "FAILED", "UNVERIFIED")}
    if feedback["passed"]:
        return feedback

    failures = [case for case in cases if case.get("status") == "FAILED"]
    if feedback["status"] != "ASSERTION_FAILURE" or not failures:
        # An infrastructure or unclassified failure may need fields outside the case list.
        feedback["diagnostics"] = acceptance
        return feedback

    if only_failed_tag is None:
        deferred = [case["title"] for case in failures if case.get("selection_tag") in deferred_tags]
        if deferred:
            feedback["deferred_cases"] = deferred
            failures = [case for case in failures if case.get("selection_tag") not in deferred_tags]
        for key in ("error", "errors", "runner_notes"):
            if acceptance.get(key):
                feedback[key] = acceptance[key]
        failed_requirements = [rid for rid, item in acceptance.get("requirements", {}).items()
                               if item.get("status") == "FAILED"]
        if failed_requirements:
            feedback["failed_requirements"] = failed_requirements
    else:
        failures = [case for case in failures if case.get("selection_tag") == only_failed_tag]
    feedback["failed_cases"] = [compact_failed_case(case) for case in failures[:MAX_INLINE_FAILURES]]
    if len(failures) > MAX_INLINE_FAILURES:
        extra = failures[MAX_INLINE_FAILURES:]
        feedback["other_failed_cases"] = [
            {"title": item.get("title"),
             **({"step": step_no}
                if isinstance((step_no := ((item.get("plan_failure") or {}).get("step") or {}).get("number")), int)
                else {})}
            for item in extra[:12]
        ]
        feedback["omitted_failure_count"] = len(extra)

    if not failures:
        return feedback
    feedback["first_failure"] = describe_failure(failures[0])
    return feedback


def describe_failure(failure: dict) -> dict:
    first = {"case": failure.get("title"), "file": failure.get("file")}
    ids = [rid for rid in failure.get("requirement_ids", []) if rid != "UNMAPPED"]
    if len(ids) == 1:
        first["requirement_id"] = ids[0]
    errors = failure.get("errors", [])
    if errors:
        error = errors[0]
        message = re.sub(r"\x1b\[[0-9;]*m", "", error.get("message", "")).strip()
        headline = message.split("\n", 1)[0]
        location = error.get("location") or {}
        if location:
            first["location"] = {key: location[key] for key in ("file", "line", "column") if key in location}
        details = record_failure_details(headline)
        if details is not None:
            first["check"] = details["check"]
            first["column"] = details["column"][:240]
            first["comparison"] = details["comparison"]
            for key in ("expected", "observed"):
                value = details[key]
                encoded = json.dumps(value, ensure_ascii=False)
                first[key] = value if len(encoded) <= 1100 else encoded[:1100] + "…"
            first["message"] = "Record identity or order comparison failed"
        elif message:
            first["check"] = headline[:350]
            body, *log = re.split(r"\n\s*call log:\s*", message, maxsplit=1, flags=re.I)
            first["message"] = body[:1400]
            if log:
                lines = [line.strip() for line in log[0].splitlines() if line.strip() and not line.lstrip().startswith("at ")]
                if lines:
                    first["call_log"] = [line[:350] for line in lines[:4]]
            for label, key in (("Expected", "expected"), ("Received", "observed")):
                match = re.search(r"^" + label + r"(?: [^:\n]+)?:[ \t]*(\S[^\n]*)", message, re.M)
                if match:
                    first[key] = match[1][:350]
    return first


def assess_repair(trial: dict, result: dict) -> dict:
    """Decide from the selected cases only, retaining evidence for both sides of a conflict."""
    evidence = result.get("acceptance", {})
    observed = {c.get("selection_tag"): c for c in evidence.get("cases", [])}
    target = observed.get(trial["tag"], {})
    guards = {tag: observed.get(tag, {}).get("status") for tag in trial["guards"]}
    location = target.get("plan_failure") or {}
    before = trial["failure"]["step"]["number"]
    after = (location.get("step") or {}).get("number")
    advanced = (evidence.get("kind") == "ASSERTION_FAILURE" and target.get("status") == "FAILED"
                and type(after) is int and after > before and location.get("source") == trial["failure"]["source"])
    event = {"before_step": before, "after_step": after, "target_status": target.get("status"),
             "guards": guards, "result": evidence.get("kind", result.get("stage"))}
    if all(status == "PASSED" for status in guards.values()):
        if result.get("passed") and target.get("status") == "PASSED":
            return dict(event, outcome="accepted")
        if advanced:
            return dict(event, outcome="progress")

    failures = [observed[tag] for tag, status in guards.items() if status == "FAILED"]
    if target.get("status") == "FAILED":
        failures.insert(len(failures) if advanced else 0, target)
    event["outcome"] = "rolled_back"
    if evidence.get("kind") != "ASSERTION_FAILURE" or not failures:
        event["candidate_feedback"] = verification_feedback(result).get("diagnostics")
        return event
    primary, *others = failures
    detail = describe_failure(primary)
    if primary.get("plan_failure"):
        detail["plan_failure"] = primary["plan_failure"]
    event["candidate_feedback"] = detail
    if others:
        event["also_failed"] = [
            {"case": c.get("title"), "step": (c.get("plan_failure") or {}).get("step"),
             "message": describe_failure(c).get("message", "")[:350]} for c in others
        ]
    return event


def verification_failure_key(feedback: dict) -> str | None:
    """Ignore random test identities while distinguishing different failed checks."""
    failed = feedback.get("first_failure")
    if (feedback.get("passed") or feedback.get("status") != "ASSERTION_FAILURE"
            or not failed or not failed.get("message")):
        return None
    details = json.dumps([feedback.get("counts"), failed], ensure_ascii=False, sort_keys=True)
    details = re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b[0-9a-f]{32}\b",
                     "<test identity>", details, flags=re.I)
    return re.sub(r"\b\d+\s*×\s*", "", details)


class BrowserSuite:
    def __init__(self, directory: Path, cli: Path, *, channel: str | None = None, max_failures=1,
                 test_timeout=30000):
        self.directory = directory.resolve()
        self.cli = cli.resolve()
        if not self.directory.is_dir() or not self.cli.is_file():
            raise ValueError("Acceptance directory and Playwright CLI must exist")
        self.channel = channel
        self.max_failures = max_failures
        if test_timeout <= 0:
            raise ValueError("Test timeout must be positive")
        self.test_timeout = test_timeout
        self.hashes = self.snapshot()
        manifest = self.directory / "acceptance-manifest.json"
        self.manifest = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None
        if self.manifest:
            for name, digest in self.manifest.get("files", {}).items():
                if self.hashes.get(name) != digest:
                    raise ValueError("Acceptance files differ from their compilation manifest")
        self.cases = (self.manifest or {}).get("cases", [])
        self.case_inventory = {((self.directory / case["file"]).resolve(), case["title"]): case for case in self.cases}
        tags = [case.get("selection_tag") for case in self.cases]
        self.selectable_cases = (self.cases if tags and
            all(isinstance(tag, str) and re.fullmatch(r"@arc-[a-f0-9]{64}", tag) for tag in tags)
            and len(set(tags)) == len(tags) and len(self.case_inventory) == len(tags) else [])

    def snapshot(self):
        return {path.relative_to(self.directory).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in self.directory.rglob("*") if path.is_file() and
                not any(part in {"node_modules", ".git"} for part in path.relative_to(self.directory).parts)}

    def for_application(self, root: Path, *, selection=None, exhaustive=False):
        """Bind the application root without sharing mutable run state across checks."""
        return lambda url, artifacts, timeout: self(
            url, artifacts, timeout, application_root=root.resolve(), selection=selection, exhaustive=exhaustive)

    def collect(self, artifacts: Path, timeout: float = 30) -> dict:
        """Check executable case inventory against the compiler's evidence manifest."""
        return self("http://127.0.0.1:9", artifacts, timeout, collect_only=True)

    def __call__(self, url: str, artifacts: Path, timeout: float, *,
                 collect_only=False, application_root=None, selection=None, exhaustive=False) -> dict:
        artifacts = artifacts.resolve()
        if self.snapshot() != self.hashes:
            return {"passed": False, "kind": "TEST_SUITE_CHANGED", "error": "Frozen acceptance files changed"}
        expected = self.case_inventory
        if selection is not None:
            tags = set(selection)
            expected = {identity: case for identity, case in self.case_inventory.items()
                        if case.get("selection_tag") in tags}
            if not self.selectable_cases or not tags or len(expected) != len(selection):
                return {"passed": False, "kind": "TEST_SUITE_ERROR", "error": "Invalid frozen case selection"}
        artifacts.mkdir(parents=True, exist_ok=True)
        use = {"baseURL": url, "screenshot": "only-on-failure", "trace": "retain-on-failure", "actionTimeout": 10000}
        if self.channel:
            use["channel"] = self.channel
        max_failures = 0 if exhaustive else self.max_failures if selection is None else 2
        config = {"testDir": str(self.directory), "testMatch": "*.spec.ts", "workers": 1,
                  "retries": 0, "fullyParallel": False, "timeout": self.test_timeout,
                  "maxFailures": max_failures,
                  "outputDir": str(artifacts / "artifacts"), "use": use}
        path = artifacts / "playwright.config.cjs"
        path.write_text("module.exports=" + json.dumps(config), encoding="utf-8")
        modules = str(self.cli.parents[2])
        node_path = os.pathsep.join(filter(None, (modules, os.environ.get("NODE_PATH"))))
        environment = {"NODE_PATH": node_path, "OPENAI_API_KEY": "", "VISUAL_API_KEY": "", "DEEPSEEK_API_KEY": "",
                       "ARC_TEST_APPLICATION_ROOT": ""}
        if application_root:
            environment["ARC_TEST_APPLICATION_ROOT"] = str(application_root)
        try:
            command = ["node", str(self.cli), "test", "--config", str(path), "--reporter=json"]
            if collect_only:
                command.append("--list")
            if selection is not None:
                command.extend(["--grep", r"(?:^|\s)(?:" + "|".join(map(re.escape, selection)) + r")(?=\s|$)"])
            process = capture_process(command,
                                      cwd=artifacts, timeout=timeout, env=environment)
        except subprocess.TimeoutExpired:
            return {"passed": False, "kind": "CHECK_TIMEOUT", "error": "Acceptance execution timed out"}
        (artifacts / "playwright.raw.json").write_text(process["stdout"], encoding="utf-8")
        (artifacts / "stderr.log").write_text(process["stderr"], encoding="utf-8")
        try:
            result = summarize(json.loads(process["stdout"]), process["returncode"])
        except (ValueError, TypeError):
            return {"passed": False, "kind": "CHECK_ENVIRONMENT_ERROR", "error": process["output"][-6000:]}
        if collect_only and process["returncode"] == 0 and result["cases"] and not result["errors"]:
            result.update(passed=True, kind="COLLECTION_PASSED")
        requirements = {}
        observed = set()
        for case in result["cases"]:
            requirement_ids = [Path(case["file"]).name.removesuffix(".spec.ts")]
            if self.manifest:
                observed_file = Path(case["file"])
                identity = ((self.directory / observed_file).resolve(), case["title"])
                claim = self.case_inventory.get(identity)
                observed.add(identity)
                requirement_ids = [claim["requirement_id"]] if claim else ["UNMAPPED"]
                if claim:
                    case.update({key: claim[key] for key in ("selection_tag", "scenario_id") if key in claim})
            case["requirement_ids"] = requirement_ids
            for rid in requirement_ids:
                requirements.setdefault(rid, []).append(case["status"])
        if self.manifest:
            missing = [item for identity, item in expected.items() if identity not in observed]
            if missing or observed - expected.keys() or len(observed) != len(result["cases"]):
                result.update(passed=False, kind="TEST_SUITE_ERROR", missing_case_claims=missing)
            for identity, claim in self.case_inventory.items():
                if identity not in expected or identity not in observed:
                    requirements.setdefault(claim["requirement_id"], []).append("UNVERIFIED")
            executed = sum(case["status"] in {"PASSED", "FAILED"} for case in result["cases"])
            result["selection"] = {"selected": len(expected), "executed": executed,
                "not_selected": len(self.case_inventory) - len(expected),
                "not_executed": max(0, len(expected) - executed)}
        result["requirements"] = {rid: {"status": "FAILED" if "FAILED" in states else
            "PASSED" if all(state == "PASSED" for state in states) else "UNVERIFIED", "cases": len(states)}
            for rid, states in requirements.items()}
        if self.snapshot() != self.hashes:
            result.update(passed=False, kind="TEST_SUITE_CHANGED")
        result["source_hashes"] = self.hashes
        save_json(artifacts / "acceptance-results.json", result)
        return result
