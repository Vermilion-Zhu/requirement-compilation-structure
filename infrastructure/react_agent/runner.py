"""Run with python -m infrastructure.react_agent.runner INPUT -o APPLICATION."""

import argparse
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

from infrastructure.react_agent.batch_control import BatchControl, POLICY
from infrastructure.react_agent.obligations import (
    INVALID_EVIDENCE, incoming_obligations, record_evidence, regression_cases,
)
from infrastructure.react_agent.planning import batch_contract_context
from infrastructure.react_agent.prompt import INSTRUCTIONS
from infrastructure.react_agent.provenance import fingerprint as framework_fingerprint
from infrastructure.react_agent.requirements import compile_requirements
from infrastructure.react_agent.test_plan import FailureReview
from infrastructure.react_agent.tools import Workspace
from infrastructure.shared.models.text import TextModel, parse_json_object, reasoning_arguments
from infrastructure.shared.project.initialize import initialize_project
from infrastructure.utils.files import save_json
from infrastructure.utils.processes import capture_process, npm_command, start_process, stop_process


def request_with_retries(request, timeout, events):
    started = monotonic()
    for attempt in range(3):
        remaining = timeout - (monotonic() - started)
        try:
            return request(remaining)
        except Exception as error:
            cause = error
            transient = False
            status = None
            while cause is not None:
                status = getattr(cause, "status_code", None)
                transient = isinstance(cause, APIConnectionError) or status in {408, 409, 429} or (isinstance(status, int) and status >= 500)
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
                           "status_code": status, "backoff_seconds": delay})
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


def _transition_cache(metrics):
    """Count only the first reported request following each in-session batch transition."""
    requests = [batch["first_request_usage"] for batch in metrics.values()
                if batch.get("after_transition") and "first_request_usage" in batch]
    measured = [usage for usage in requests if "cached_tokens" in usage
                and 0 <= usage["cached_tokens"] <= usage["prompt_tokens"] and usage["prompt_tokens"] > 0]
    prompt = sum(usage["prompt_tokens"] for usage in measured)
    cached = sum(usage["cached_tokens"] for usage in measured)
    return {"requests": len(requests), "missing_usage": len(requests) - len(measured),
            "zero_hits": sum(usage["cached_tokens"] == 0 for usage in measured),
            "prompt_tokens": prompt, "cached_tokens": cached, "uncached_tokens": prompt - cached,
            "hit_rate": cached / prompt if prompt else None}


def _run_acceptance(acceptance, url: str, artifacts: Path, timeout: float, cases=None, run_all_cases=False) -> dict:
    """Call a suite with an optional case selection; plain callables keep the old signature."""
    if cases is None:
        if run_all_cases:
            try:
                return acceptance(url, artifacts, timeout, run_all_cases=True)
            except TypeError as error:
                if "unexpected keyword argument 'run_all_cases'" not in str(error):
                    raise
        return acceptance(url, artifacts, timeout)
    if run_all_cases:
        try:
            return acceptance(url, artifacts, timeout, cases=cases, run_all_cases=True)
        except TypeError as error:
            if "unexpected keyword argument 'run_all_cases'" not in str(error):
                raise
    try:
        return acceptance(url, artifacts, timeout, cases=cases)
    except TypeError as error:
        if "cases" not in str(error):
            raise
        return acceptance(url, artifacts, timeout)


