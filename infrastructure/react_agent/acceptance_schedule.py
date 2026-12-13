"""Schedule frozen cases with a cumulative repair budget per case."""

UI_LABEL_FIELDS = ("label", "resolved_accessible_name", "default_accessible_name")


class AcceptanceSchedule:
    batch_size = 12
    repair_limit = 6
    max_consecutive_rollbacks = 4

    def __init__(self, cases: list[dict]):
        self.cases = {case["selection_tag"]: case for case in cases}
        self.seen = set()
        self.resume_unseen = False
        self.interrupted_runs = 0
        self.failed = {}
        self.history = {}

    def case_history(self, tag: str) -> dict:
        case = self.cases[tag]
        return self.history.setdefault(tag, {"case": case["title"], "scenario_id": case["scenario_id"],
                                             "repair_rounds": 0, "failed_checks": 0, "consecutive_rollbacks": 0})

    def record_trial(self, tag: str, outcome: str) -> None:
        if tag not in self.cases:
            return
        history = self.case_history(tag)
        if outcome == "rolled_back":
            history["consecutive_rollbacks"] = history.get("consecutive_rollbacks", 0) + 1
        else:
            history["consecutive_rollbacks"] = 0

    def exhausted(self, tag: str) -> bool:
        history = self.history.get(tag, {})
        return (history.get("repair_rounds", 0) >= self.repair_limit
                or history.get("consecutive_rollbacks", 0) >= self.max_consecutive_rollbacks)

    def deferred(self) -> list[str]:
        return [tag for tag in self.failed if self.exhausted(tag)]

    def active(self) -> list[str]:
        return [tag for tag in self.failed if not self.exhausted(tag)]

    def begin_repair(self) -> dict | None:
        if not (active := self.active()):
            return None
        tag = active[0]
        history = self.case_history(tag)
        history["repair_rounds"] += 1
        return {"selection_tag": tag, "case": history["case"], "round": history["repair_rounds"],
                "limit": self.repair_limit}

    def choose(self) -> tuple[str, list[str] | None]:
        if not self.seen:
            if len(self.cases) <= self.batch_size:
                return "full", None
            branches = {}
            for tag, case in self.cases.items():
                pointer = case["scenario_id"].partition("#")[2]
                branch = (case["scenario_id"].partition("#")[0], *pointer.split("/")[:3])
                branches.setdefault(branch, tag)
            return "sample", list(branches.values())[:self.batch_size]
        if active := self.active():
            return "targeted", active[:self.batch_size]
        untested = [tag for tag in self.cases if tag not in self.seen]
        if untested and (self.failed or (self.resume_unseen and len(untested) >= self.batch_size)):
            return "untested", untested[:self.batch_size]
        return "full", None

    def repair_guards(self, tag: str, step: dict, passed_tags: list[str], declarations: list[dict]) -> list[str]:
        """Use the two existing regression slots for already passing owners of the failing control."""
        target = self.cases[tag]
        branch = target["scenario_id"].partition("#")[2].split("/")[:3]
        peers = [key for key in passed_tags if self.cases[key]["requirement_id"] == target["requirement_id"]
                 or self.cases[key]["scenario_id"].partition("#")[2].split("/")[:3] == branch]
        control = step.get("target") or {}
        if control.get("declaration"):
            owners = {d["requirement_id"] for d in declarations if d["id"] == control["declaration"]}
            candidates = passed_tags
        else:
            roles = control.get("one_of_roles") or (control.get("role"),)
            owners = {d["requirement_id"] for d in declarations if control.get("name")
                      and d["role"] in roles and d["label"] == control["name"]}
            candidates = peers
        guards = []
        # Common names with many owners provide too little evidence to displace branch guards.
        if len(owners) <= 2:
            for key in candidates:
                owner = self.cases[key]["requirement_id"]
                if owner in owners:
                    guards.append(key)
                    owners.remove(owner)
        return list(dict.fromkeys([*guards, *peers]))[:2]

    def impact_guard(self, tag: str, touched_labels: set[str], passed_tags: list[str],
                     declarations: list[dict]) -> str | None:
        """Select a passing case for another owner whose declared UI appears in the repair diff."""
        matched = [d for d in declarations if not d.get("template")
                   and any(d.get(field) in touched_labels for field in UI_LABEL_FIELDS)]
        owners = {d["requirement_id"] for d in matched} - {self.cases[tag]["requirement_id"]}
        if not 1 <= len(owners) <= 3:
            return None
        candidates = [key for key in passed_tags if key != tag and self.cases[key]["requirement_id"] in owners]
        matched_ids = {d["id"] for d in matched if d["requirement_id"] in owners}
        return next((key for key in candidates if matched_ids.intersection(self.cases[key].get("ui_checks", []))),
                    candidates[0] if candidates else None)

    def observe(self, evidence: dict, *, retain=True, mode=None) -> None:
        if evidence.get("kind") not in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}:
            return
        # Avoid replaying a long prefix after every fix. A green window returns
        # to full verification, which must still cover all previous passes.
        if retain and mode == "full":
            completed = sum(c.get("status") in {"PASSED", "FAILED"} for c in evidence.get("cases", []))
            interrupted = evidence["kind"] == "ASSERTION_FAILURE" and 0 < completed < len(self.cases)
            self.interrupted_runs = self.interrupted_runs + 1 if interrupted else 0
            self.resume_unseen = self.interrupted_runs >= 2 and completed >= self.batch_size
        elif retain and mode == "untested":
            self.resume_unseen = evidence["kind"] == "ASSERTION_FAILURE"
        for case in evidence.get("cases", []):
            tag, status = case.get("selection_tag"), case["status"]
            if tag not in self.cases or status not in {"PASSED", "FAILED"}:
                continue
            if not retain:
                if status == "FAILED":
                    self.case_history(tag)["failed_checks"] += 1
                continue
            self.seen.add(tag)
            if status == "PASSED":
                self.failed.pop(tag, None)
                if tag in self.history:
                    self.history[tag]["last_status"] = status
                    self.history[tag]["consecutive_rollbacks"] = 0
                continue
            self.failed[tag] = None
            history = self.case_history(tag)
            history["failed_checks"] += 1
            history["last_status"] = status
            step = (case.get("plan_failure") or {}).get("step") or {}
            history["last_failed_step"] = step.get("number")
