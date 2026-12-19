"""Run with python -m infrastructure.react_agent.runner INPUT -o APPLICATION."""

import argparse
import copy
import difflib
import itertools
import math
from openai import APIConnectionError
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4
from hashlib import sha256

from infrastructure.react_agent.acceptance_schedule import (
    AcceptanceSchedule, UI_LABEL_FIELDS, followup_rejection, shared_progress,
)
from infrastructure.react_agent.prompt import INSTRUCTIONS
from infrastructure.react_agent.provenance import fingerprint as framework_fingerprint
from infrastructure.react_agent.requirements import compile_requirements, repair_context
from infrastructure.react_agent.spec_oracle import ORACLE_HARNESS, ORACLE_SCRATCH_FILES, write_oracle_harness
from infrastructure.react_agent.tools import Workspace
from infrastructure.react_agent.verification import BrowserSuite, assess_repair, compact_failed_case, verification_failure_key, verification_feedback
from infrastructure.shared.models.text import TextModel, parse_json_object, reasoning_arguments
from infrastructure.shared.project.initialize import initialize_project
from infrastructure.utils.files import save_json, save_text
from infrastructure.utils.presentation.model_io import model_display
from infrastructure.utils.processes import capture_process, npm_command, start_process, stop_process


DIAGNOSTIC_ROUND_LIMIT = 5
LOCATED_FAILURE_ROUND_LIMIT = 2
FRONTEND_FIXTURE_EMAIL = re.compile(r"""['"`][^'"`\s]{1,64}@example\.(?:com|org|net)['"`]""", re.I)


def build_contract_audit(output: Path, contracts: dict, manifest: dict | None, evidence: dict | None = None) -> dict:
    """Surface uncovered requirements, unchecked UI declarations, DOM warnings, and fixture overrides."""
    manifest = manifest if isinstance(manifest, dict) else {}
    uncovered_reqs = sorted(manifest.get("uncovered_requirements") or [])
    uncovered_scns = sorted(manifest.get("uncovered_scenarios") or [])[:16]
    unchecked_ui = [
        {"id": item["id"], "requirement_id": item["requirement_id"], "role": item["role"], "label": item["label"]}
        for item in (manifest.get("unchecked_ui_declarations") or [])[:20]
        if isinstance(item, dict) and all(k in item for k in ("id", "requirement_id", "role", "label"))
    ]
    hygiene_warnings = []
    if isinstance(evidence, dict):
        for case in evidence.get("cases", []):
            for warning in case.get("dom_warnings", []) or ():
                if warning not in hygiene_warnings:
                    hygiene_warnings.append(warning)
                    if len(hygiene_warnings) >= 8:
                        break
            if len(hygiene_warnings) >= 8:
                break
    frontend_src = output / "frontend/src"
    if frontend_src.is_dir() and len(hygiene_warnings) < 8:
        for path in sorted(frontend_src.rglob("*")):
            if not path.is_file() or path.suffix not in {".tsx", ".ts", ".jsx", ".js"}:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if match := FRONTEND_FIXTURE_EMAIL.search(text):
                rel = path.relative_to(output).as_posix()
                hygiene_warnings.append(
                    f"{rel}: hardcoded fixture literal {match.group(0)}; derive UI state generically from actual data."
                )
                if len(hygiene_warnings) >= 8:
                    break
    return {
        "uncovered_requirements": uncovered_reqs,
        "uncovered_scenarios": uncovered_scns,
        "unchecked_ui_declarations": unchecked_ui,
        "hygiene_warnings": hygiene_warnings,
    }


def touched_ui_labels(before_checkpoint: dict, after_checkpoint: dict, known_labels: set[str]) -> set[str]:
    """Find declared labels in changed frontend lines and their surrounding context."""
    hunks = []
    for path in before_checkpoint.keys() | after_checkpoint.keys():
        if path.suffix not in {".tsx", ".ts", ".jsx", ".js", ".html"} or "dist" in path.parts:
            continue
        before = before_checkpoint.get(path, (None, None))[1]
        after = after_checkpoint.get(path, (None, None))[1]
        if before == after:
            continue
        diff = difflib.unified_diff(
            (before or b"").decode("utf-8", errors="replace").splitlines(),
            (after or b"").decode("utf-8", errors="replace").splitlines(), n=6,
        )
        hunks.extend(line[1:] for line in itertools.islice(diff, 2, None) if not line.startswith("@@"))
    hunk_text = "\n".join(hunks)
    return {label for label in known_labels
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(label) + r"(?![A-Za-z0-9_])", hunk_text)}


def proxy_wrapped_connection_reset(error: Exception) -> bool:
    """Identify transient upstream transport failures that the model proxy reports as HTTP 400."""
    if getattr(error, "status_code", None) != 400:
        return False
    body = getattr(error, "body", None)
    payload = body.get("error", body) if isinstance(body, dict) else None
    if not isinstance(payload, dict) or payload.get("type") != "model_proxy_error":
        return False
    upstream = payload.get("upstream")
    if not isinstance(upstream, dict) or upstream.get("code") != "proxy_error":
        return False
    message = upstream.get("message")
    if not isinstance(message, str):
        return False
    normalized = message.casefold()
    return any(marker in normalized for marker in (
        "connection reset by peer", "stream error", "protocol_error", "broken pipe",
        "unexpected eof", "connection closed", "timed out", "timeout",
    ))


def request_with_retries(request, timeout, events):
    started = monotonic()
    for attempt in range(3):
        remaining = timeout - (monotonic() - started)
        try:
            return request(remaining)
        except Exception as error:
            cause = error
            transient = False
            proxy_reset = False
            status = None
            while cause is not None:
                status = getattr(cause, "status_code", None)
                proxy_reset = proxy_wrapped_connection_reset(cause)
                transient = (isinstance(cause, APIConnectionError) or status in {408, 409, 429}
                             or (isinstance(status, int) and status >= 500) or proxy_reset)
                if transient or cause.__cause__ is None:
                    break
                cause = cause.__cause__
            if not transient or attempt == 2:
                raise
            delay = float(2 ** attempt)
            retry_after = getattr(getattr(cause, "response", None), "headers", {}).get("retry-after")
            if retry_after:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    pass
            if delay >= timeout - (monotonic() - started):
                raise
            events.append({"attempt": attempt + 1, "error_type": type(cause).__name__,
                           "status_code": status, "backoff_seconds": delay,
                           **({"reason": "proxy_connection_reset"} if proxy_reset else {})})
            sleep(delay)


class ConversationModel(TextModel):
    """Use the existing endpoint compatibility with an append-only conversation."""

    def generate(self, messages: list[dict], timeout: float, *, instructions=INSTRUCTIONS) -> tuple[dict, dict]:
        if not hasattr(self, "transport_events"):
            self.transport_events = []
        def request(remaining):
            self.client = self.client.with_options(timeout=min(remaining, 300), max_retries=0)
            return self._request_adapting(lambda: {
                "model": self.name,
                "messages": [{"role": "system", "content": instructions + "\n" + self.instruction_suffix()},
                             *messages],
                **reasoning_arguments(self.name, self.reasoning),
            })
        response = request_with_retries(request, timeout, self.transport_events)
        usage = response.usage.model_dump() if response.usage else {}
        if not response.choices or response.choices[0].finish_reason == "length":
            raise ValueError("Missing or truncated response; return a smaller complete action batch")
        return parse_json_object(response.choices[0].message.content), usage


