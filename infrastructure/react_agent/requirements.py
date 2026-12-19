"""Compile supplied requirement structure into source-linked execution contracts."""

from hashlib import sha256
import json
from pathlib import Path
import re

import yaml

from infrastructure.stages.requirements.input_materials import collect_materials
from infrastructure.stages.requirements.tree import RequirementTree


DECLARED_ROLE = re.compile(r'["“`]([^"”`\n]+)["”`]\s*(?:\(\s*role\s*=\s*([\w-]+)\s*\)|(region)\b)', re.I)
EQUIVALENT_ROLE = re.compile(r"(?:\s+parent action)?\s*,?\s*(?:for which an equivalent (link|button) is also permitted"
                             r"|or (?:its|the) allowed equivalent (link|button))\b", re.I)
LINK_COLLECTION = re.compile(r"\s+with\s+(?:(?!(?:and|or|no|not|without)\b)[a-z-]+\s+){0,6}"
                             r"links(?=\s*(?:[.;]|$)|\s+(?:ranked|sorted|ordered)\b)", re.I)
QUOTED_LABEL = r'["“`][^"”`\n]+["”`]'
TABLE_COLUMNS = re.compile(
    rf"(?P<table>{QUOTED_LABEL})\s*(?:\(role=(?:table|grid|treegrid)\)|(?:table|grid|treegrid))?\s+"
    rf"(?:with|exposes?|displays?|contains?|having)\s+(?:columns|column headers|headers)\s+"
    rf"(?P<columns>{QUOTED_LABEL}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+){QUOTED_LABEL})*)",
    re.I,
)
RECORD_ROLE = r"(?:rows?|listitems?|groups?|regions?)"
NAMED_RECORDS = re.compile(
    rf'(?:^|(?<=[.!?\n]))\s*(?P<collection>[\w -]+?)\s+records?\s+may be\s+'
    rf'(?P<roles>{RECORD_ROLE}(?:(?:\s*,\s*(?:or\s+)?|\s+or\s+){RECORD_ROLE})*)\s+'
    rf'named\s+(?P<name>{QUOTED_LABEL})',
    re.I,
)
CONTAINER_ROLES = {"status", "alert", "dialog", "form", "navigation", "menu", "region", "group", "list", "listitem", "row"}
NAVIGATION_ACTIONS = {"button", "link", "tab", "menuitem", "menuitemcheckbox", "menuitemradio"}
UNNAMED_NAVIGATION = re.compile(
    r"\s+(?:in|within|inside)\s+(?:(?:the|a|an)\s+)?"
    r"(?:(?:main|primary|global|site|header|top)\s+)?navigation(?:\s+bar)?"
    r"(?=\s*(?:[.,;]|$)|\s+(?:opens?|shows?|displays?|links?|leads?|navigates?|returns?)\b)",
    re.I,
)
UNANNOTATED_MENU_ITEM = r'(?:[A-Z][\w /&-]*|["“`][^"”`\n]+["”`])'
UNQUOTED_STOPWORDS = (
    r"(?:and|or|when|where|if|that|which|whose|is|are|has|have|must|can|may|should)\b"
)
REGION_DETERMINER = r"(?:Each|Every|Any|All|The|A|An|This|That|These|Those|When|If|Within|Inside|No)\b"
PLAIN_UI_NAME = rf'(?:["“`][^"”`\n]+["”`]|[A-Z][\w-]*(?: (?!{UNQUOTED_STOPWORDS})[\w-]+){{0,4}})'
UI_NAME_LIST = rf'{PLAIN_UI_NAME}(?:(?:,\s*(?:and\s+)?|\s+and\s+){PLAIN_UI_NAME})*'
NAMED_REGION = re.compile(
    rf'(?:^|[.;]\s+|\n)\s*(?!(?:{REGION_DETERMINER})\s)(?P<name>{PLAIN_UI_NAME})\s+is a named region(?=[.;\n]|$)')
NAMED_AMOUNTS = re.compile(rf'\bexposes? named (?P<names>{UI_NAME_LIST}) amounts(?=[.;\n]|$)')
AMOUNT_REGION = re.compile(r'\b(?:per amount region|amounts? (?:are|is) named regions?)(?=[\s.,;]|$)', re.I)
BARE_NAVIGATION_ACTIONS = re.compile(
    rf'\s+(?:offers|provides)\s+(?P<names>{UI_NAME_LIST}?)(?: views| actions)?(?=[.;\n]|$)')