def startup_check(output: Path, timeout: float, *, acceptance=None, cases=None, run_all_cases=False,
                  build_cache=None) -> dict:
    """Check the actual build and a temporary server, cleaning up its entire tree."""
    if not math.isfinite(timeout):
        manifest = getattr(acceptance, "manifest", None) or {}
        selected = manifest.get("cases", [])
        if cases is not None:
            chosen = set(cases)
            selected = [case for case in selected if case.get("title") in chosen]
        timeout = 360 + sum(30 + 2 * case.get("step_count", 0) for case in selected)
    started = monotonic()
    bind = getattr(acceptance, "for_application", None)
    if callable(bind):
        acceptance = bind(output)
    if build_cache:
        build = build_cache.build(min(timeout, 300))
    else:
        build = capture_process([*npm_command(), "run", "build"], cwd=output, timeout=min(timeout, 300),
                                env={"OPENAI_API_KEY": "", "VISUAL_API_KEY": "", "DEEPSEEK_API_KEY": ""})
    if build["returncode"]:
        return {"passed": False, "build": build["output"]}
    remaining = timeout - (monotonic() - started)
    if remaining <= 0:
        return {"passed": False, "error": "Time budget exhausted after build"}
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
                    with opener.open(url + "/api/health", timeout=min(2, max(.1, deadline-monotonic()))) as response:
                        healthy = response.status == 200 and json.load(response).get("status") == "ok"
                    with opener.open(url + "/", timeout=min(2, max(.1, deadline-monotonic()))) as response:
                        page = response.status == 200 and b"<html" in response.read().lower()
                    result = {"passed": healthy and page, "build": True, "health": healthy, "page": page}
                    if build_cache:
                        result["build_reused"] = build.get("build_reused", False)
                    if result["passed"] and acceptance:
                        result["acceptance"] = _run_acceptance(acceptance, url, artifacts,
                            max(.1, timeout-(monotonic()-started)), cases=cases, run_all_cases=run_all_cases)
                        result["passed"] = result["acceptance"]["passed"]
                    return result
                sleep(.1)
            return {"passed": False, "error": log.read_text(encoding="utf-8", errors="replace")[-6000:]}
        finally:
            stop_process(process)