def startup_check(output: Path, timeout: float, *, acceptance=None, reuse_build=False, selection=None,
                  exhaustive=False) -> dict:
    """Check the actual build and a temporary server, cleaning up its entire tree."""
    if not math.isfinite(timeout):
        cases = getattr(acceptance, "manifest", None) or {}
        selected = None if selection is None else set(selection)
        timeout = 360 + sum(30 + 2 * case.get("step_count", 0) for case in cases.get("cases", [])
                            if selected is None or case.get("selection_tag") in selected)
    started = monotonic()
    bind = getattr(acceptance, "for_application", None)
    if callable(bind):
        options = {"selection": selection} if selection is not None else {}
        if exhaustive:
            options["exhaustive"] = True
        acceptance = bind(output, **options)
    if not reuse_build:
        try:
            build = capture_process([*npm_command(), "run", "build"], cwd=output, timeout=min(timeout, 300),
                                    env={"OPENAI_API_KEY": "", "VISUAL_API_KEY": "", "DEEPSEEK_API_KEY": ""})
        except subprocess.TimeoutExpired as error:
            return {"passed": False, "stage": "build", "error": str(error)}
        if build["returncode"]:
            output_text = build["output"]
            if isinstance(output_text, str) and len(output_text) > 8000:
                output_text = output_text[:3000] + "\n…[truncated]…\n" + output_text[-4500:]
            return {"passed": False, "stage": "build", "build": output_text}
    remaining = timeout - (monotonic() - started)
    if remaining <= 0:
        return {"passed": False, "stage": "budget", "error": "Time budget exhausted after build"}
    artifacts = output / ".arc" / "verification" / uuid4().hex[:12]
    artifacts.mkdir(parents=True)
    log = artifacts / "server.log"
    opener = build_opener(ProxyHandler({}))
    with log.open("w+", encoding="utf-8") as stream:
        process = start_process(["node", "backend/dist/server.js"], cwd=output,
                                env={"PORT": "0", "HOST": "127.0.0.1", "DATABASE_URL": str(artifacts / "test.db"),
                                     "OPENAI_API_KEY": "", "VISUAL_API_KEY": "", "DEEPSEEK_API_KEY": ""},
                                stdout=stream, stderr=stream)
        try:
            deadline = monotonic() + min(remaining, 60)
            while monotonic() < deadline and process.poll() is None:
                stream.flush()
                content = log.read_text(encoding="utf-8", errors="replace")
                match = re.search(r"Application listening at http://127\.0\.0\.1:(\d+)", content)
                if match:
                    url = f"http://127.0.0.1:{match[1]}"
                    try:
                        with opener.open(url + "/api/health", timeout=min(2, max(.1, deadline-monotonic()))) as response:
                            healthy = response.status == 200 and json.load(response).get("status") == "ok"
                        with opener.open(url + "/", timeout=min(2, max(.1, deadline-monotonic()))) as response:
                            page = response.status == 200 and b"<html" in response.read().lower()
                    except (OSError, ValueError) as error:
                        return {"passed": False, "stage": "startup", "error": str(error)}
                    result = {"passed": healthy and page, "build": True, "health": healthy, "page": page}
                    if result["passed"] and acceptance:
                        result["acceptance"] = acceptance(url, artifacts, max(.1, timeout-(monotonic()-started)))
                        result["passed"] = result["acceptance"]["passed"]
                    return result
                sleep(.1)
            return {"passed": False, "stage": "startup", "error": log.read_text(encoding="utf-8", errors="replace")[-6000:]}
        finally:
            stop_process(process)


def initialize_react_project(output: Path) -> list[str]:
    created = initialize_project(output)
    if "frontend/vite.config.ts" not in created:
        return created
    config = output / "frontend/vite.config.ts"
    plugin = config.with_name("record_fields.ts")
    plugin_source = Path(__file__).with_name(plugin.name)
    if not plugin_source.is_file() or plugin.exists() or plugin.is_symlink():
        return created
    source = config.read_text(encoding="utf-8")
    if source.count("plugins: [react()") != 1:
        return created
    save_text(plugin, plugin_source.read_text(encoding="utf-8"))
    save_text(config, 'import { recordFields } from "./record_fields";\n'
              + source.replace("plugins: [react()", "plugins: [recordFields, react()", 1))
    return [*created, "frontend/record_fields.ts"]