NAVIGATION_LIST_START = re.compile(r"\s+offers\s+(?:" + UNANNOTATED_MENU_ITEM + r"\s*,\s*)*(?:and\s+)?")
NAVIGATION_LIST_CONTINUATION = re.compile(
    r"(?:\s*,\s*(?:" + UNANNOTATED_MENU_ITEM + r"\s*,\s*)*(?:and\s+)?|\s+and\s+)")
OWNED_CONTENT_LIST = re.compile(r",\s*with\s+its\s+(?:(?![.!?]\s)[^;!?\n])*", re.I)
VIEW_UPDATE = re.compile(r"\s+updates to the (?:chosen|selected|active) view\b", re.I)
NEXT_SENTENCE = re.compile(r"\s*(?:,\s*[^.!?\n]*)?\.\s*")


def ui_names(text: str) -> list[str]:
    return [name[0].strip(' "“”`') for name in re.finditer(PLAIN_UI_NAME, text)]


def resolve_source(root: dict, source: str):
    """Resolve the exact JSON pointer used by a compiled requirement citation."""
    prefix = "requirements.yaml#"
    if not isinstance(source, str) or not source.startswith(prefix):
        raise ValueError("Evidence must reference requirements.yaml")
    pointer = source[len(prefix):]
    if pointer and not pointer.startswith("/"):
        raise ValueError("Invalid requirement evidence pointer")
    value = root
    for token in pointer.split("/")[1:]:
        token = token.replace("~1", "/").replace("~0", "~")
        try:
            value = value[int(token)] if isinstance(value, list) and token.isdigit() else value[token]
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError(f"Requirement evidence does not exist: {source}") from error
    return value


