"""Schedule frozen cases with a cumulative repair budget per case."""

import re

UI_LABEL_FIELDS = ("label", "resolved_accessible_name", "default_accessible_name")


def _error_headline(case: dict) -> str:
    errors = case.get("errors") or []
    if not errors or not isinstance(errors[0], dict):
        return ""
    message = re.sub(r"\x1b\[[0-9;]*m", "", errors[0].get("message", "")).strip()
    return message.split("\n", 1)[0][:200]


class AcceptanceSchedule:
    batch_size = 12
    repair_limit = 6
    stall_limit = 2
    prerequisite_step_limit = 3

    def __init__(self, cases: list[dict]):
        self.cases = {case["selection_tag"]: case for case in cases}
        self.order = {case["selection_tag"]: index for index, case in enumerate(cases)}
        self.seen = set()
        self.failed = {}
        self.history = {}
        self._active_repair_tag = None

    def case_history(self, tag: str) -> dict:
        case = self.cases[tag]
        return self.history.setdefault(tag, {"case": case["title"], "scenario_id": case["scenario_id"],
                                             "repair_rounds": 0, "failed_checks": 0})

    def exhausted(self, tag: str) -> bool:
        return self.history.get(tag, {}).get("repair_rounds", 0) >= self.repair_limit

    def deferred(self) -> list[str]:
        return [tag for tag in self.failed if self.exhausted(tag)]

    def _priority_key(self, tag: str) -> tuple[int, int, int]:
        info = self.history.get(tag, {})
        stalled_tier = info.get("stalled_rounds", 0) // self.stall_limit
        step = info.get("last_failed_step")
        prereq_tier = 0 if (isinstance(step, int) and 1 <= step <= self.prerequisite_step_limit) else 1
        return (stalled_tier, prereq_tier, self.order.get(tag, 0))

    def active(self) -> list[str]:
        candidates = [tag for tag in self.failed if not self.exhausted(tag)]
        return sorted(candidates, key=self._priority_key)

    def begin_repair(self) -> dict | None:
        if not (active := self.active()):
            self._active_repair_tag = None
            return None
        tag = active[0]
        self._active_repair_tag = tag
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
        if self.failed and (untested := [tag for tag in self.cases if tag not in self.seen]):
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
            owners = {d["requirement_id"] for d in declarations if control.get("name")
                      and (d["role"], d["label"]) == (control.get("role"), control["name"])}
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

    def observe(self, evidence: dict, *, retain=True, replay=False) -> None:
        repair_tag = None if replay else self._active_repair_tag
        if not replay:
            self._active_repair_tag = None
        if evidence.get("kind") not in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}:
            if repair_tag and repair_tag in self.failed:
                history = self.case_history(repair_tag)
                history["stalled_rounds"] = history.get("stalled_rounds", 0) + 1
            return
        observed_repair = False
        for case in evidence.get("cases", []):
            tag, status = case.get("selection_tag"), case["status"]
            if tag not in self.cases or status not in {"PASSED", "FAILED"}:
                continue
            if tag == repair_tag:
                observed_repair = True
            if not retain:
                if status == "FAILED":
                    self.case_history(tag)["failed_checks"] += 1
                if tag == repair_tag:
                    history = self.case_history(tag)
                    history["stalled_rounds"] = history.get("stalled_rounds", 0) + 1
                continue
            self.seen.add(tag)
            if status == "PASSED":
                self.failed.pop(tag, None)
                if tag in self.history:
                    self.history[tag]["last_status"] = status
                    self.history[tag]["stalled_rounds"] = 0
                continue
            self.failed[tag] = None
            history = self.case_history(tag)
            history["failed_checks"] += 1
            history["last_status"] = status
            step = (case.get("plan_failure") or {}).get("step") or {}
            step_number = step.get("number")
            headline = _error_headline(case)
            prev_step = history.get("last_failed_step")
            prev_headline = history.get("last_error_headline")
            progressed = isinstance(step_number, int) and isinstance(prev_step, int) and step_number > prev_step
            if progressed:
                history["stalled_rounds"] = 0
            elif tag == repair_tag:
                if (step_number, headline) == (prev_step, prev_headline) or (
                        isinstance(step_number, int) and isinstance(prev_step, int) and step_number <= prev_step):
                    history["stalled_rounds"] = history.get("stalled_rounds", 0) + 1
                else:
                    history["stalled_rounds"] = 0
            history["last_failed_step"] = step_number
            history["last_error_headline"] = headline
        if repair_tag and not observed_repair and not retain and repair_tag in self.failed:
            history = self.case_history(repair_tag)
            history["stalled_rounds"] = history.get("stalled_rounds", 0) + 1