def run(requirements: Path, output: Path, *, model=None, max_steps=None, time_budget=None,
        install=True, checker=None, acceptance=None, resume=False, plan=None, review_model=None) -> dict:
    """Build in one conversation. Every failure remains an observation or explicit status."""
    if (max_steps is not None and max_steps < 1) or (time_budget is not None and time_budget <= 0):
        raise ValueError("max_steps and time_budget must be positive")
    requirements, output = requirements.resolve(), output.resolve()
    if output == requirements or output.is_relative_to(requirements) or requirements.is_relative_to(output):
        raise ValueError("Input and output directories must be separate")
    raw, contracts = compile_requirements(requirements)
    requirements_count = len(contracts["implementation_ids"])
    scenarios_count = sum(len(c.get("scenarios", [])) for c in contracts["contracts"] if isinstance(c.get("scenarios"), list))
    initial_steps = max(1, 2 * requirements_count + scenarios_count)
    step_limit = max_steps if max_steps is not None else initial_steps
    progress_revision = 0
    progress_passed = 0
    manifest = getattr(acceptance, "manifest", None)
    if isinstance(manifest, dict):
        fingerprint = "requirement_sha256" if manifest.get("requirement_sha256") else "source_sha256"
        if manifest.get(fingerprint) and manifest[fingerprint] != contracts[fingerprint]:
            raise ValueError("Acceptance suite was compiled for different requirements")
    session_path = output / ".arc/react-session.json"
    session = None
    if resume:
        session = json.loads(session_path.read_text(encoding="utf-8"))
        fingerprint = "requirement_sha256" if session.get("requirement_sha256") else "source_sha256"
        if session[fingerprint] != contracts[fingerprint]:
            raise ValueError("Requirement source changed; start a new conversation for the new input")
    started = monotonic()
    deadline = started + time_budget if time_budget is not None else math.inf
    initialize_project(output)
    arc = output / ".arc"
    arc.mkdir(exist_ok=True)
    save_json(arc / "requirements.json", raw)
    save_json(arc / "requirement-contracts.json", contracts)
    workspace = Workspace(output, requirements, reuse_builds=bool(plan))
    image_cache = {}
    playwright_module = None
    if acceptance is not None and getattr(acceptance, "cli", None):
        driver = acceptance.cli.parents[2] / "playwright/index.mjs"
        if driver.is_file():
            playwright_module = driver.as_uri()
    report = {"status": "RUNNING", "steps": 0, "model_seconds": 0., "tool_seconds": 0.,
              "usage": {}, "image_calls": 0, "behavior_verified": False}
    version = framework_fingerprint(INSTRUCTIONS)
    save_json(arc / "framework-manifest.json", version)
    (arc / "react-instructions.txt").write_text(INSTRUCTIONS, encoding="utf-8")
    report["framework"] = {key: value for key, value in version.items() if key != "files"}
    report["input"] = {key: contracts[key] for key in ("source_sha256", "requirement_sha256")}
    report["acceptance_source_hashes"] = getattr(acceptance, "hashes", None)
    report["requirements"] = {rid: {"status": "UNVERIFIED"} for rid in contracts["implementation_ids"]}
    batches = list((plan or {}).get("batches") or []) if plan else []
    if plan and not batches:
        raise ValueError("An implementation plan needs at least one batch")
    batch_index = 0
    batch_state = None
    contract_payload = contracts
    obligations = []
    review = None
    control = None
    transition_requests = {}
    sent_contracts = set()
    if plan:
        obligations = [{**item, "last_evidence": None} for item in plan.get("obligations", [])]
        batch_state = {"source": plan.get("source", "unknown"), "current_index": 0,
            "batches": [{key: batch.get(key) for key in ("id", "requirements", "tests", "goal", "depends_on")}
                | {"status": "IN_PROGRESS" if index == 0 else "PENDING"}
                for index, batch in enumerate(batches)]}
        report["plan"] = batch_state
        report["obligations"] = obligations
        report["builds"] = workspace.build_stats
        if review_model and acceptance is not None:
            review = FailureReview(review_model, acceptance.directory, contracts)
            report["test_reviews"] = review.history
            report["review_limit"] = review.limit
        report["batch_metrics"] = {batch["id"]: {"steps": 0, "model_seconds": 0., "tool_seconds": 0.,
                                                "elapsed_seconds": 0., "usage": {}} for batch in batches}
        report["transition_cache"] = _transition_cache(report["batch_metrics"])
        report["batch_checks"] = []
        report["regression_only_failures"] = 0
        if session:
            saved = session["report"].get("plan") or {}
            if saved.get("batches") and [
                (item["id"], item["requirements"], item.get("tests"), item.get("depends_on")) for item in saved["batches"]
            ] == [(item["id"], item["requirements"], item.get("tests"), item.get("depends_on")) for item in batches]:
                batch_index = min(max(0, int(saved["current_index"])), len(batches) - 1)
                batch_state["current_index"] = batch_index
                for item, prior in zip(batch_state["batches"], saved["batches"]):
                    item.update({key: prior[key] for key in ("status", "blocked", "deferred", "entered",
                        "blocked_by", "failure", "recovery", "recovered") if key in prior})
                    if item["status"] == "PARTIAL":
                        item["status"] = "PENDING"
                    if item["status"] == "PASSED":
                        item["entered"] = True
                batch_state["batches"][batch_index]["status"] = "IN_PROGRESS"
        control = BatchControl(report)
        control.enter(0)
        contract_payload = batch_contract_context(contracts, plan, batches[batch_index])
        sent_contracts.update(item["id"] for item in contract_payload["contracts"])
        save_json(arc / "implementation-plan.json", plan)
    messages = [{"role": "user", "content": json.dumps({
        "requirement_contracts": contract_payload, "application_root": str(output),
        "input_root": "input/", "platform": sys.platform,
        "budget": {"max_steps": max_steps, "initial_steps": initial_steps, "seconds": time_budget},
        "frozen_acceptance": {"available": acceptance is not None, "run_via": "verify"},
        "runtime_tools": {"node": shutil.which("node"), "npm": shutil.which("npm"),
            "playwright_module": playwright_module,
            "browser_executable": next((str(path) for path in (
                Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
                Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
                Path(shutil.which("google-chrome") or "/usr/bin/chromium")) if path.is_file()), None)},
        "files": [] if resume else sorted(p.relative_to(output).as_posix() for p in output.rglob("*")
                        if p.is_file() and not any(part in {"node_modules", ".arc", ".git", "dist"}
                                                 for part in p.relative_to(output).parts)),
        "implementation_plan": {key: value for key, value in plan.items() if key != "obligations"} if plan else None,
        "current_batch": batches[batch_index] if plan else None,
        "incoming_obligations": incoming_obligations(obligations, batches[batch_index]["id"]) if plan else [],
        "batch_instructions": ("Implement current_batch first. verify runs its mapped frozen cases and up to two "
            "prerequisite regressions. Only the controller advances or defers batches. Follow the latest "
            "transition, preserve obligations and leave frozen tests intact.") if plan else None,
    }, ensure_ascii=False)}]
    if session is not None:
        current_context = json.loads(messages[0]["content"])
        resume_context = {"resume_context": current_context,
            "instruction": "Continue from the saved observations. Inspect any partially applied action. "
                "Use verify for the supplied independent acceptance and repair actual application failures."}
        if plan:
            resume_context["current_batch"] = batches[batch_index]
            resume_context["requirement_context_updated"] = True
        messages = [*session["messages"], {"role": "user", "content": json.dumps(resume_context, ensure_ascii=False)}]
        previous = session["report"]
        report["previous_runs"] = [*previous.get("previous_runs", []),
            {key: previous.get(key) for key in ("status", "steps", "elapsed_seconds", "usage", "framework")}]
    trajectory = arc / "react-trajectory.jsonl"
    if not resume:
        trajectory.write_text("", encoding="utf-8")

    def next_batch_context(batch):
        """Append only new source clauses. All previously sent messages stay byte-identical."""
        context = batch_contract_context(contracts, plan, batch)
        additions = [item for item in context["contracts"] if item["id"] not in sent_contracts]
        sent_contracts.update(item["id"] for item in additions)
        return {"current_batch": batch, "additional_contracts": additions,
                "incoming_obligations": incoming_obligations(obligations, batch["id"])}

    def apply_evidence(evidence, *, batch=None):
        observed = evidence.get("requirements") or {}
        targets = batch["requirements"] if batch else report["requirements"]
        for rid in targets:
            report["requirements"][rid] = observed.get(rid, {"status": "UNVERIFIED"})

    def record_batch_check(batch, stage, result, *, before, step, application_sha256,
                           selected=None, regressions=(), deferred=()):
        evidence = result.get("acceptance", {})
        if application_sha256 is not None:
            if workspace.source_fingerprint() == application_sha256:
                record_evidence(obligations, evidence, step=step, batch_id=batch["id"], stage=stage,
                                application_sha256=application_sha256, selected=selected)
            else:
                result["application_changed_during_check"] = True
                application_sha256 = None
        observed = {case["title"]: case for case in evidence.get("cases", [])}
        failures = []
        for item in incoming_obligations(obligations, batch["id"]):
            saved = item.get("last_evidence") or {}
            if (item["case"] and item["case"]["title"] in regressions and saved.get("step") == step
                    and saved.get("stage") == stage and saved.get("status") == "FAILED"):
                failures.append({key: item[key] for key in ("id", "behavior", "provider_batch",
                    "provider_requirement", "provider_source", "consumer_source", "case")})
        if failures:
            result["obligation_regressions"] = failures
        regression_only = bool(failures and batch.get("tests") and all(
            observed.get(title, {}).get("passed") is True for title in batch["tests"]))
        report["regression_only_failures"] += regression_only
        report["batch_checks"].append({"batch": batch["id"], "stage": stage, "step": step,
            "passed": bool(result.get("passed")), "cases": len(selected) if selected is not None else len(observed),
            "elapsed_seconds": monotonic() - before, "application_sha256": application_sha256,
            "regression_cases": list(regressions), "deferred_regression_cases": list(deferred),
            "regression_only_failure": regression_only, "result": result})
        if review:
            feedback = review.observe(evidence, deadline, step, stage)
            if feedback:
                result["test_review"] = feedback

    def save_session():
        if control:
            control.summary()
        save_json(session_path, {"source_sha256": contracts["source_sha256"],
            "requirement_sha256": contracts["requirement_sha256"], "messages": messages, "report": report})

    def record(event):
        with trajectory.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")

    def check_full(step, batch, fingerprint):
        before = monotonic()
        remaining = deadline - before
        if remaining <= 0:
            report["status"] = "TIME_LIMIT"
            return {"passed": False, "error": "Time budget exhausted before full acceptance"}
        full = checker(output, remaining) if checker else startup_check(output, remaining,
            acceptance=acceptance, build_cache=workspace, run_all_cases=True)
        report["checks"] = full
        record_batch_check(batch, "FULL", full, before=before, step=step, application_sha256=fingerprint)
        evidence = full.get("acceptance", {})
        if evidence:
            apply_evidence(evidence)
        control.checked(report["batch_checks"][-1], None)
        report["final_cases"] = {x["title"]: x["status"] for x in evidence.get("cases", [])}
        if evidence.get("kind") in INVALID_EVIDENCE:
            report["status"] = evidence["kind"]
        elif full.get("passed"):
            if evidence:
                control.finalize(evidence)
            else:
                control.current["status"] = "PASSED"
            report.update(status="ACCEPTANCE_PASSED" if evidence else "BUILD_AND_STARTUP_PASSED",
                behavior_verified=bool(evidence) and all(x["status"] == "PASSED" for x in report["requirements"].values()))
        elif control.failure and control.only_unresolved(control.failure["failed"]):
            control.finalize(evidence)
            report["status"] = "PARTIAL"
        else:
            control.current["status"] = "FINAL_CHECK_FAILED"
        return full

    def advance(step, reason=None, request=None):
        nonlocal batch_index, batch_transition
        batch = batches[batch_index]
        fingerprint = workspace.source_fingerprint()
        index = control.advance(step, fingerprint, reason, request)
        if index is None:
            return check_full(step, batch, fingerprint)
        batch_index = index
        next_batch = batches[index]
        next_metrics = report["batch_metrics"][next_batch["id"]]
        if not control.current.get("recovery"):
            next_metrics["after_transition"] = True
        transition_requests[step] = {"after_transition": True}
        next_metrics.setdefault("transitions", []).append(transition_requests[step])
        batch_transition = {"batch_deferred" if reason else "batch_completed": batch["id"],
            **next_batch_context(next_batch),
            "instruction": "Use this current_batch and its incoming_obligations now."}
        if control.current.get("recovery"):
            batch_transition.update(recovery=control.current["failure"], recovery_steps=POLICY["recovery_steps"])
        return {"deferred": batch["id"], "reason": reason} if reason else None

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
        batch_started = monotonic()
        visit_base = 0.
        for step in itertools.count(1):
            if step > step_limit:
                passed = sum(item["status"] == "PASSED" for item in report["requirements"].values())
                progress = (control.can_extend(step) if control else
                            workspace.revision > progress_revision or passed > progress_passed)
                if max_steps is not None or not progress:
                    break
                progress_revision, progress_passed = workspace.revision, passed
                step_limit += initial_steps
                if control:
                    control.stats["extensions"].append({"step": step, "limit": step_limit,
                                                        "last_progress": control.last_progress})
                    control.last_progress = None
                record({"extended_steps": step_limit, "revision": progress_revision, "passed_requirements": passed})
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            report["steps"] = step
            metrics = report["batch_metrics"][batches[batch_index]["id"]] if plan else None
            if metrics is not None:
                metrics["steps"] += 1
            preflight = resume and step == 1
            before = monotonic()
            try:
                if preflight:
                    reply, usage = {"progress": "Controller checking resumed application", "actions": [{"tool": "verify"}]}, {}
                else:
                    reply, usage = model.generate(messages, remaining)
            except ValueError as error:
                messages.append({"role": "user", "content": json.dumps({"format_error": str(error)})})
                record({"step": step, "format_error": str(error)})
                continue
            finally:
                if not preflight:
                    model_seconds = monotonic() - before
                    report["model_seconds"] += model_seconds
                    if metrics is not None:
                        metrics["model_seconds"] += model_seconds
                        metrics["elapsed_seconds"] = visit_base + monotonic() - batch_started
            step_usage = {}
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                step_usage[key] = usage.get(key, 0)
            for parent, field in (("prompt_tokens_details", "cached_tokens"),
                                  ("completion_tokens_details", "reasoning_tokens")):
                value = (usage.get(parent) or {}).get(field)
                if field == "cached_tokens" and value is None:
                    value = usage.get("prompt_cache_hit_tokens")
                if isinstance(value, int):
                    step_usage[field] = value
            for key, value in step_usage.items():
                report["usage"][key] = report["usage"].get(key, 0) + value
                if metrics is not None:
                    metrics["usage"][key] = metrics["usage"].get(key, 0) + value
            if metrics is not None and not preflight:
                metrics.setdefault("first_request_usage", step_usage)
                transitions = metrics.get("transitions")
                if transitions and "first_request_usage" not in transitions[-1]:
                    transitions[-1].update(first_request_usage=step_usage, step=step)
                    report["transition_cache"] = _transition_cache(transition_requests)
            messages.append({"role": "user" if preflight else "assistant", "content": json.dumps(reply, ensure_ascii=False)})
            record({"step": step, "origin": "controller" if preflight else "model", "reply": reply, "usage": usage})
            print(f"[REACT] {step}/{step_limit} | {monotonic()-started:.1f}s | {reply.get('progress', '')}", flush=True)
            actions = reply.get("actions")
            empty = actions == []
            if empty and (acceptance is not None or (control and control.failure)):
                actions = [{"tool": "verify"}]
            if not isinstance(actions, list) or not actions or len(actions) > 20:
                actions = [{"tool": "invalid"}]
            observations = []
            batch_transition = None
            checked = False

            forced_check = {"tool": "verify"}
            recovery_end = (control and control.current.get("recovery")
                            and control.turns >= POLICY["recovery_steps"] - 1)
            for action in [*actions, forced_check] if recovery_end else actions:
                if action is forced_check and (batch_transition or checked or
                        any(isinstance(o["result"], dict) and o["result"].get("unchanged_failure")
                            for o in observations)):
                    break
                remaining = deadline-monotonic()
                if remaining <= 0:
                    break
                before = monotonic()
                try:
                    if not isinstance(action, dict):
                        raise ValueError("Each action must be an object")
                    if action.get("tool") == "defer_batch":
                        if not control or len(actions) != 1:
                            raise ValueError("defer_batch requires batch mode and must be the only action")
                        error = control.request(action, workspace.source_fingerprint())
                        if error:
                            control.event(step, "DEFER_REJECTED", error=error)
                            raise ValueError(error)
                        result = advance(step, action["reason"], action)
                    elif action.get("tool") in {"verify", "finish"}:
                        if action is not forced_check and len(actions) != 1:
                            raise ValueError("Verification must be the only action")
                        batch = batches[batch_index] if plan else None
                        application_sha256 = workspace.source_fingerprint() if batch else None
                        regressions, deferred = [], []
                        subset = None
                        final_retry = control and control.current["status"] == "FINAL_CHECK_FAILED"
                        if batch and not final_retry:
                            if acceptance is not None and checker is None:
                                regressions, deferred = regression_cases(
                                    incoming_obligations(obligations, batch["id"]), application_sha256)
                            subset = list(dict.fromkeys([*(batch.get("tests") or []), *regressions]))
                        result = control.duplicate(step, application_sha256, subset) if control else None
                        if (result and callable(getattr(type(acceptance), "snapshot", None))
                                and acceptance.snapshot() != acceptance.hashes):
                            result = {"passed": False, "error": "Frozen acceptance files changed"}
                            report["status"] = "TEST_SUITE_CHANGED"
                        remaining = deadline - monotonic()
                        if result is not None:
                            pass
                        elif remaining <= 0:
                            result = {"passed": False, "error": "Time budget exhausted before verification"}
                        elif final_retry:
                            result = check_full(step, batch, application_sha256)
                            checked = True
                        else:
                            check_acceptance = acceptance if (not plan or subset) else None
                            result = checker(output, remaining) if checker else startup_check(output, remaining,
                                acceptance=check_acceptance, cases=subset, run_all_cases=bool(regressions),
                                build_cache=workspace if plan else None)
                            checked = True
                            report["checks"] = result
                            evidence = result.get("acceptance", {})
                            if evidence:
                                apply_evidence(evidence, batch=batch)
                            if evidence.get("kind") in INVALID_EVIDENCE:
                                report.update(status=evidence["kind"])
                            if batch:
                                record_batch_check(batch, "BATCH", result, before=before, step=step,
                                    application_sha256=application_sha256, selected=subset,
                                    regressions=regressions, deferred=deferred)
                                control.checked(report["batch_checks"][-1], subset)
                                if result.get("passed"):
                                    result = advance(step) or result
                            elif result.get("passed"):
                                verified = bool(evidence) and all(item["status"] == "PASSED" for item in report["requirements"].values())
                                report.update(status="ACCEPTANCE_PASSED" if evidence else "BUILD_AND_STARTUP_PASSED",
                                              behavior_verified=verified)
                        if result.get("passed"):
                            report["summary"] = action.get("summary", "")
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
                            result = request_with_retries(analyze, remaining, report.setdefault("transport_retries", []))
                            image_cache[image_key] = result
                    else:
                        result = workspace.execute(action, timeout=remaining)
                except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as error:
                    result = {"error": str(error)}
                tool_seconds = monotonic() - before
                report["tool_seconds"] += tool_seconds
                if metrics is not None:
                    metrics["tool_seconds"] += tool_seconds
                observations.append({"tool": action.get("tool") if isinstance(action, dict) else None, "result": result})
                if report["status"] != "RUNNING":
                    break
            if control and not batch_transition and report["status"] == "RUNNING":
                before = monotonic()
                signal = control.tick(step, workspace.source_fingerprint() if control.failure else None, empty, checked)
                if signal == "WARN":
                    observations.append({"tool": "controller", "result": {"evidence": control.failure,
                        "warning": "No change after six turns. Make a targeted repair or request defer_batch."}})
                elif signal:
                    if control.failure["stage"] == "FULL":
                        control.finalize(report["checks"]["acceptance"])
                        report["status"] = "PARTIAL"
                        control.event(step, "FINAL_STALL", reason=signal)
                    else:
                        observations.append({"tool": "controller", "result": advance(step, signal)})
                elif recovery_end and not control.failure:
                    # A broken build or timeout must not masquerade as a deferrable test.
                    report["status"] = "RECOVERY_FAILED"
                    control.event(step, "RECOVERY_FAILED")
                elapsed = monotonic() - before
                report["tool_seconds"] += elapsed
                metrics["tool_seconds"] += elapsed
            record({"step": step, "observations": observations})
            payload = {"observations": observations,
                "remaining_steps": step_limit-step, "remaining_seconds": round(max(0, deadline-monotonic())) if math.isfinite(deadline) else None}
            if batch_transition:
                payload["batch_transition"] = batch_transition
                report["plan"] = batch_state
            elif plan and any(item["tool"] in {"verify", "finish"} for item in observations):
                payload["incoming_obligations"] = incoming_obligations(obligations, batches[batch_index]["id"])
                if control.failure:
                    payload["failed_check"] = {key: control.failure[key] for key in ("step", "stage", "failed")}
            if metrics is not None:
                now = monotonic()
                metrics["elapsed_seconds"] = visit_base + now - batch_started
                if batch_transition:
                    batch_started = now
                    visit_base = report["batch_metrics"][batches[batch_index]["id"]]["elapsed_seconds"]
            messages.append({"role": "user", "content": json.dumps(payload, ensure_ascii=False)})
            save_session()
            save_json(arc / "react-report.json", report)
            if report["status"] != "RUNNING":
                break
        if report["status"] == "RUNNING":
            report["status"] = "TIME_LIMIT" if monotonic() >= deadline else "STEP_LIMIT"
    except BaseException as error:
        report.update(status="INTERRUPTED" if isinstance(error, KeyboardInterrupt) else "FAILED", error=str(error))
        raise
    finally:
        events = getattr(model, "transport_events", None)
        if isinstance(events, list):
            report["transport_retries"] = [*report.get("transport_retries", []), *events]
        report["elapsed_seconds"] = monotonic()-started
        report["total_elapsed_seconds"] = report["elapsed_seconds"] + sum(
            item.get("elapsed_seconds", 0) or 0 for item in report.get("previous_runs", []))
        save_session()
        save_json(arc / "react-report.json", report)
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
    args = parser.parse_args()
    acceptance = None
    if args.acceptance_dir:
        from infrastructure.react_agent.verification import BrowserSuite
        if not args.playwright_cli:
            parser.error("--acceptance-dir requires --playwright-cli")
        if args.acceptance_dir.resolve().is_relative_to(args.output_dir.resolve()):
            parser.error("Acceptance sources must be outside the application")
        acceptance = BrowserSuite(args.acceptance_dir, args.playwright_cli, channel=args.browser_channel)
    report = run(args.requirements, args.output_dir, max_steps=args.max_steps,
                 time_budget=args.time_budget, install=not args.skip_install, acceptance=acceptance, resume=args.resume)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] in {"BUILD_AND_STARTUP_PASSED", "ACCEPTANCE_PASSED"} else 1)


if __name__ == "__main__":
    main()