def ui_declarations(contracts: list[dict]) -> list[dict]:
    """Index literal quoted role annotations; retain evidence for other prose to resolve."""
    declarations = []
    identities = {}
    edges = {}
    defaults = {}
    unnamed_navigation = {}
    view_edges = {}
    table_columns = {}
    named_records = []
    named_regions = []
    named_amounts = []
    amount_convention = None

    def strings(value, pointer):
        if isinstance(value, str):
            yield value, pointer
        elif isinstance(value, dict):
            for key, child in value.items():
                escaped = str(key).replace("~", "~0").replace("/", "~1")
                yield from strings(child, pointer + "/" + escaped)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from strings(child, pointer + f"/{index}")

    for contract in contracts:
        for key, value in contract.items():
            if key in {"id", "source", "source_id"}:
                continue
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            for text, pointer in strings(value, contract["source"] + "/" + escaped):
                for match in NAMED_REGION.finditer(text):
                    named_regions.append((contract["id"], match["name"].strip(' "“”`'), pointer, match[0].strip(" .;\n")))
                if AMOUNT_REGION.search(text):
                    amount_convention = amount_convention or pointer
                for match in NAMED_AMOUNTS.finditer(text):
                    named_amounts.extend((contract["id"], name, pointer, match[0]) for name in ui_names(match["names"]))
                for match in TABLE_COLUMNS.finditer(text):
                    columns = tuple(label[1:-1] for label in re.findall(QUOTED_LABEL, match["columns"]))
                    table_columns.setdefault(match["table"][1:-1], {}).setdefault(columns, pointer)
                for match in NAMED_RECORDS.finditer(text):
                    named_records.append((contract["id"], pointer, match))
                previous = None
                group = None
                navigation = None
                for match in DECLARED_ROLE.finditer(text):
                    role = (match.group(2) or match.group(3)).lower()
                    label = match.group(1)
                    if match.group(3):
                        label = re.sub(r"<([A-Za-z][\w .-]*)>", r"{\1}", label)
                    identity = (contract["id"], role, label)
                    declaration = identities.get(identity)
                    if declaration is None:
                        declaration = {"id": f"UI-{len(declarations)+1}", "requirement_id": contract["id"],
                                       "source": pointer, "evidence": match.group(0), "role": role,
                                       "label": label, "template": bool(re.search(r"\{[^{}]+\}", label))}
                        if role in {"status", "alert"}:
                            declaration["default_accessible_name"] = label
                            declaration["default_source"] = "website_defaults.feedback_names"
                        declarations.append(declaration)
                        identities[identity] = declaration
                    if role in NAVIGATION_ACTIONS and (owner := UNNAMED_NAVIGATION.match(text, match.end())):
                        unnamed_navigation.setdefault(declaration["id"], {
                            "container_role": "navigation", "container_source": pointer,
                            "container_evidence": text[match.start():owner.end()],
                        })
                    if role == "navigation" and (items := BARE_NAVIGATION_ACTIONS.match(text, match.end())):
                        actions = declaration.setdefault("navigation_actions", {})
                        names = re.sub(r' (?:views|actions)$', '', items["names"])
                        for name in ui_names(names):
                            actions.setdefault(name, {"source": pointer, "evidence": text[match.start():items.end()]})
                    if role in {"region", "list"} and LINK_COLLECTION.match(text, match.end()):
                        declaration["destination_role"] = "link"
                    if role in {"button", "link"} and (equivalent := EQUIVALENT_ROLE.match(text, match.end())):
                        alternative = (equivalent.group(1) or equivalent.group(2)).lower()
                        if alternative != role:
                            declaration["role_alternatives"] = [alternative]
                            declaration["role_alternative_source"] = pointer
                            declaration["role_alternative_evidence"] = text[match.start():equivalent.end()]
                    if previous:
                        previous_match, parent = previous
                        connector = text[previous_match.end():match.start()]
                        if (navigation and role == "region" and not declaration["template"]
                                and NEXT_SENTENCE.fullmatch(connector) and (update := VIEW_UPDATE.match(text, match.end()))):
                            anchor, owner = navigation
                            view_edges.setdefault(owner["id"], {})[declaration["id"]] = {
                                "source": pointer, "evidence": text[anchor.start():update.end()]}
                        within = (re.fullmatch(r",\s*", connector) and
                                  re.search(r"(?:^|[.!?]\s+)\s*(?:within|inside)\s+$",
                                            text[:previous_match.start()], re.I))
                        owned_list = (parent["role"] in CONTAINER_ROLES
                                      and OWNED_CONTENT_LIST.fullmatch(connector))
                        if role in NAVIGATION_ACTIONS and parent["role"] == "navigation" and NAVIGATION_LIST_START.fullmatch(connector):
                            navigation = (previous_match, parent)
                        elif role not in NAVIGATION_ACTIONS or not NAVIGATION_LIST_CONTINUATION.fullmatch(connector):
                            navigation = None
                        if navigation:
                            anchor, owner = navigation
                            group = None
                            edges.setdefault(declaration["id"], {})[owner["id"]] = {
                                "container_evidence": text[anchor.start():match.end()],
                                "container_source": pointer}
                        elif role in CONTAINER_ROLES and re.fullmatch(r"\s+(?:within|inside)\s+", connector, re.I):
                            group = None
                            edges.setdefault(parent["id"], {})[declaration["id"]] = {
                                "container_evidence": text[previous_match.start():match.end()],
                                "container_source": pointer}
                        elif parent["role"] in CONTAINER_ROLES and (
                                re.fullmatch(r"\s+(?:with|containing)\s+", connector, re.I) or within or owned_list):
                            group = (previous_match, parent, None if owned_list else role) if not within else None
                            edges.setdefault(declaration["id"], {})[parent["id"]] = {
                                "container_evidence": text[previous_match.start():match.end()],
                                "container_source": pointer}
                        elif (parent["role"] in CONTAINER_ROLES and not parent["template"]
                              and role in NAVIGATION_ACTIONS and (
                                  re.fullmatch(r"\s+(?:contains|offers)\s+", connector, re.I)
                                  or (re.fullmatch(r",\s*(?:(?:click|select|press)(?:ing)?\s+)?", connector, re.I)
                                      and re.search(r"(?:^|[.!?\n])\s*(?:in|within|inside)\s+"
                                                    r"(?:[\w -]{1,60}['’]s?\s+)?$",
                                                    text[:previous_match.start()], re.I)))):
                            # A named area may contain many independently scoped rows.
                            group = None
                            defaults.setdefault(declaration["id"], {})[parent["id"]] = {
                                "source": pointer, "evidence": text[previous_match.start():match.end()]}
                        elif group and group[2] in (None, role) and re.fullmatch(r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)",
                                                                          connector, re.I):
                            anchor, group_parent, _ = group
                            edges.setdefault(declaration["id"], {})[group_parent["id"]] = {
                                "container_evidence": text[anchor.start():match.end()], "container_source": pointer}
                        else:
                            group = None
                    previous = (match, declaration)
    for rid, pointer, match in named_records:
        owners = [identities[key] for role in ("region", "list")
                  if (key := (rid, role, match["collection"])) in identities]
        if len(owners) != 1:
            continue
        roles = list(dict.fromkeys(role.lower().removesuffix("s")
                                  for role in re.findall(RECORD_ROLE, match["roles"], re.I)))
        label = re.sub(r"<([A-Za-z][\w .-]*)>", r"{\1}", match["name"][1:-1])
        if not re.search(r"\{[^{}]+\}", label):
            continue
        identity = (rid, roles[0], label)
        if identity in identities:
            continue
        evidence = match.group(0).strip()
        record = {"id": f"UI-{len(declarations)+1}", "requirement_id": rid, "source": pointer, "evidence": evidence,
                  "role": roles[0], "label": label, "template": True, "record_identity": True}
        if len(roles) > 1:
            record.update(role_alternatives=roles[1:], role_alternative_source=pointer,
                          role_alternative_evidence=evidence)
        declarations.append(record)
        identities[identity] = record
        edges[record["id"]] = {owners[0]["id"]: {"container_source": pointer, "container_evidence": evidence}}
    # Preserve the IDs of existing explicit declarations. Prose evidence can add a
    # declaration, while an explicit incompatible role in its requirement takes precedence.
    prose_regions = [(rid, name, pointer, evidence, None) for rid, name, pointer, evidence in named_regions]
    if amount_convention:
        prose_regions.extend((*item, amount_convention) for item in named_amounts)
    for rid, label, pointer, evidence, convention in prose_regions:
        if any(owner == rid and name == label for owner, _, name in identities):
            continue
        declaration = {"id": f"UI-{len(declarations)+1}", "requirement_id": rid, "source": pointer,
                       "evidence": evidence, "role": "region", "label": label, "template": False}
        if convention is None:
            declaration["prose_region"] = True
        else:
            declaration["amount_region_source"] = convention
        declarations.append(declaration)
        identities[rid, "region", label] = declaration
    parents = {child: next(iter(candidates)) for child, candidates in edges.items() if len(candidates) == 1}
    for declaration in declarations:
        columns = table_columns.get(declaration["label"], {})
        if declaration["role"] in {"table", "grid", "treegrid"} and len(columns) == 1:
            labels, source = next(iter(columns.items()))
            declaration.update(columns=list(labels), columns_source=source)
        child = declaration["id"]
        views = view_edges.get(child, {})
        if len(views) == 1:
            view, evidence = next(iter(views.items()))
            declaration["view_container"] = {"declaration": view, **evidence}
        parent = parents.get(child)
        cursor, seen = parent, {child}
        while cursor is not None and cursor not in seen:
            seen.add(cursor)
            cursor = parents.get(cursor)
        if parent is not None and cursor is None:
            declaration.update(container=parent, **edges[child][parent])
        elif len(edges.get(child, {})) > 1:
            declaration["container_options"] = [
                {"container": option, **evidence} for option, evidence in edges[child].items() if option != child]
        elif child not in edges and child in unnamed_navigation:
            declaration.update(unnamed_navigation[child])
        elif child not in edges and len(defaults.get(child, {})) == 1:
            owner, evidence = next(iter(defaults[child].items()))
            declaration["default_container"] = {"declaration": owner, **evidence}
    return declarations


