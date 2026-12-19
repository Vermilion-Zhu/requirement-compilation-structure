"""Extract a small, reproducible JSON dataset from Lite run directories without modifying them."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re


def usage(rows):
    rows = list(rows)
    result = {key: sum(row.get(key) or 0 for row in rows)
              for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    hits = [row.get("cached_tokens", (row.get("prompt_tokens_details") or {}).get("cached_tokens",
            row.get("prompt_cache_hit_tokens"))) for row in rows]
    if rows and all(isinstance(n, int) for n in hits):
        result["cached_tokens"] = sum(hits)
        result["uncached_tokens"] = result["prompt_tokens"] - sum(hits)
        if result["prompt_tokens"]:
            result["hit_rate"] = sum(hits) / result["prompt_tokens"]
    return result


def official_result(path):
    result = None
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            match = re.search(r"Test results parsed: passed=(\d+), failed=(\d+), score=([\d.]+)",
                              event.get("message", ""))
            if match:
                result = {"passed": int(match[1]), "failed": int(match[2]), "score": float(match[3]),
                          "timestamp": event.get("timestamp")}
    return result


def summarize(root):
    arc = root / ".arc"
    def read(name):
        return json.loads((arc / (name + ".json")).read_text(encoding="utf-8"))
    report, submission = read("react-report"), read("react-submission")
    plan = read("implementation-plan")
    checks = report["batch_checks"]
    metrics = report["batch_metrics"]
    generation = submission["test_generation"]
    planning = submission["plan"]
    reviews = report.get("test_reviews", [])
    trajectory = arc / "react-trajectory.jsonl"
    requests = {}
    empty = 0
    if trajectory.exists():
        with trajectory.open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                if event.get("origin") == "model" and "reply" in event:
                    requests[event["step"]] = event.get("usage") or {}
                    empty += event["reply"].get("actions") == []
    transitions = report.get("transition_cache")
    if transitions is None and requests and not report.get("previous_runs"):
        last = plan["batches"][-1]["id"]
        initial = [requests.get(c["step"] + 1, {}) for c in checks
                   if c["stage"] == "BATCH" and c["passed"] and c["batch"] != last]
        measured = [row for row in (usage([x]) for x in initial) if "hit_rate" in row]
        transitions = {**usage(measured), "requests": len(initial), "missing_usage": len(initial) - len(measured),
                       "zero_hits": sum(x["cached_tokens"] == 0 for x in measured), "reconstructed": True}
    rows = []
    for batch in report["plan"]["batches"]:
        bid = batch["id"]
        visits = metrics[bid]
        verified = [c for c in checks if c["batch"] == bid and c["stage"] == "BATCH"]
        failures = Counter(case["title"] for check in verified
                           for case in check["result"].get("acceptance", {}).get("cases", [])
                           if case.get("status") == "FAILED")
        repeats = Counter((check["application_sha256"], case["title"]) for check in verified
                          if check.get("application_sha256")
                          for case in check["result"].get("acceptance", {}).get("cases", [])
                          if case.get("status") == "FAILED")
        rows.append({"id": bid, "requirements": len(batch["requirements"]), "cases": len(batch["tests"]),
                     "status": batch["status"], "entered": batch.get("entered", visits["steps"] > 0),
                     "steps": visits["steps"], "elapsed_seconds": round(visits["elapsed_seconds"], 3),
                     "checks": len(verified), "failures_by_case": dict(failures),
                     "max_failures_same_case_and_source": max(repeats.values(), default=0)
                     if all(c.get("application_sha256") for c in verified) else None})
    return {
        "directory": root.name, "task": read("requirements").get("name"),
        "source_sha256": report["framework"]["source_sha256"],
        "requirement_sha256": report["input"]["requirement_sha256"], "model": report["model"],
        "official": official_result(arc / "runner-events.jsonl"), "internal_status": report["status"],
        "steps": report["steps"], "elapsed_seconds": round(submission["elapsed_seconds"], 3),
        "implementation_seconds": round(report["elapsed_seconds"], 3),
        "implementation_usage": usage([report["usage"]]), "transition_cache": transitions,
        "empty_replies": empty if requests and not report.get("previous_runs") else None,
        "test_generation_usage": usage(x.get("usage") or {} for x in generation["attempts"]),
        "planning_usage": usage([planning.get("usage") or {}]),
        "review_usage": usage(x.get("usage") or {} for x in reviews),
        "reviews": len(reviews), "review_seconds": round(sum(x["elapsed_seconds"] for x in reviews), 3),
        "prefreeze_conflicts": generation.get("semantic_conflicts"),
        "prefreeze_corrections": len(generation.get("semantic_corrections", [])),
        "checks": len(checks), "full_checks": sum(c["stage"] == "FULL" for c in checks),
        "builds": report.get("builds"), "obligations": len(plan["obligations"]),
        "bound": sum(bool(o["case"]) for o in plan["obligations"]),
        "regression_cases": sum(len(c["regression_cases"]) for c in checks),
        "regression_only_failures": report["regression_only_failures"],
        "scheduling": report.get("scheduling"), "batches": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    data = {"schema_version": 1, "runs": [summarize(root) for root in args.runs]}
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(content, encoding="utf-8")
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