def run(requirements: Path, output: Path, *, model=None, max_steps=None, time_budget=None,
        install=True, checker=None, acceptance=None, resume=False, model_log=False, plan=None, review_model=None) -> dict:
    """Build in one conversation. Every failure remains an observation or explicit status."""
    if (max_steps is not None and max_steps < 1) or (time_budget is not None and time_budget <= 0):
        raise ValueError("max_steps and time_budget must be positive")
    if plan is not None:
        from infrastructure.react_agent.planned.runner import run as run_batches
        with model_display("Planned Lite", detailed=model_log):
            return run_batches(requirements, output, model=model, max_steps=max_steps, time_budget=time_budget,
                install=install, checker=checker, acceptance=acceptance, resume=resume, plan=plan,
                review_model=review_model)
    requirements, output = requirements.resolve(), output.resolve()
    if output == requirements or output.is_relative_to(requirements) or requirements.is_relative_to(output):
        raise ValueError("Input and output directories must be separate")
    raw, contracts = compile_requirements(requirements)
    requirements_count = len(contracts["implementation_ids"])
    scenarios_count = sum(len(c.get("scenarios", [])) for c in contracts["contracts"] if isinstance(c.get("scenarios"), list))
    selectable = getattr(acceptance, "selectable_cases", None)
    compiled_cases_count = len(selectable) if isinstance(selectable, (list, tuple)) else 0
    effective_scenarios = max(
        scenarios_count,
        len(contracts.get("scenario_sources", ())),
        compiled_cases_count,
    )
    initial_steps = max(1, 2 * requirements_count + effective_scenarios)
    hard_step_limit = max_steps if max_steps is not None else initial_steps + (initial_steps + 1) // 2
    step_limit = max_steps if max_steps is not None else initial_steps
    progress_revision = 0
    progress_passed = 0
    last_failure = None
    repeated_verifications = 0
    diagnostic_source = None
    diagnostic_case = None
    diagnostic_rounds = 0
    verified_source = None
    verified_cases = {}
    verified_full_snapshot = None
    contract_audit_done = False
    contract_audit_active = False
    contract_audit_started_step = 0
    shared_history = []
    followup_tags = []
    trial = None
    schedule = None
    if checker is None and isinstance(acceptance, BrowserSuite) and acceptance.selectable_cases:
        schedule = AcceptanceSchedule(acceptance.selectable_cases)
    manifest = getattr(acceptance, "manifest", None)
    frozen_acceptance = {"available": acceptance is not None, "run_via": "verify"}
    uncovered_requirements = set()
    resolved_names = {}
    if isinstance(manifest, dict):
        fingerprint = "requirement_sha256" if manifest.get("requirement_sha256") else "source_sha256"
        if manifest.get(fingerprint) and manifest[fingerprint] != contracts[fingerprint]:
            raise ValueError("Acceptance suite was compiled for different requirements")
        uncovered_requirements.update(manifest.get("uncovered_requirements") or [])
        resolved_names = manifest.get("resolved_accessible_names", {})
        uncovered = set(manifest.get("uncovered_scenarios") or [])
        by_requirement = {}
        for source, requirement_id in contracts["scenario_sources"].items():
            if source in uncovered:
                by_requirement.setdefault(requirement_id, []).append(source)
        if by_requirement:
            frozen_acceptance["uncovered_by_requirement"] = by_requirement
        partial = manifest.get("partial_by_requirement")
        if partial:
            uncovered_requirements.update(partial)
            frozen_acceptance["partial_by_requirement"] = partial
            frozen_acceptance["partial_review"] = (
                "Only some proposed tests compiled for these sources. Check every distinct outcome "
                "against the original requirement while implementing it. A rejected test may be invalid.")
    impact_declarations = [
        {**item, "resolved_accessible_name": resolved_names[item["id"]]} if item["id"] in resolved_names else item
        for item in contracts["ui_declarations"]
    ]
    known_labels = {label for item in impact_declarations if not item.get("template")
                    for field in UI_LABEL_FIELDS if (label := item.get(field))}
    declaration_index = {item["id"]: item for item in impact_declarations}
    session_path = output / ".arc/react-session.json"
    session = None
    if resume:
        session = json.loads(session_path.read_text(encoding="utf-8"))
        fingerprint = "requirement_sha256" if session.get("requirement_sha256") else "source_sha256"
        if session[fingerprint] != contracts[fingerprint]:
            raise ValueError("Requirement source changed; start a new conversation for the new input")
    started = monotonic()
    deadline = started + time_budget if time_budget is not None else math.inf
    initialize_react_project(output)
    arc = output / ".arc"
    arc.mkdir(exist_ok=True)
    save_json(arc / "requirements.json", raw)
    save_json(arc / "requirement-contracts.json", contracts)
    workspace = Workspace(output, requirements)
    build_snapshot = None
    image_cache = {}
    playwright_module = None
    if acceptance is not None and getattr(acceptance, "cli", None):
        driver = acceptance.cli.parents[2] / "playwright/index.mjs"
        if driver.is_file():
            playwright_module = driver.as_uri()
    browser_executable = next((str(path) for path in (
        Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
        Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
        Path(shutil.which("google-chrome") or "/usr/bin/chromium")) if path.is_file()), None)
    scripts_dir_existed = (output / "scripts").exists()
    created_scratch = []
    oracle_harness_ready = None
    if acceptance is not None and not (output / ORACLE_HARNESS).exists():
        created_scratch = [rel for rel in ORACLE_SCRATCH_FILES if not (output / rel).exists()]
        try:
            oracle_harness_ready = write_oracle_harness(
                output, playwright_module=playwright_module,
                browser_executable=browser_executable, channel=getattr(acceptance, "channel", None),
            )
        except OSError:
            created_scratch = []
            oracle_harness_ready = None
    report = {"status": "RUNNING", "steps": 0, "model_seconds": 0., "tool_seconds": 0.,
              "usage": {}, "image_calls": 0, "behavior_verified": False}
    version = framework_fingerprint(INSTRUCTIONS)
    save_json(arc / "framework-manifest.json", version)
    (arc / "react-instructions.txt").write_text(INSTRUCTIONS, encoding="utf-8")
    report["framework"] = {key: value for key, value in version.items() if key != "files"}
    report["input"] = {key: contracts[key] for key in ("source_sha256", "requirement_sha256")}
    report["acceptance_source_hashes"] = getattr(acceptance, "hashes", None)
    if schedule is not None:
        previous = session["report"] if session else {}
        if previous.get("acceptance_source_hashes") == report["acceptance_source_hashes"]:
            schedule.history.update({tag: history for tag, history in previous.get("case_repairs", {}).items()
                                     if tag in schedule.cases})
        report.update(case_repairs=schedule.history, case_repair_limit=schedule.repair_limit)
    report["requirements"] = {rid: {"status": "UNVERIFIED"} for rid in contracts["implementation_ids"]}
    runtime_tools = {
        "node": shutil.which("node"), "npm": shutil.which("npm"),
        "playwright_module": playwright_module,
        "browser_executable": browser_executable,
        **({"oracle_harness": oracle_harness_ready} if oracle_harness_ready else {}),
    }
    messages = [{"role": "user", "content": json.dumps({
        "requirement_contracts": contracts, "application_root": str(output),
        "input_root": "input/", "platform": sys.platform,
        "budget": {"max_steps": max_steps, "initial_steps": initial_steps, "seconds": time_budget},
        "frozen_acceptance": frozen_acceptance,
        "runtime_tools": runtime_tools,
        "files": [] if resume else sorted(p.relative_to(output).as_posix() for p in output.rglob("*")
                        if p.is_file() and not any(part in {"node_modules", ".arc", ".git", "dist"}
                                                 for part in p.relative_to(output).parts)),
    }, ensure_ascii=False)}]
    if session is not None:
        current_context = json.loads(messages[0]["content"])
        messages = [*session["messages"], {"role": "user", "content": json.dumps({
            "resume_context": current_context,
            "instruction": "Continue from the saved observations. Inspect any partially applied action. "
                "Use verify for the supplied independent acceptance and repair actual application failures.",
        }, ensure_ascii=False)}]
        previous = session["report"]
        report["previous_runs"] = [*previous.get("previous_runs", []),
            {key: previous.get(key) for key in ("status", "steps", "elapsed_seconds", "usage", "framework")}]
    trajectory = arc / "react-trajectory.jsonl"
    if not resume:
        trajectory.write_text("", encoding="utf-8")

    def save_session():
        save_json(session_path, {"source_sha256": contracts["source_sha256"],
            "requirement_sha256": contracts["requirement_sha256"], "messages": messages, "report": report})

    def record(event):
        with trajectory.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")

    def prepare_trial(repair, actions):
        if not repair or not any(isinstance(action, dict) and action.get("tool") in {"write", "replace", "run"}
                                 for action in actions):
            return None
        tag = repair["selection_tag"]
        baseline = verified_cases.get(tag)
        if baseline is None or verified_source is None or workspace.implementation_fingerprint() != verified_source:
            return None
        case, result = baseline
        target = schedule.cases[tag]
        location = case.get("plan_failure") or {}
        step_number = (location.get("step") or {}).get("number")
        if (case.get("status") != "FAILED" or location.get("source") != target["source"]
                or not isinstance(step_number, int) or not 1 <= step_number <= target["step_count"]):
            return None
        passed_tags = [key for key, (item, _) in verified_cases.items() if item.get("status") == "PASSED"]
        guards = schedule.repair_guards(tag, location["step"], passed_tags, contracts["ui_declarations"])
        try:
            checkpoint = workspace.repair_checkpoint()
        except (OSError, ValueError) as error:
            print(f"[REPAIR] Checkpoint unavailable: {error}", flush=True)
            return None
        return {"tag": tag, "guards": guards, "passed_tags": passed_tags, "baseline": result, "failure": location,
                "source": verified_source, "checkpoint": checkpoint, "revision": workspace.revision}

    def restore_trial():
        if trial is None or trial.get("settled"):
            return
        try:
            workspace.restore_repair(trial["checkpoint"])
        except (OSError, ValueError, RuntimeError) as error:
            report.update(status="REPAIR_RESTORE_FAILED", repair_restore_error=str(error))
            raise
        workspace.revision = trial["revision"]
        trial["settled"] = True

    def judge_trial(step, result):
        decision = assess_repair(trial, result)
        schedule.record_trial(trial["tag"], decision["outcome"])
        current = workspace.repair_checkpoint()
        changed = {}
        for path in sorted(current.keys() | trial["checkpoint"].keys()):
            old, new = trial["checkpoint"].get(path), current.get(path)
            if old == new or "dist" in path.parts:
                continue
            changed[path.as_posix()] = {
                key: sha256(entry[1]).hexdigest() if entry and entry[1] is not None else None
                for key, entry in (("before_sha256", old), ("after_sha256", new))
            }
        event = {"step": step, "case": schedule.cases[trial["tag"]]["title"], "selection_tag": trial["tag"],
                 "changed_files": changed, **decision}
        if decision["outcome"] == "rolled_back":
            restore_trial()
        else:
            trial["settled"] = True
        report.setdefault("repair_trials", []).append(event)
        record({"repair_trial": event})
        print(f"[REPAIR] {decision['outcome']} | {event['case']}", flush=True)
        return event

    def remember_cases(evidence, result):
        nonlocal verified_source
        if evidence.get("kind") not in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}:
            return
        source = workspace.implementation_fingerprint()
        if source != verified_source:
            verified_source = source
            verified_cases.clear()
        for case in evidence.get("cases", []):
            if case.get("selection_tag") in schedule.cases and case.get("status") in {"PASSED", "FAILED"}:
                verified_cases[case["selection_tag"]] = (case, result)

    def actions_with_verification(actions, observations, step, repair):
        """Return to frozen evidence when the agent keeps probing after an assertion failure."""
        nonlocal diagnostic_source, diagnostic_rounds
        yield from ((action, False) for action in actions)
        if contract_audit_active:
            if audit_due(step):
                yield {"tool": "verify", "summary": "Controller check at the contract audit budget"}, True
            return
        if (report["status"] != "RUNNING" or not observations
                or any(obs["tool"] in {"verify", "finish"} and "passed" in obs["result"] for obs in observations)
                or monotonic() >= deadline):
            return
        if trial is not None and workspace.implementation_fingerprint() != trial["source"]:
            yield {"tool": "verify", "summary": "Controller check of repair changes"}, True
            return
        if repair and repair["round"] == repair["limit"]:
            print(f"[VERIFY] Repair budget used for {repair['case']}; continuing frozen checks.", flush=True)
            yield {"tool": "verify", "summary": "Controller check at the repair budget"}, True
            return
        if diagnostic_source is None:
            return
        current_source = workspace.implementation_fingerprint()
        if current_source != diagnostic_source:
            diagnostic_source, diagnostic_rounds = current_source, 0
            return
        diagnostic_rounds += 1
        limit = LOCATED_FAILURE_ROUND_LIMIT if diagnostic_case else DIAGNOSTIC_ROUND_LIMIT
        if diagnostic_rounds >= limit:
            event = {"step": step, "diagnostic_rounds": diagnostic_rounds}
            report.setdefault("automatic_verifications", []).append(event)
            record({"automatic_verification": event})
            print(f"[VERIFY] Controller rechecking after {diagnostic_rounds} rounds without implementation changes.",
                  flush=True)
            yield {"tool": "verify", "summary": "Controller recheck after diagnostics"}, True

    def audit_due(step):
        return step >= min(contract_audit_started_step + (2 if followup_tags else 3), hard_step_limit)

    def replay_shared_state(step, evidence, build, audit_ready):
        """Probe whether passing frozen cases still pass when one fresh database outlives each case."""
        checks = report.get("shared_state_checks", [])
        if len(checks) >= (3 if followup_tags else 2) or (not checks and not audit_ready):
            return []
        source = workspace.implementation_fingerprint()
        if checks and (not checks[-1]["located_failures"] or not source or any(c["source"] == source for c in checks)):
            return []
        cases = evidence.get("cases", [])
        passed_tags = list(dict.fromkeys(
            case["selection_tag"] for case in cases
            if case.get("status") == "PASSED" and case.get("selection_tag")
        ))
        if len(passed_tags) < 2:
            return []
        duration = evidence.get("stats", {}).get("duration", 0) / 1000
        if not duration:
            return []
        reuse_build = bool(build and build[1] is not None)
        timeout = min(420, max(75, 1.35 * duration + 15))
        required_reserve = 240 if not checks else 5
        if deadline - monotonic() < timeout + required_reserve:
            report["shared_state_skip_reason"] = "Insufficient time for shared replay and the remaining audit"
            return []
        shared_selection = None if len(passed_tags) == len(cases) else passed_tags

        def use_shared_server(url, artifacts, remaining):
            return acceptance(url, artifacts, remaining, selection=shared_selection, exhaustive=True)

        tick = monotonic()
        try:
            outcome = startup_check(output, timeout, acceptance=use_shared_server, reuse_build=reuse_build)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            outcome = {"passed": False, "stage": "tool", "error": str(error)}
        extra = outcome.get("acceptance", {})
        status = extra.get("kind") or outcome.get("stage", "VERIFICATION_ERROR")
        passed_tag_set = set(passed_tags)
        replayed = [case for case in extra.get("cases", []) if case.get("selection_tag") in passed_tag_set]
        replay_passes = {case["selection_tag"] for case in replayed if case.get("status") == "PASSED"}
        replay_failures = {case["selection_tag"] for case in replayed if case.get("status") == "FAILED"}
        complete = (status in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}
                    and len(replayed) == len(passed_tags)
                    and replay_passes | replay_failures == passed_tag_set
                    and (status == "ASSERTION_FAILURE") == bool(replay_failures))
        failures = [case for case in extra.get("cases", []) if case.get("status") == "FAILED"
                    and case.get("selection_tag") in passed_tag_set and case.get("plan_failure")]
        if status != "ASSERTION_FAILURE":
            failures = []
        path = arc / "verification" / f"shared-{uuid4().hex[:12]}.json"
        save_json(path, outcome)
        entry = {"step": step, "source": source, "status": status, "located_failures": len(failures),
                 "complete": complete, "failed_tags": sorted(replay_failures),
                 "selected_passing": len(passed_tags), "build_reused": reuse_build, "seconds": monotonic() - tick,
                 "report_path": path.relative_to(output).as_posix()}
        shared_history.append(([case["selection_tag"] for case in replayed],
                               {case["selection_tag"]: case for case in failures}))
        report.setdefault("shared_state_checks", []).append(entry)
        record({"shared_state_check": entry})
        print(f"[VERIFY] Shared state | {status} | {len(failures)} previously passing cases failed", flush=True)
        return [compact_failed_case(case) for case in failures[:4]]

    def apply_acceptance_requirements(evidence):
        for rid in report["requirements"]:
            item = evidence.get("requirements", {}).get(rid, {"status": "UNVERIFIED"})
            if rid in uncovered_requirements and item["status"] == "PASSED":
                item = {**item, "status": "UNVERIFIED"}
            report["requirements"][rid] = item

    def audit_snapshot(result, status, verified, summary, stall=None):
        try:
            checkpoint = workspace.repair_checkpoint()
        except (OSError, ValueError):
            return None
        passing = {c["selection_tag"] for c in result["acceptance"].get("cases", [])
                   if c.get("status") == "PASSED" and c.get("selection_tag")}
        return {"checkpoint": checkpoint, "passing_tags": passing, "status": status,
                "behavior_verified": verified, "summary": summary,
                "requirements": copy.deepcopy(report["requirements"]), "checks": result,
                "verification_stall": stall}

    def restore_audit_snapshot(outcome, *, preserve_status=False):
        if workspace.repair_checkpoint() != verified_full_snapshot["checkpoint"]:
            workspace.restore_repair(verified_full_snapshot["checkpoint"])
            report["restored_verified_snapshot"] = True
        for key in ("behavior_verified", "summary", "requirements", "checks", "verification_stall"):
            if key == "verification_stall" and verified_full_snapshot.get(key) is None:
                report.pop(key, None)
            else:
                report[key] = copy.deepcopy(verified_full_snapshot[key])
        if not preserve_status:
            report["status"] = verified_full_snapshot["status"]
        report["contract_audit_outcome"] = outcome

    def check_audit_candidate(step, remaining, summary):
        nonlocal contract_audit_active, verified_full_snapshot, contract_audit_started_step, followup_tags
        if workspace.repair_checkpoint() == verified_full_snapshot["checkpoint"]:
            restore_audit_snapshot({"outcome": "unchanged"})
            contract_audit_active = False
            record({"contract_audit_outcome": report["contract_audit_outcome"]})
            return report["checks"]
        candidate = startup_check(output, remaining, acceptance=acceptance, exhaustive=True)
        cand_ev = candidate.get("acceptance") or {}
        cand_kind = cand_ev.get("kind")
        statuses = {case.get("selection_tag"): case.get("status") for case in cand_ev.get("cases", [])}
        passing = {tag for tag, st in statuses.items() if st == "PASSED"}
        healthy = all(candidate.get(k) is True for k in ("build", "health", "page"))
        settled = cand_kind in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}
        complete_inventory = not any(statuses.get(tag) not in {"PASSED", "FAILED"} for tag in schedule.cases)
        monotonic_ok = verified_full_snapshot["passing_tags"] <= passing
        reason = ("All baseline passes preserved" if healthy and settled and complete_inventory and monotonic_ok
                  else "Build, health, or page check failed" if not healthy
                  else f"Acceptance did not settle: {cand_kind}" if not settled
                  else "Frozen case inventory is incomplete" if not complete_inventory
                  else "A previously passing frozen case regressed")
        prior_shared = report.get("contract_audit", {}).get("shared_state_failures") or []
        shared_ok = True
        if healthy and settled and complete_inventory and monotonic_ok and prior_shared:
            # The model sees up to four examples. Compare the full replay by case identity.
            replay_shared_state(step, cand_ev, workspace.build_snapshot(), True)
            shared_checks = report.get("shared_state_checks", [])
            if shared_checks and shared_checks[-1]["status"] == "TEST_SUITE_CHANGED":
                shared_ok = False
                cand_kind = "TEST_SUITE_CHANGED"
                reason = "Frozen acceptance files changed during shared check"
            elif len(shared_checks) != (3 if followup_tags else 2) or not all(check["complete"] for check in shared_checks):
                shared_ok = False
                reason = "Shared-state comparison incomplete"
            elif ((verified_full_snapshot["passing_tags"] - set(shared_checks[-2]["failed_tags"]))
                  & set(shared_checks[-1]["failed_tags"])):
                shared_ok = False
                reason = "New shared-state failures"
            elif followup_tags:
                rejection = followup_rejection(*shared_history[-2:], followup_tags, shared_checks[-1]["failed_tags"])
                if rejection:
                    shared_ok, reason = False, rejection
        ok = healthy and settled and complete_inventory and monotonic_ok and shared_ok
        outcome = {"outcome": "committed" if ok else "rolled_back", "reason": reason,
                   "passing_tags": sorted(passing)}
        if ok:
            apply_acceptance_requirements(cand_ev)
            passed = cand_kind == "ACCEPTANCE_PASSED"
            verified = passed and all(item["status"] == "PASSED" for item in report["requirements"].values())
            status = ("ACCEPTANCE_PASSED" if verified else "PARTIAL_ACCEPTANCE_PASSED") if passed else "VERIFICATION_STALLED"
            report.update(status=status, behavior_verified=verified, summary=summary, checks=candidate,
                          contract_audit_outcome=outcome)
            report.pop("verification_stall", None)
            if status == "VERIFICATION_STALLED":
                path = arc / "verification" / f"audit-stall-{uuid4().hex[:12]}.json"
                save_json(path, candidate)
                fb = verification_feedback(candidate, deferred_tags=schedule.deferred())
                report["verification_stall"] = {
                    "deferred_cases": [case["selection_tag"] for case in cand_ev.get("cases", [])
                                       if case.get("status") == "FAILED"],
                    "feedback": {**fb, "report_path": path.relative_to(output).as_posix()},
                }
        else:
            infra_err = cand_kind in {"CHECK_ENVIRONMENT_ERROR", "TEST_SUITE_ERROR", "TEST_SUITE_CHANGED", "CHECK_TIMEOUT"}
            if infra_err:
                report["status"] = cand_kind
            outcome["candidate_checks"] = candidate
            restore_audit_snapshot(outcome, preserve_status=infra_err)
        record({"contract_audit_outcome": report["contract_audit_outcome"]})
        # A shared setup fix may expose a second common failure. Preserve the
        # accepted candidate as the rollback point for one bounded follow-up.
        if (ok and len(shared_history) == 2 and not followup_tags
                and shared_history[0][0] == shared_history[1][0]
                and step + 2 <= step_limit
                and deadline - monotonic() >= 240 + shared_checks[-1]["seconds"] + cand_ev["stats"]["duration"] / 1000):
            group = shared_progress(shared_history[0][1], shared_history[1][1])
            if group:
                saved = audit_snapshot(candidate, status, verified, summary, report.get("verification_stall"))
                if saved is not None:
                    verified_full_snapshot = saved
                    followup_tags = group
                    contract_audit_started_step = step
                    finding = {"advanced_cases": len(group), "shared_state_failures": [
                        compact_failed_case(shared_history[1][1][tag]) for tag in group[:2]]}
                    report.update(status="RUNNING", behavior_verified=False, shared_followup=finding)
                    record({"step": step, "shared_followup": finding})
                    return {**candidate, "contract_audit": finding}
        contract_audit_active = False
        return report["checks"]

    def scheduled_check(step, reuse, failed_case=None):
        """Advance through green focused checks without asking the model to verify again."""
        last_trial = None
        while True:
            checking_trial = (trial is not None and not trial.get("settled")
                              and workspace.implementation_fingerprint() != trial["source"])
            if checking_trial and not trial.get("impact_checked"):
                trial["impact_checked"] = True
                if known_labels:
                    touched = touched_ui_labels(trial["checkpoint"], workspace.repair_checkpoint(), known_labels)
                    key = schedule.impact_guard(trial["tag"], touched, trial["passed_tags"], impact_declarations)
                    if key is not None and key not in trial["guards"]:
                        trial["guards"] = [key, *trial["guards"][:1]]
            mode, tags = (("targeted", [trial["tag"], *trial["guards"]]) if checking_trial else
                          schedule.choose() if step < hard_step_limit else ("full", None))
            replay = not checking_trial and mode == "targeted" and failed_case in tags
            if replay:
                tags = [failed_case]
            failed_case = None
            before = workspace.build_snapshot() if tags else None
            remaining = deadline - monotonic()
            if remaining <= 0:
                return {"passed": False, "stage": "budget", "error": "Time budget exhausted before verification"}
            exhaustive = mode == "full" and any(schedule.exhausted(tag) for tag in schedule.history)
            # Let every selected branch contribute evidence before choosing the first repair.
            options = {"exhaustive": True} if exhaustive or mode == "sample" else {}
            result = startup_check(output, remaining, acceptance=acceptance, reuse_build=reuse, selection=tags, **options)
            evidence = result.get("acceptance", {})
            if checking_trial:
                last_trial = judge_trial(step, result)
            rejected = checking_trial and last_trial["outcome"] == "rolled_back"
            schedule.observe(evidence, retain=not rejected, mode=mode)
            selection = {"mode": mode, **evidence.get("selection", {}), "deferred": len(schedule.deferred())}
            if exhaustive:
                selection["exhaustive"] = True
            result.update(verification_selection=selection, build_reused=reuse)
            report["build_reuse_count"] = report.get("build_reuse_count", 0) + int(reuse)
            event = {"step": step, **selection, "result": evidence.get("kind", result.get("stage")),
                     "browser_seconds": evidence.get("stats", {}).get("duration", 0) / 1000,
                     "build_reused": reuse}
            if replay:
                event["frozen_replay"] = tags[0]
            report.setdefault("verification_schedule", []).append(event)
            record({"verification": event})
            replay_note = f" | frozen replay: {schedule.cases[tags[0]]['title']}" if replay else ""
            print(f"[VERIFY] {mode} | {selection.get('executed', 0)}/{selection.get('selected', 0)} executed"
                  f" | {selection['deferred']} deferred | {event['browser_seconds']:.1f}s browser{replay_note}", flush=True)
            if rejected and evidence.get("kind") != "TEST_SUITE_CHANGED":
                if schedule.exhausted(trial["tag"]):
                    reuse = False
                    continue
                return {**trial["baseline"], "repair_trial": last_trial, "reused_repair_baseline": trial["tag"]}
            if last_trial:
                result["repair_trial"] = last_trial
            if not rejected:
                remember_cases(evidence, result)
            failed_tags = [case.get("selection_tag") for case in evidence.get("cases", [])
                           if case.get("status") == "FAILED"]
            exhausted_failures = (evidence.get("kind") == "ASSERTION_FAILURE" and bool(failed_tags)
                                  and all(tag in schedule.cases and schedule.exhausted(tag) for tag in failed_tags))
            if mode == "full" or not evidence or (not result.get("passed") and not exhausted_failures):
                return result
            after = workspace.build_snapshot() if before else None
            reuse = bool(after and before[0] == after[0] and after[1] is not None
                         and (not reuse or after == before))

    try:
        if install:
            before = monotonic()
            setup = workspace.execute({"tool": "run", "argv": ["npm", "install", "--include=dev", "--no-audit", "--no-fund"],
                                       "timeout": 600}, timeout=deadline-monotonic())
            report["setup_seconds"] = monotonic() - before
            record({"setup": setup})
            messages.append({"role": "user", "content": json.dumps({"dependency_install": setup})})
        model = model or ConversationModel()
        report["model"] = {key: getattr(model, key, None) for key in ("name", "reasoning")}
        report["absolute_max_steps"] = hard_step_limit
        for step in itertools.count(1):
            if step > hard_step_limit:
                break
            if step > step_limit:
                passed = sum(item["status"] == "PASSED" for item in report["requirements"].values())
                if max_steps is not None or (workspace.revision <= progress_revision and passed <= progress_passed):
                    break
                progress_revision, progress_passed = workspace.revision, passed
                step_limit = min(step_limit + initial_steps, hard_step_limit)
                record({"extended_steps": step_limit, "revision": progress_revision, "passed_requirements": passed})
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            report["steps"] = step
            preflight = resume and step == 1
            repair = (schedule.begin_repair()
                      if schedule is not None and not preflight and not contract_audit_active else None)
            request_messages = messages
            if repair:
                record({"step": step, "repair_attempt": repair})
                payload = json.loads(messages[-1]["content"])
                payload["repair_focus"] = repair
                messages[-1] = {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}
                tag = repair["selection_tag"]
                verified = verified_cases.get(tag)
                if verified and verified[0].get("status") == "FAILED":
                    context = repair_context(raw, schedule.cases[tag], verified[0].get("plan_failure") or {},
                                             declaration_index)
                    if context:
                        # Reuse the original history on the next call. Do not accumulate source excerpts.
                        payload["repair_focus"] = {**repair, **context}
                        request_messages = [*messages[:-1], {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
                print(f"[REPAIR] {repair['case']} | {repair['round']}/{repair['limit']}", flush=True)
            before = monotonic()
            try:
                if preflight:
                    reply, usage = {"progress": "Controller checking resumed application", "actions": [{"tool": "verify"}]}, {}
                else:
                    with model_display(f"Implementation step {step}", detailed=model_log):
                        reply, usage = model.generate(request_messages, remaining)
            except (APIConnectionError, TimeoutError) as error:
                if not (contract_audit_active and followup_tags):
                    raise
                restore_audit_snapshot({"outcome": "rolled_back", "reason": type(error).__name__})
                contract_audit_active = False
                record({"contract_audit_outcome": report["contract_audit_outcome"]})
                break
            except ValueError as error:
                messages.append({"role": "user", "content": json.dumps({"format_error": str(error)})})
                record({"step": step, "format_error": str(error)})
                if contract_audit_active and audit_due(step):
                    reply, usage = {"progress": "Controller checking at the contract audit budget",
                                    "actions": [{"tool": "verify"}]}, {}
                elif not repair or repair["round"] < repair["limit"]:
                    continue
                else:
                    reply, usage = {"progress": "Controller checking after repair budget",
                                    "actions": [{"tool": "verify"}]}, {}
            finally:
                if not preflight:
                    report["model_seconds"] += monotonic() - before
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                report["usage"][key] = report["usage"].get(key, 0) + usage.get(key, 0)
            for parent, field in (("prompt_tokens_details", "cached_tokens"),
                                  ("completion_tokens_details", "reasoning_tokens")):
                value = (usage.get(parent) or {}).get(field)
                if isinstance(value, int):
                    report["usage"][field] = report["usage"].get(field, 0) + value
            messages.append({"role": "user" if preflight else "assistant", "content": json.dumps(reply, ensure_ascii=False)})
            record({"step": step, "origin": "controller" if preflight else "model", "reply": reply, "usage": usage})
            print(f"[REACT] {step}/{step_limit} | {monotonic()-started:.1f}s | {reply.get('progress', '')}", flush=True)
            actions = reply.get("actions")
            if actions == [] and acceptance is not None:
                actions = [{"tool": "verify"}]
            if not isinstance(actions, list) or not actions or len(actions) > 20:
                actions = [{"tool": "invalid"}]
            observations = []
            checks = [(index, action["tool"]) for index, action in enumerate(actions)
                      if isinstance(action, dict) and action.get("tool") in ("verify", "finish")]
            if checks and (len(checks) > 1 or checks[0][0] != len(actions) - 1
                           or (checks[0][1] == "finish" and len(actions) != 1)):
                observations.append({"tool": "invalid", "result": {
                    "error": "Use verify once as the last action, or finish as the only action"}})
                actions = []
            if not contract_audit_active:
                trial = prepare_trial(repair, actions)
            for action, automatic in actions_with_verification(actions, observations, step, repair):
                remaining = deadline-monotonic()
                if remaining <= 0:
                    break
                before = monotonic()
                try:
                    if not isinstance(action, dict):
                        raise ValueError("Each action must be an object")
                    if action.get("tool") in {"verify", "finish"}:
                        if not automatic and any("error" in obs["result"] or obs["result"].get("returncode", 0) != 0
                                                 for obs in observations):
                            raise ValueError("Skipped verification because a preceding action failed")
                        if contract_audit_active:
                            try:
                                result = check_audit_candidate(step, remaining, action.get("summary", ""))
                            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                                report.update(status="VERIFICATION_ERROR", error=str(error))
                                raise
                        else:
                            if checker:
                                result = checker(output, remaining)
                            else:
                                reuse = build_snapshot is not None and workspace.build_snapshot() == build_snapshot
                                build_snapshot = None
                                remaining = deadline - monotonic()
                                if remaining <= 0:
                                    raise ValueError("Time budget exhausted before verification")
                                if schedule is not None:
                                    result = scheduled_check(step, reuse, diagnostic_case if automatic else None)
                                else:
                                    result = startup_check(output, remaining, acceptance=acceptance, reuse_build=reuse)
                                    result["build_reused"] = reuse
                                    report["build_reuse_count"] = report.get("build_reuse_count", 0) + int(reuse)
                            report["checks"] = result
                            evidence = result.get("acceptance", {})
                            if schedule is not None:
                                diagnostic_rounds = 0
                                diagnostic_source = (workspace.implementation_fingerprint()
                                                     if evidence.get("kind") == "ASSERTION_FAILURE" else None)
                                diagnostic_case = next((
                                    case["selection_tag"] for case in evidence.get("cases", [])
                                    if case.get("status") == "FAILED" and case.get("selection_tag") in schedule.active()
                                    and isinstance((case.get("plan_failure") or {}).get("step", {}).get("number"), int)
                                ), None) if diagnostic_source is not None else None
                            if evidence:
                                apply_acceptance_requirements(evidence)
                            if (evidence.get("kind") in {"CHECK_ENVIRONMENT_ERROR", "TEST_SUITE_ERROR", "TEST_SUITE_CHANGED"}
                                    or (evidence.get("kind") == "CHECK_TIMEOUT"
                                        and result.get("verification_selection", {}).get("exhaustive"))):
                                report.update(status=evidence["kind"])
                            if result.get("passed") and result.get("verification_selection", {}).get("mode", "full") == "full":
                                verified = bool(evidence) and all(item["status"] == "PASSED" for item in report["requirements"].values())
                                status = "BUILD_AND_STARTUP_PASSED"
                                if evidence:
                                    status = "ACCEPTANCE_PASSED" if verified else "PARTIAL_ACCEPTANCE_PASSED"
                                if schedule is not None and checker is None and evidence:
                                    current_build = workspace.build_snapshot()
                                    if current_build and current_build[1] is not None:
                                        build_snapshot = current_build
                                    verified_full_snapshot = audit_snapshot(
                                        result, status, verified, action.get("summary", ""))
                                    audit = build_contract_audit(output, contracts, manifest, evidence)
                                    audit_budget_ok = (
                                        (step + 2 <= hard_step_limit)
                                        and (not math.isfinite(deadline) or (deadline - monotonic()) >= 240)
                                    )
                                    if verified_full_snapshot is not None:
                                        shared_failures = replay_shared_state(
                                            step, evidence, current_build, audit_budget_ok and not contract_audit_done)
                                        shared_checks = report.get("shared_state_checks", [])
                                        if shared_checks and shared_checks[-1]["status"] == "TEST_SUITE_CHANGED":
                                            status, verified = "TEST_SUITE_CHANGED", False
                                        if shared_failures:
                                            audit["shared_state_failures"] = shared_failures
                                    has_gaps = any(audit.get(key) for key in ("uncovered_requirements", "uncovered_scenarios",
                                                                            "hygiene_warnings", "shared_state_failures"))
                                    if (not contract_audit_done and verified_full_snapshot is not None
                                            and status != "TEST_SUITE_CHANGED" and has_gaps and audit_budget_ok):
                                        contract_audit_done = True
                                        contract_audit_active = True
                                        contract_audit_started_step = step
                                        step_limit = min(hard_step_limit, max(step_limit, step + 4))
                                        result["contract_audit"] = audit
                                        report["contract_audit"] = audit
                                        record({"step": step, "contract_audit": audit})
                                        print("[AUDIT] Full frozen suite passed; running one contract completeness check.", flush=True)
                                    else:
                                        report.update(status=status, behavior_verified=verified,
                                                      summary=action.get("summary", ""))
                                else:
                                    report.update(status=status,
                                                  behavior_verified=verified, summary=action.get("summary", ""))
                    elif action.get("tool") == "image":
                        from infrastructure.shared.models.vision import VisualModel
                        image_path = workspace.path(action["path"])
                        image_key = sha256(image_path.read_bytes()).hexdigest()
                        if image_key in image_cache:
                            result = image_cache[image_key]
                        else:
                            visual = VisualModel()
                            def analyze(allowance):
                                visual.client = visual.client.with_options(timeout=min(allowance, 120), max_retries=0)
                                return visual.analyze(image_path, max_attempts=1)
                            report["image_calls"] += 1
                            with model_display(f"Visual analysis {image_path.name}", detailed=model_log):
                                result = request_with_retries(analyze, remaining, report.setdefault("transport_retries", []))
                            image_cache[image_key] = result
                    else:
                        before_build = None
                        if action.get("tool") == "run":
                            build_snapshot = None
                            if action.get("argv") == ["npm", "run", "build"] and checker is None:
                                before_build = workspace.build_snapshot()
                                remaining = deadline - monotonic()
                                if remaining <= 0:
                                    raise ValueError("Time budget exhausted before build")
                        result = workspace.execute(action, timeout=remaining)
                        if before_build and result.get("returncode") == 0:
                            after_build = workspace.build_snapshot()
                            if after_build and after_build[0] == before_build[0] and after_build[1] is not None:
                                build_snapshot = after_build
                except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as error:
                    result = {"error": str(error)}
                report["tool_seconds"] += monotonic()-before
                observation = {"tool": action.get("tool") if isinstance(action, dict) else None, "result": result}
                if automatic:
                    diagnostic_rounds = 0
                    observation["origin"] = "controller"
                observations.append(observation)
                if report["status"] != "RUNNING":
                    break
            if trial is not None and not trial.get("settled"):
                if workspace.implementation_fingerprint() != trial["source"]:
                    restore_trial()
                trial = None
            record({"step": step, "observations": observations})
            model_observations = []
            for observation in observations:
                if observation["tool"] in {"verify", "finish"}:
                    result = observation["result"]
                    path = arc / "verification" / f"feedback-{uuid4().hex[:12]}.json"
                    save_json(path, result)
                    projection = result if "passed" in result else {**result, "passed": False, "stage": "tool"}
                    deferred = schedule.deferred() if schedule is not None else ()
                    feedback = verification_feedback(projection, deferred_tags=deferred)
                    # After restoring a patch, repeat only the target's baseline evidence.
                    # A fresh check may report other cases even when it follows a rollback.
                    model_feedback = feedback
                    if baseline_tag := result.get("reused_repair_baseline"):
                        model_feedback = verification_feedback(projection, only_failed_tag=baseline_tag)
                    if contract_audit := result.get("contract_audit"):
                        model_feedback = {
                            **model_feedback,
                            "passed": False,
                            "status": "CONTRACT_AUDIT_REQUIRED",
                            "contract_audit": contract_audit,
                            "instruction": (
                                "Multiple shared cases now reach the same later failure. Check prior records, "
                                "identity and required transitions against the source. Preserve valid restrictions "
                                "and existing records. Repair only a confirmed application defect, then verify. "
                                "If the test assumes empty state, finish without edits."
                                if contract_audit.get("advanced_cases") else
                                "Frozen self-tests passed. Before finishing, audit your implementation against "
                                "requirement_contracts: complete any uncovered_requirements, verify "
                                "unchecked_ui_declarations (role, accessible name, and container ownership), "
                                "resolve any hygiene_warnings, and confirm stateful workflows, validation alerts, "
                                "and reload persistence. Then call verify once to finalize."
                                + (" Shared-state findings use the same cases with prior-case data retained. "
                                   "Check whether each scenario permits that starting state, and repair confirmed "
                                   "application failures without changing the frozen tests. Keep existing persisted "
                                   "records visible when a validation or permission error is shown; never hide prior "
                                   "collection items to satisfy a negative check."
                                   if contract_audit.get("shared_state_failures") else "")
                            ),
                        }
                    observation = {**observation, "result": model_feedback}
                    failure = verification_failure_key(feedback) if schedule is None else None
                    if (report["status"] == "RUNNING" and not contract_audit_active
                            and schedule is not None and deferred and not schedule.active()
                            and result.get("verification_selection", {}).get("exhaustive")
                            and feedback.get("status") == "ASSERTION_FAILURE"):
                        stall_payload = {
                            "deferred_cases": deferred,
                            "feedback": {**feedback, "report_path": path.relative_to(output).as_posix()},
                        }
                        evidence = result.get("acceptance", {})
                        audit_budget_ok = (
                            checker is None
                            and (step + 2 <= hard_step_limit)
                            and (not math.isfinite(deadline) or (deadline - monotonic()) >= 240)
                        )
                        if not contract_audit_done and audit_budget_ok:
                            verified_full_snapshot = audit_snapshot(
                                result, "VERIFICATION_STALLED", False, observation.get("summary", ""), stall_payload)
                            if verified_full_snapshot is not None:
                                shared_failures = replay_shared_state(
                                    step, evidence, workspace.build_snapshot(), True)
                                shared_checks = report.get("shared_state_checks", [])
                                if shared_checks and shared_checks[-1]["status"] == "TEST_SUITE_CHANGED":
                                    report.update(status="TEST_SUITE_CHANGED", behavior_verified=False)
                                else:
                                    audit = build_contract_audit(output, contracts, manifest, evidence)
                                    deferred_summaries = []
                                    deferred_set = set(deferred)
                                    for case in evidence.get("cases", []):
                                        if case.get("selection_tag") not in deferred_set:
                                            continue
                                        case_failure = case.get("plan_failure") or {}
                                        step_info = case_failure.get("step")
                                        errors = case.get("errors") or []
                                        msg = (case.get("headline") or case_failure.get("headline")
                                               or (errors[0].get("message", "") if errors else ""))
                                        headline = re.sub(r"\x1b\[[0-9;]*m", "", msg).strip().partition("\n")[0]
                                        deferred_summaries.append({
                                            "title": case.get("title"),
                                            "requirement_ids": case.get("requirement_ids", []),
                                            "step": step_info.get("number") if isinstance(step_info, dict) else step_info,
                                            "headline": headline[:350],
                                        })
                                        if len(deferred_summaries) >= 8:
                                            break
                                    if shared_failures:
                                        audit["shared_state_failures"] = shared_failures
                                    has_gaps = any(audit.get(key) for key in (
                                        "uncovered_requirements",
                                        "uncovered_scenarios",
                                        "hygiene_warnings",
                                        "shared_state_failures",
                                    ))
                                    contract_audit_done = True
                                    if has_gaps:
                                        if deferred_summaries:
                                            audit["deferred_cases"] = deferred_summaries
                                        contract_audit_active = True
                                        contract_audit_started_step = step
                                        step_limit = min(hard_step_limit, max(step_limit, step + 4))
                                        report["contract_audit"] = audit
                                        record({"step": step, "contract_audit": audit})
                                        observation["result"] = {
                                            **model_feedback,
                                            "passed": False,
                                            "status": "CONTRACT_AUDIT_REQUIRED",
                                            "contract_audit": audit,
                                            "instruction": (
                                                "Frozen checks stalled with passing baseline cases preserved. Audit "
                                                "contract_audit (shared_state_failures, deferred_cases, uncovered_requirements, "
                                                "hygiene_warnings) against requirement_contracts, repair without regressing "
                                                "passing cases, and call verify once. Keep existing persisted records visible "
                                                "when a validation or permission error is shown; never hide prior collection "
                                                "items to satisfy a negative check."
                                            ),
                                        }
                                        print("[AUDIT] Verification stalled; running settled contract & shared-state audit.", flush=True)
                                    else:
                                        verified_full_snapshot = None
                        if report["status"] == "RUNNING" and not contract_audit_active:
                            report.update(status="VERIFICATION_STALLED", verification_stall=stall_payload)
                            record({"step": step, "verification_stall": report["verification_stall"]})
                            print("[REACT] Frozen acceptance still fails for cases with no remaining repair rounds.", flush=True)
                    elif schedule is None and failure is not None and all(
                            result.get(key) is True for key in ("build", "health", "page")):
                        current_failure = (workspace.revision, failure)
                        repeated_verifications = repeated_verifications + 1 if current_failure == last_failure else 1
                        last_failure = current_failure
                        if repeated_verifications >= 3:
                            report.update(status="VERIFICATION_STALLED",
                                verification_stall={"consecutive_checks": repeated_verifications,
                                                    "workspace_revision": workspace.revision,
                                                    "feedback": {**feedback, "report_path": path.relative_to(output).as_posix()}})
                            record({"step": step, "verification_stall": report["verification_stall"]})
                            print("[REACT] Stopping after three identical acceptance failures on an unchanged application.", flush=True)
                    else:
                        last_failure, repeated_verifications = None, 0
                elif observation["tool"] == "run":
                    # A command can modify application files outside the tracked write tools.
                    last_failure, repeated_verifications = None, 0
                model_observations.append(observation)
            messages.append({"role": "user", "content": json.dumps({"observations": model_observations,
                "remaining_steps": step_limit-step, "remaining_seconds": round(max(0, deadline-monotonic())) if math.isfinite(deadline) else None},
                ensure_ascii=False)})
            save_json(arc / "react-report.json", report)
            save_session()
            if report["status"] != "RUNNING":
                break
        if report["status"] == "RUNNING":
            report["status"] = "TIME_LIMIT" if monotonic() >= deadline else "STEP_LIMIT"
    except BaseException as error:
        report.update(status="INTERRUPTED" if isinstance(error, KeyboardInterrupt) else "FAILED", error=str(error))
        raise
    finally:
        if trial is not None and not trial.get("settled") and workspace.implementation_fingerprint() != trial["source"]:
            try:
                restore_trial()
            except (OSError, ValueError, RuntimeError):
                pass
        if (contract_audit_active and verified_full_snapshot is not None
                and report["status"] not in {"ACCEPTANCE_PASSED", "PARTIAL_ACCEPTANCE_PASSED"}):
            audit_status = report["status"]
            report["contract_audit_stop_status"] = audit_status
            try:
                restore_audit_snapshot(
                    {"outcome": "rolled_back", "reason": audit_status},
                    preserve_status=audit_status not in {"TIME_LIMIT", "STEP_LIMIT", "VERIFICATION_STALLED"},
                )
            except (OSError, ValueError, RuntimeError) as restore_error:
                report["verified_snapshot_restore_error"] = str(restore_error)
        for relative in created_scratch:
            scratch_path = output / relative
            try:
                if not scratch_path.is_symlink() and scratch_path.is_file():
                    scratch_path.unlink()
            except OSError:
                pass
        if created_scratch and not scripts_dir_existed:
            scripts_dir = output / "scripts"
            try:
                if scripts_dir.is_dir() and not any(scripts_dir.iterdir()):
                    scripts_dir.rmdir()
            except OSError:
                pass
        events = getattr(model, "transport_events", None)
        if isinstance(events, list):
            report["transport_retries"] = [*report.get("transport_retries", []), *events]
        report["elapsed_seconds"] = monotonic()-started
        report["total_elapsed_seconds"] = report["elapsed_seconds"] + sum(
            item.get("elapsed_seconds", 0) or 0 for item in report.get("previous_runs", []))
        save_json(arc / "react-report.json", report)
        save_session()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("-o", "--output-dir", required=True, type=Path)
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--time-budget", type=float, default=None)
    parser.add_argument("--skip-install", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--acceptance-dir", type=Path)
    parser.add_argument("--playwright-cli", type=Path)
    parser.add_argument("--browser-channel")
    parser.add_argument("--model-log", action="store_true", help="Show detailed model input/output previews")
    args = parser.parse_args()
    acceptance = None
    if args.acceptance_dir:
        if not args.playwright_cli:
            parser.error("--acceptance-dir requires --playwright-cli")
        if args.acceptance_dir.resolve().is_relative_to(args.output_dir.resolve()):
            parser.error("Acceptance sources must be outside the application")
        acceptance = BrowserSuite(args.acceptance_dir, args.playwright_cli, channel=args.browser_channel)
    report = run(args.requirements, args.output_dir, max_steps=args.max_steps,
                 time_budget=args.time_budget, install=not args.skip_install, acceptance=acceptance, resume=args.resume,
                 model_log=args.model_log)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] in {"BUILD_AND_STARTUP_PASSED", "ACCEPTANCE_PASSED"} else 1)


if __name__ == "__main__":
    main()