def repair_context(raw, case, failure, declarations):
    """Keep the generated selector separate from the cited scenario's actual outcome."""
    source = case.get("scenario_id")
    try:
        scenario = resolve_source(raw, source)
    except ValueError:
        return {}
    if not isinstance(scenario, dict):
        return {}
    result = {"source": source}
    if failure.get("source") != case.get("source"):
        failure = {}
    step = failure.get("step") or {}
    if step:
        result["generated_step"] = {k: step[k] for k in ("number", "op", "check", "allowed_values") if k in step}
    target = step.get("target") or {}
    if target.get("one_of_roles"):
        result["generated_step"].update(one_of_roles=target["one_of_roles"], match_count=1)
    declaration = declarations.get(target.get("declaration"), {})
    if declaration:
        result["selector_owner"] = declaration["requirement_id"]
    steps = scenario.get("steps")
    if not isinstance(steps, list) or not steps:
        description = scenario.get("description", scenario)
        text = description.get("text") if isinstance(description, dict) else description
        if isinstance(text, str):
            label = declaration.get("label") or target.get("name") or target.get("text")
            start = max(0, text.find(label) - 200) if isinstance(label, str) and label else 0
            result["description_excerpt"] = text[start:start + 700]
        return result
    # Browser step numbers and source step numbers have different meanings.
    clauses = [{k: part[k] for k in ("When", "Then") if isinstance(part.get(k), str)}
               for part in steps if isinstance(part, dict)]
    if clauses and all(clauses) and sum(len(v) for clause in clauses for v in clause.values()) <= 1200:
        result["original"] = clauses
    if not step.get("allowed_values") and step.get("number") in case.get("source_bound_checks", ()):
        result["identity_from_source"] = True
    return result


