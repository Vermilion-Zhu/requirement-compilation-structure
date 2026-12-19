"""Deterministic scheduling and stall detection for the single-session batch runner."""

from collections import Counter


POLICY = {"empty_limit": 2, "warn_after": 6, "stall_limit": 10, "recovery_steps": 6,
          "progress_window": 20, "recovery_attempts": 1}


class BatchControl:
    def __init__(self, report):
        self.report = report
        self.plan = report["plan"]
        self.batches = self.plan["batches"]
        self.by_id = {b["id"]: b for b in self.batches}
        self.events = report["batch_events"] = []
        self.stats = report["scheduling"] = {
            "policy": dict(POLICY), "duplicate_verifications_avoided": 0, "no_progress_steps": 0,
            "deferred_batches": [], "blocked_batches": [], "recovered_batches": [],
            "semantic_conflicts": [], "extensions": []}
        self.last_progress = None
        self.reset()

    @property
    def current(self):
        return self.batches[self.plan["current_index"]]

    def reset(self):
        self.failure = None
        self.failed_steps = {}
        self.empty = self.idle = self.turns = self.failed_checks = 0
        self.best = None

    def event(self, step, kind, batch=None, **data):
        self.events.append({"step": step, "batch": (batch or self.current)["id"], "event": kind, **data})

    def enter(self, step):
        self.current["entered"] = True
        self.event(step, "ENTER", recovery=bool(self.current.get("recovery")))
        self.reset()

    def summary(self):
        entered = [b for b in self.batches if b.get("entered")]
        self.stats.update(batch_coverage=len(entered) / len(self.batches),
            requirement_coverage=sum(len(b["requirements"]) for b in entered) / max(1, len(self.report["requirements"])),
            entered_batches=len(entered), total_batches=len(self.batches),
            entered_requirements=sum(len(b["requirements"]) for b in entered),
            total_requirements=len(self.report["requirements"]),
            statuses=dict(Counter(b["status"] for b in self.batches)),
            semantic_conflicts=[x["title"] for x in self.report.get("test_reviews", [])
                                if x["verdict"] == "TEST_CONFLICT"])
        for name in ("deferred", "blocked", "recovered"):
            self.stats[name + "_batches"] = [b["id"] for b in self.batches if b.get(name)]

    def can_extend(self, step):
        return self.last_progress is not None and step - self.last_progress <= POLICY["progress_window"]

    def checked(self, check, selection):
        """Only an actual, stable, failed browser assertion can authorize deferral."""
        self.failure = None
        self.empty = 0
        evidence = check["result"].get("acceptance", {})
        failed = [x["title"] for x in evidence.get("cases", []) if x.get("status") == "FAILED"]
        if (check["passed"] or not check["application_sha256"] or not failed
                or evidence.get("kind") != "ASSERTION_FAILURE"):
            return
        passed = sum(x.get("passed") is True for x in evidence["cases"]
                     if x["title"] in self.current["tests"])
        score = (passed, -len(failed))
        if self.best is None or score > self.best:
            if self.best is not None:
                self.last_progress = check["step"]
            self.best = score
            self.failed_checks = 0
        self.failed_checks += 1
        self.idle = 0
        self.failure = {"step": check["step"], "stage": check["stage"], "failed": failed,
                        "application_sha256": check["application_sha256"], "selection": selection}
        self.failed_steps[check["step"]] = failed

    def duplicate(self, step, fingerprint, selection):
        f = self.failure
        if not f or f["application_sha256"] != fingerprint or f["selection"] != selection:
            return None
        self.stats["duplicate_verifications_avoided"] += 1
        self.event(step, "DUPLICATE_AVOIDED", evidence_step=f["step"])
        return {"passed": False, "unchanged_failure": f,
                "instruction": "The same check already failed. Repair the application or request defer_batch."}

    def request(self, action, fingerprint):
        f = self.failure
        if not f or f["stage"] != "BATCH" or fingerprint != f["application_sha256"]:
            return "Verify the current application first. Only a failed batch assertion can be deferred."
        ids, steps = action.get("requirements"), action.get("evidence_steps")
        if not isinstance(ids, list) or not ids or not all(
                rid in self.current["requirements"] and any(t.startswith(rid + " / ") for t in f["failed"])
                for rid in ids):
            return "Identify the current batch's failing requirements."
        if (not isinstance(steps, list) or f["step"] not in steps or not all(
                type(n) is int and set(self.failed_steps.get(n, ())).intersection(f["failed"]) for n in steps)):
            return "Cite the latest real failed check and only matching evidence from this batch."
        if (action.get("reason") not in ("TEST_CONFLICT", "NO_PROGRESS")
                or not isinstance(action.get("summary"), str) or not action["summary"].strip()):
            return "Give reason TEST_CONFLICT or NO_PROGRESS and a short summary."
        repeated = any(set(titles).intersection(f["failed"]) for n, titles in self.failed_steps.items()
                       if n != f["step"])
        if not repeated and self.idle < POLICY["warn_after"]:
            return "Attempt a targeted repair before requesting deferral."

    def tick(self, step, fingerprint, empty, checked):
        self.turns += 1
        if not self.failure or self.failure["application_sha256"] != fingerprint:
            self.idle = self.empty = 0
            return
        if not checked:
            self.idle += 1
            self.stats["no_progress_steps"] += 1
        self.empty = self.empty + 1 if empty and not checked else 0
        if self.empty >= POLICY["empty_limit"]:
            return "EMPTY_ACTIONS"
        if self.idle >= POLICY["stall_limit"] or self.failed_checks >= POLICY["stall_limit"]:
            return "NO_PROGRESS"
        if self.current.get("recovery") and self.turns >= POLICY["recovery_steps"]:
            return "RECOVERY_LIMIT"
        if self.idle == POLICY["warn_after"]:
            self.event(step, "STALL_WARNING", evidence_step=self.failure["step"])
            return "WARN"

    def _ready(self, batch, fingerprint):
        missing = []
        for dep in batch.get("depends_on") or []:
            provider = self.by_id[dep]
            if provider["status"] == "PASSED":
                continue
            edges = [o for o in self.report["obligations"] if o["provider_batch"] == dep
                     and o["consumer_batch"] == batch["id"]]
            if (provider["status"] != "DEFERRED" or not edges or not all(
                    o.get("case") and (o.get("last_evidence") or {}).get("status") == "PASSED"
                    and o["last_evidence"]["application_sha256"] == fingerprint for o in edges)):
                missing.append(dep)
        return missing

    def advance(self, step, fingerprint, reason=None, request=None):
        batch = self.current
        if reason:
            batch.update(status="DEFERRED", deferred=True, failure=self.failure)
            self.event(step, "DEFER", reason=reason, evidence=self.failure, request=request)
        else:
            batch["status"] = "PASSED"
            if batch.get("deferred"):
                batch["recovered"] = True
            self.last_progress = step
            self.event(step, "PASS")
        ready, blockers = [], Counter()
        for item in self.batches:
            if item["status"] not in ("PENDING", "BLOCKED"):
                continue
            missing = self._ready(item, fingerprint)
            if missing:
                if all(self.by_id[dep]["status"] == "PENDING" for dep in missing):
                    item["status"] = "PENDING"
                    item.pop("blocked_by", None)
                    continue
                if item.get("blocked_by") != missing:
                    self.event(step, "BLOCK", item, dependencies=missing)
                item.update(status="BLOCKED", blocked=True, blocked_by=missing)
                blockers.update(missing)
            else:
                item.pop("blocked_by", None)
                item["status"] = "PENDING"
                ready.append(item)
        if ready:
            chosen = ready[0]
        else:
            candidates = [b for b in self.batches if b["status"] == "DEFERRED" and not b.get("recovery")]
            if not candidates:
                return None
            chosen = max(candidates, key=lambda b: blockers[b["id"]])
            chosen["recovery"] = True
        chosen["status"] = "IN_PROGRESS"
        self.plan["current_index"] = self.batches.index(chosen)
        self.enter(step)
        if chosen.get("recovery") and chosen["failure"]["application_sha256"] == fingerprint:
            self.failure = chosen["failure"]
            self.failed_steps[self.failure["step"]] = self.failure["failed"]
        return self.plan["current_index"]

    def only_unresolved(self, failed):
        known = set()
        for batch in self.batches:
            if batch.get("deferred") and not batch.get("recovered"):
                known.update(batch["failure"]["failed"])
            if batch["status"] == "BLOCKED":
                known.update(batch["tests"])
        return set(failed).issubset(known)

    def finalize(self, evidence):
        """Keep the final suite verdict separate from historical scheduling decisions."""
        observed = evidence.get("requirements", {})
        for batch in self.batches:
            if all(observed.get(rid, {}).get("status") == "PASSED" for rid in batch["requirements"]):
                batch["status"] = "PASSED"
                if batch.get("deferred"):
                    batch["recovered"] = True
            elif batch["status"] != "BLOCKED":
                batch["status"] = "PARTIAL"
