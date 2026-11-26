"""Schedule frozen case checks without treating partial evidence as a release verdict."""

import re


class AcceptanceSchedule:
    batch_size = 12
    failure_limit = 3

    def __init__(self, cases: list[dict]):
        self.cases = {case["selection_tag"]: case for case in cases}
        self.seen = set()
        self.streaks = {}
        self.revisit = []
        self.stalled = False

    def deferred(self) -> list[str]:
        return [tag for tag, (_, count) in self.streaks.items() if count >= self.failure_limit]

    def choose(self) -> tuple[str, list[str] | None]:
        if not self.seen and not self.streaks:
            if len(self.cases) <= self.batch_size:
                return "full", None
            branches = {}
            for tag, case in self.cases.items():
                pointer = case["scenario_id"].partition("#")[2]
                branch = (case["scenario_id"].partition("#")[0], *pointer.split("/")[:3])
                branches.setdefault(branch, tag)
            return "sample", list(branches.values())[:self.batch_size]
        if self.revisit:
            return "revisit", self.revisit[:self.batch_size]
        active = [tag for tag, (_, count) in self.streaks.items() if count < self.failure_limit]
        if active:
            return "targeted", active[:self.batch_size]
        untested = [tag for tag in self.cases if self.streaks and tag not in self.seen]
        if untested:
            return "untested", untested[:self.batch_size]
        return "full", None

    def observe(self, mode: str, evidence: dict) -> None:
        if evidence.get("kind") not in {"ACCEPTANCE_PASSED", "ASSERTION_FAILURE"}:
            return
        previous = self.streaks.copy()
        pending = set(self.revisit[:self.batch_size])
        confirmed = set()
        self.stalled = False
        if mode == "revisit":
            self.revisit = self.revisit[self.batch_size:]
        for case in evidence.get("cases", []):
            tag = case.get("selection_tag")
            status = case["status"]
            if tag not in self.cases or status not in {"PASSED", "FAILED"}:
                continue
            self.seen.add(tag)
            if status == "PASSED":
                self.streaks.pop(tag, None)
                continue
            key = failure_identity(case)
            old_key, count = previous.get(tag, (None, 0))
            self.streaks[tag] = (key, count + 1 if key and key == old_key else 1)
            if mode == "full" and key and key == old_key and count >= self.failure_limit:
                if tag not in self.revisit:
                    self.revisit.append(tag)
            if tag in pending and key and key == old_key:
                confirmed.add(tag)
        if mode == "revisit":
            # A failed final check already returned this exact defect to the model.
            # Give it a focused opportunity and keep the last full failure in evidence.
            self.stalled = (bool(pending) and confirmed == pending and not self.revisit
                            and len(self.seen) == len(self.cases)
                            and all(count >= self.failure_limit and previous.get(tag, (None,))[0] == key
                                    for tag, (key, count) in self.streaks.items()))


def failure_identity(case):
    step = (case.get("plan_failure") or {}).get("step") or {}
    if not isinstance(step.get("number"), int):
        return None
    errors = case.get("errors", [])
    message = re.sub(r"\x1b\[[0-9;]*m", "", errors[0].get("message", "")) if errors else ""
    headline = message.lstrip().split("\n", 1)[0].lower()
    if "strict mode violation" in headline:
        kind = "ambiguous_locator"
    elif "timeout" in headline:
        kind = "timeout"
    else:
        kind = "assertion" if step.get("check") else "action"
    return step["number"], step.get("op"), step.get("check"), kind
