"""Schedule frozen cases with a cumulative repair budget per case."""

class AcceptanceSchedule:
    batch_size = 12
    repair_limit = 6

    def __init__(self, cases: list[dict]):
        self.cases = {case["selection_tag"]: case for case in cases}
        self.seen = set()
        self.failed = {}
        self.history = {}

    def case_history(self, tag: str) -> dict:
        case = self.cases[tag]
        return self.history.setdefault(tag, {"case": case["title"], "scenario_id": case["scenario_id"],
                                             "repair_rounds": 0, "failed_checks": 0})

    def exhausted(self, tag: str) -> bool:
        return self.history.get(tag, {}).get("repair_rounds", 0) >= self.repair_limit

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

    def observe(self, evidence: dict, *, retain=True) -> None:
        if evidence.get("kind") not in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}:
            return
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
                continue
            self.failed[tag] = None
            history = self.case_history(tag)
            history["failed_checks"] += 1
            history["last_status"] = status
            step = (case.get("plan_failure") or {}).get("step") or {}
            history["last_failed_step"] = step.get("number")