def compile_requirements(directory: Path) -> tuple[dict, dict]:
    """Preserve original clauses and metadata while indexing their requirement owners."""
    original = (directory / "requirements.yaml").read_text(encoding="utf-8-sig")
    raw = yaml.safe_load(original)
    tree = RequirementTree(raw)

    def nodes(node, pointer):
        yield node, pointer
        children = node.get("children")
        if isinstance(children, list):
            for index, child in enumerate(children):
                if isinstance(child, dict):
                    yield from nodes(child, f"{pointer}/children/{index}")

    contracts = []
    for rid, (node, pointer) in zip(tree.requirements, nodes(raw, "")):
        # Keep every source field other than containment, which has its own index.
        contract = {key: value for key, value in node.items() if key != "children"}
        if node.get("id") != rid:
            contract["source_id"] = node.get("id")
        contract.update(id=rid, source=f"requirements.yaml#{pointer}")
        contracts.append(contract)
    materials = collect_materials(directory)
    canonical = json.loads(json.dumps(raw, ensure_ascii=False, default=str))
    compiled = {
        "source_sha256": sha256(original.encode("utf-8")).hexdigest(),
        "requirement_sha256": sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
        "contracts": contracts,
        "ui_declarations": ui_declarations(contracts),
        "children": tree.children,
        "implementation_ids": [rid for rid in tree.requirements
                               if tree.own_steps[rid] or not tree.children[rid]],
        "materials": [{key: value for key, value in record.items() if key != "text"}
                      for record in materials["files"]],
        "warnings": [*materials["warnings"], *({"generated_id": rid} for rid in tree.generated_ids)],
        "website_defaults": {
            "workflow_controls": "When the original role is unspecified, workflow actions use native buttons, "
                "including controls opening creation forms or editors even when the URL changes. "
                "Keep navigation and record destination links as links. "
                "Explicit roles and allowed alternatives in the original requirements take precedence.",
            "feedback_names": "When a requirement identifies status/alert feedback by a specific message, "
                "default its accessible name to that message. Exclude child action captions. "
                "Explicit requirements for another name or an unnamed element take precedence.",
            "landmark_names": "A navigation, region or dialog identified by name uses that accessible name. "
                "Its name alone does not require a separate visible heading or text node. "
                'Generic div, span and p elements with aria-label do not expose the region role. '
                'Every named region needs an explicit role="region" or a section with aria-label. '
                              "Give a container (section, div, form, or region) a different aria-label from any "
                              "inner field (input, textarea, or select) unless the requirement explicitly "
                              "declares both with the same name. "
                "Explicit original role, name and visible-text requirements take precedence.",
        },
    }
    implementation_ids = set(compiled["implementation_ids"])
    scenario_sources = {}
    for contract in contracts:
        rid = contract["id"]
        if rid not in implementation_ids:
            continue
        scenarios = contract.get("scenarios")
        sources = []
        if isinstance(scenarios, list):
            sources = [f"{contract['source']}/scenarios/{index}"
                       for index, scenario in enumerate(scenarios) if isinstance(scenario, dict)]
        for source in sources or [contract["source"]]:
            scenario_sources[source] = rid
    compiled["scenario_sources"] = scenario_sources
    return raw, compiled
