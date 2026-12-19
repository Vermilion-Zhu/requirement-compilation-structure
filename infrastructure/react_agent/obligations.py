"""Source-linked prerequisites and their evidence in the Lite batch loop."""

from hashlib import sha256
import re


REQUIREMENT_REF = re.compile(r"\\ref\[requirement\]\(([^)]+)\)")
REGRESSION_LIMIT = 2
INVALID_EVIDENCE = {"CHECK_ENVIRONMENT_ERROR", "TEST_SUITE_ERROR", "TEST_SUITE_CHANGED"}


def _items(record, key):
    values = record.get(key)
    return values if isinstance(values, list) else []


def requirement_references(contracts):
    """Find explicit step references between implementation requirements."""
    implementation_ids = set(contracts["implementation_ids"])
    records = {item["id"]: item for item in contracts["contracts"]}
    references = {}
    for consumer in records.values():
        if consumer["id"] not in implementation_ids:
            continue
        for scenario_index, scenario in enumerate(_items(consumer, "scenarios")):
            if not isinstance(scenario, dict):
                continue
            for step_index, step in enumerate(_items(scenario, "steps")):
                if not isinstance(step, dict):
                    continue
                for reference in _items(step, "references"):
                    match = REQUIREMENT_REF.fullmatch(reference.strip()) if isinstance(reference, str) else None
                    provider = match[1].strip() if match else None
                    if provider not in implementation_ids or provider == consumer["id"]:
                        continue
                    source = f"{consumer['source']}/scenarios/{scenario_index}/steps/{step_index}"
                    identity = sha256(f"{provider}\n{consumer['id']}\n{source}".encode()).hexdigest()[:16]
                    references[f"OBL-{identity}"] = {
                        "id": f"OBL-{identity}",
                        "provider_requirement": provider, "provider_source": records[provider]["source"],
                        "consumer_requirement": consumer["id"], "consumer_source": source,
                    }
    return references


def _bind_case(provider, proposal, cases):
    """Only bind an unambiguous, source-linked frozen provider case."""
    scenarios = _items(provider, "scenarios")
    prefix = provider["source"] + "/scenarios/"
    candidates = []
    for case in cases:
        if case.get("requirement_id") != provider["id"] or not case.get("file") or not case.get("title"):
            continue
        source = str(case.get("source", ""))
        match = re.fullmatch(re.escape(prefix) + r"(\d+)(?:/.*)?", source)
        if match and int(match[1]) < len(scenarios):
            candidates.append(case)
    title = proposal.get("case")
    if isinstance(title, dict):
        title = title.get("title")
    hint = proposal.get("provider_scenario")
    if hint:
        indices = [i for i, scenario in enumerate(scenarios) if isinstance(scenario, dict)
                   and hint in (scenario.get("id"), prefix + str(i))]
        if len(indices) != 1:
            return None, "unknown_scenario"
        pointer = prefix + str(indices[0])
        candidates = [case for case in candidates
                      if case["source"] == pointer or case["source"].startswith(pointer + "/")]
    if not candidates:
        return None, "no_scenario_case"
    if title:
        candidates = [case for case in candidates if case["title"] == title]
        if not candidates:
            return None, "title_source_mismatch"
        reason = "exact_title"
    elif hint:
        reason = "scenario"
    elif len(scenarios) == 1:
        reason = "single_scenario"
    else:
        return None, "ambiguous_scenario"
    if len(candidates) != 1 or sum(c.get("title") == candidates[0]["title"] for c in cases) != 1:
        return None, "ambiguous_case"
    return {key: candidates[0][key] for key in ("title", "file", "source")}, reason


def plan_obligations(contracts, proposals, batches, cases, warnings):
    """Bind proposed handoffs to original references and scenario-level frozen cases."""
    references = requirement_references(contracts)
    records = {item["id"]: item for item in contracts["contracts"]}
    owners = {rid: batch for batch in batches for rid in batch["requirements"]}
    cross_batch = {key: ref for key, ref in references.items()
                   if owners[ref["provider_requirement"]] is not owners[ref["consumer_requirement"]]}
    if proposals is not None and not isinstance(proposals, list):
        raise ValueError("Plan obligations must be a list")
    suggestions = ({key: {} for key in cross_batch} if proposals is None else {})
    for proposal in proposals or []:
        key = proposal.get("id") if isinstance(proposal, dict) else None
        if not isinstance(key, str) or key not in references or key in suggestions:
            raise ValueError("Obligations must identify distinct original requirement references")
        suggestions[key] = proposal

    obligations = []
    for key, ref in cross_batch.items():
        if key not in suggestions:
            continue
        provider = owners[ref["provider_requirement"]]
        consumer = owners[ref["consumer_requirement"]]
        proposal = suggestions[key]
        behavior = proposal.get("behavior")
        if proposals is not None:
            if not isinstance(behavior, str) or not 0 < len(behavior.strip()) <= 400:
                raise ValueError(f"Obligation {key} needs a short observable behavior")
            if provider["id"] not in consumer["depends_on"]:
                consumer["depends_on"].append(provider["id"])

        case, binding = _bind_case(records[ref["provider_requirement"]], proposal, cases)
        if proposals is None and batches.index(provider) > batches.index(consumer):
            case, binding = None, "provider_not_ready"
        if not case and proposal.get("case"):
            warnings.append(f"Obligation {key} unbound ({binding})")
        obligations.append({**ref, "provider_batch": provider["id"], "consumer_batch": consumer["id"],
                            "behavior": behavior.strip() if behavior else None,
                            "case": case, "binding": binding})
    return obligations


def incoming_obligations(records, batch_id):
    return [item for item in records if item["consumer_batch"] == batch_id]


def regression_cases(incoming, application_sha256):
    """Select at most two distinct stale or failing provider cases for this check."""
    candidates = {}
    for item in incoming:
        if not item["case"]:
            continue
        evidence = item.get("last_evidence") or {}
        status = evidence.get("status")
        if status == "PASSED" and evidence.get("application_sha256") == application_sha256:
            continue
        title = item["case"]["title"]
        rank = 0 if status == "FAILED" else 1 if not evidence else 2
        candidates[title] = min(rank, candidates.get(title, rank))
    ordered = sorted(candidates, key=candidates.__getitem__)
    return ordered[:REGRESSION_LIMIT], ordered[REGRESSION_LIMIT:]


def record_evidence(records, result, *, step, batch_id, stage, application_sha256, selected):
    """Record only an executed case from the scoped or full acceptance run."""
    if result.get("kind") in INVALID_EVIDENCE:
        return
    observed = {(case.get("manifest_file") or case.get("file"), case.get("title")): case
                for case in result.get("cases", [])}
    for item in records:
        expected = item["case"]
        if not expected or (selected is not None and expected["title"] not in selected):
            continue
        # Playwright can report relative or absolute paths. Compare the manifest-normalized identity.
        case = observed.get((expected["file"], expected["title"]))
        if not case:
            continue
        status = case.get("status")
        if status == "PASSED" and case.get("passed") is not True:
            continue
        if status in {"PASSED", "FAILED"}:
            item["last_evidence"] = {"status": status, "step": step, "batch": batch_id, "stage": stage,
                                     "application_sha256": application_sha256}
