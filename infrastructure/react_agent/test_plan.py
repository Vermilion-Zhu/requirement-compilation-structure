"""Experimental typed browser-test plans compiled by a fixed Playwright backend."""

from hashlib import sha256
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re

from infrastructure.react_agent.requirements import CONTAINER_ROLES, compile_requirements, resolve_source
from infrastructure.react_agent.provenance import fingerprint
from infrastructure.utils.files import save_json, save_text


ACTIONS = {"click", "dblclick", "hover", "fill", "press", "select_option", "check", "uncheck", "expect", "goto",
           "reload", "remember_number", "remember_count", "viewport"}
ASSERTIONS = {"visible", "hidden", "count", "count_delta", "text", "contains_text", "not_contains_text", "value", "attribute",
              "accessible_name", "checked", "record_keys", "relative_order", "numeric_order", "url",
              "number_delta", "integer_at_least", "integer_at_most", "in_viewport", "focused"}
BASELINE_OFFSET = re.compile(r"\bbaseline\s*([+\-−])\s*([0-9]{1,12})(?![\w%]|[.,][0-9])", re.IGNORECASE)
BASELINE_RESTORATION = re.compile(r"\brestor(?:e|es)\b[^.;\r\n]{0,140}\bbaseline\b", re.IGNORECASE)
VIEWPORT_SIZE = re.compile(
    r"\b(?:resize|set)\s+(?:the\s+)?(?:browser\s+)?viewport\s+to\s+(\d{2,4})\s*[x×]\s*(\d{2,4})\b",
    re.IGNORECASE,
)
VIEWPORT_OUTCOME = re.compile(
    r"\b(?:is|appears)\s+(?:in|within)\s+(?:[a-z'’-]+\s+){0,5}viewport\b", re.IGNORECASE,
)
KEYBOARD_FOCUS_OUTCOME = re.compile(r"\b(?:receives|has|retains)\s+keyboard\s+focus\b", re.IGNORECASE)
# getByRole's public role union in the pinned Playwright 1.55.0 driver.
PLAYWRIGHT_ROLES = frozenset("""
    alert alertdialog application article banner blockquote button caption cell checkbox code columnheader
    combobox complementary contentinfo definition deletion dialog directory document emphasis feed figure
    form generic grid gridcell group heading img insertion link list listbox listitem log main marquee math
    meter menu menubar menuitem menuitemcheckbox menuitemradio navigation none note option paragraph
    presentation progressbar radio radiogroup region row rowgroup rowheader scrollbar search searchbox
    separator slider spinbutton status strong subscript superscript switch tab table tablist tabpanel term
    textbox time timer toolbar tooltip tree treegrid treeitem
""".split())
CHECKABLE_ROLES = {"checkbox", "radio", "switch", "menuitemcheckbox", "menuitemradio"}
RECORD_ROLES = {"row", "listitem", "group", "region", "article"}
VARIABLE = re.compile(r"\$\{([\w.]+)\}")
DECLARATION_SLOT = re.compile(r"\{([^{}]+)\}")
EXCLUSION_CLAUSES = tuple(re.compile(expression, re.I | re.M) for expression in (
    r"(?:^|[.;]\s+)\s*(?P<owner>[^;\r\n.!?]+?)['’]s\s+"
    r"(?P<child>[^;\r\n.!?]+?)\s+(?:does|do|must)\s+not\s+contain\b",
    r"(?:^|[.;]\s+)\s*(?:within|inside)\s+(?P<owner>[^,;\r\n.!?]+?),\s*"
    r"(?P<child>[^;\r\n.!?]+?)\s+(?:does|do|must)\s+not\s+contain\b",
))
SCOPED_ACTION_CLAUSE = re.compile(
    r"(?:Open|Click|Select|Choose|Activate) (?P<items>[^.;\n]+?) (?:in|through|from) (?P<area>[^.;\n]+)[.;]?",
    re.I)

PLAN_INSTRUCTIONS = """Compile original website requirements into executable browser-test plans.
Return {"cases":[{"requirement_id":"...","source":"requirements.yaml#/...",
"title":"...","variables":{"title":{"value":"example","unique":true}},"steps":[...]}]}.
Cover every key of scenario_sources with real assertions. Cite the assigned scenario pointer
or a clause beneath it in each case's source. A requirement without explicit scenarios uses
its requirement pointer or a clause beneath it. Use distinct case titles within a requirement.
When a scenario_sources pointer targets a requirement without an explicit scenarios list
(or a single scenario whose requirement description states additional validation rejections,
permission denials, derived/formula recalculations, sorting/filtering modes, or aggregation
workflows not covered by sibling scenarios), emit 2 to 3 focused cases citing that pointer
with distinct titles so positive persistence, state/calculation updates, and
rejection/permission rules are independently tested using declared controls.
If given missing_scenarios for correction, return cases only for those pointers.
Each case must independently prepare
its own records through the UI. Use variables for isolated identities and reference them
as ${title} in strings. Literal content variables can omit unique.
For format-constrained values, place ${unique} inside a valid value template, such as
user+${unique}@example.com with unique=true. The marker becomes hexadecimal identity
text, while ordinary unique titles receive a bracketed suffix. Preserve field format,
length limits and negative test data. Fixed seed credentials must remain literal.
Keep actions grounded in original Given/When/Then outcomes. Cover identity, rejection
and reload when required. Keep reload and actions that open a form in the source order.
When an outcome compares a displayed integer with its prior value, use
{"op":"remember_number","target":{...},"key":"before"} before the change, then
{"op":"expect","check":"number_delta","target":{...},"key":"before","value":10}
to check an increase of 10. Use 0 to confirm a required restoration after the UI settles.
For explicit baseline+N or baseline-N outcomes, include the signed comparison.
For a rejected creation or unauthorized deletion in a collection, check hidden on the unique submitted value when one was entered, or snapshot existing items before the attempt with {"op":"remember_count","target":{...},"key":"before"} and check {"op":"expect","check":"count_delta","target":{...},"key":"before","value":0} afterward; never use not_contains_text with an unsubmitted literal name or assume count is 0.
When the scenario resizes the viewport, use {"op":"viewport","width":390,"height":844}
with the stated dimensions before testing the responsive behavior. Use check "in_viewport"
for a target the user must see within the current viewport after the stated action.
Use check "focused" for the named recipient of keyboard focus. Drive existing focus
with targetless press actions when verifying a Tab traversal.
For source-defined filter modes with distinguishable data, verify their different returned records.
When the source opens a record, reloads, then opens its editor, verify the editor fields
after that sequence.
Apply website_defaults to properties the original source leaves unspecified, including action roles.
After asynchronous submissions, assert the original success state before continuing navigation.
Click the dialog's close or submit control and assert the dialog is hidden when the workflow closes it.
Target declared named regions directly by role and name or declaration, without using loose ancestor text.
Scope global navigation links to their owning navigation landmark. Use role-only scope if the source gives no name.
When two named navigation areas offer the same action, use within to select the one
in the scenario. Keep actions in a named region when the scenario places them there.
Keep prose-declared named amount regions in the row or panel they belong to.
If the source allows different pages after an action, return through the stated entry path
and reach the common destination from there. Avoid a click available in only one allowed state.
Start each case with goto using the original entry path.
When cases repeat the same source-required navigation, return one top-level entries item and
reference it with {"op":"enter","entry":"openItem"} in each case, even for different records.
For example, "entries":{"openItem":{"source":"requirements.yaml#/children/0/scenarios/0/steps/0/When",
"click":{"role":"link","name":"${itemTitle}","within":{"role":"region","name":"Results"}},
"arrival":{"role":"heading","name":"${itemTitle}"}}}. Each case defines itemTitle in its own variables.
Use an arrival target that distinguishes the detail from the list and is absent before the click.
The compiler expands this into ordinary browser steps. Do not jump from seeing an item title
in a list to checking its detail.

Steps have op and relevant fields. goto uses url (same-origin path), reload has no target.
For source workflows with different signed-in users, give each a separate session using
{"op":"goto","url":"/","actor":"reviewer"}. A new actor starts with empty browser storage;
returning to an existing actor retains that session. Without actor, keep using the current
session. All actors share the case's application data and sign in through the visible UI.
Other steps use target. A target is {role,name}, {text}, or {declaration:"UI-id"}.
Targets can have within with another target. Role/name matching is exact.
Check each outcome at its source-defined owner. When multiple records are displayed,
locate each by identity and check its values and controls there. Swapping two records'
different values must fail even if the collection still contains every expected string.
Use contains_text on the record for embedded text, or {text,within:recordTarget} for
standalone values. Use collection scope for membership, removal and ordering.
For a record identified by a table column, use {record:{column:"declared header",value:"case identity"},
within:{declaration:"table-id"}} only when that table and column are in ui_declarations.
When the source identifies a record by visible text without such a table declaration, use
{role:"row",record:{text:"exact identity"}} (or the original record role), scoped to the original collection if given.
Scope submits to the named form or dialog and notification actions to their feedback.
Prefer declarations for named records, ownership, accessible names and permitted roles.
Check uniqueness in the required scope and unrelated views separately.
Declaration targets omit name. If a declaration already supplies container, omit within
and let the backend apply that ownership. If it supplies container_options, select the
intended original container with within. Use within for originally unspecified ownership.
When a parent name repeats, include its source-defined outer scope in the within chain.
Declaration templates such as {title} use the case variable named title.
For descriptive slots such as {containing shelf name}, supply target bindings mapping
the exact slot to a case variable, e.g. {"declaration":"UI-id",
"bindings":{"containing shelf name":"shelfName"}}. Bind every slot, including any
templated automatic container. Bindings contain variable names, without ${...}.
Each target can bind the same declaration to a different object's variable.
If an explicit original clause overrides a declaration's default accessible name,
provide name_resolutions={"UI-id":{"name":"...","source":"requirements.yaml#/...",
"evidence":"exact original naming clause"}}. An explicitly unnamed element uses name="".
Actions are click, dblclick, hover, fill (value), press (value), select_option (value), check, uncheck.
A click or dblclick uses its target only. Put its actual label in target, never in a value field.
press may omit target to send a key (such as Enter, Escape, Tab, or Delete) to the currently focused element; fill on a gridcell edits the cell directly or through its active editor.
For a record from the given initial state, use its fixed name. A unique name must
refer to a record already created earlier in that case.
Assertions use op=expect, check=__ASSERTIONS__.
A url assertion omits target and sets value to the expected same-origin path (for example "/repos/demo").
For a table whose original source specifies independently readable record identities
and the expected complete result set, use record_keys. Select the table itself
with target={"role":"table"}, or use the named region containing the table. A title
or heading does not scope the table. Set key to the identity column's public header
and put identity strings in value. Use comparison="members" for an unordered set
and "ordered" for an explicit sort. Check the order after each sort action.
Example: {"op":"expect","check":"record_keys","target":{"role":"table"},
"key":"Reference","comparison":"ordered","value":["Order A","Order B"]}.
Use text for exact rendered status outputs and value for form fields and grid cells.
Use count for the number of matching elements, not the number displayed inside one.
For authored multiline content, keep the full value with line breaks in one text or contains_text check.
Attribute assertions additionally use key, such as aria-pressed, with a string value.
Use checked with a boolean value for checkbox and radio selection.
When a case fills a create/edit text field or checks its persisted value, also emit one
expect/attribute check with key="placeholder" for its empty-field hint. Use explicit hint text
verbatim. For a descriptive textbox name such as "Report title" or "Describe the issue",
assert that same text by default even if the source only names the textbox. A generic label
such as "Name" alone does not establish a hint. If the source says no placeholder, omit
the attribute check; an empty attribute value does not assert absence. Check each hint once
per form state in the batch, independently of the accessible name and prefilled value.
visible checks visibility. Assert required visible messages separately using text or
contains_text. A region's accessible name identifies it; numeric status counters and
other dynamic content need assertions derived from their original expected values.
An exact text target's own text cannot contain an unrelated identity. Check the title
and the independent identity separately or check the original containing region.
For relative order of named items, use check="relative_order", target set to their
containing region, list, or navigation, and items set to the distinct semantic targets in expected
order. For numeric sorting use check="numeric_order" with the collection as target,
one selector matching all displayed amounts or counts as items, and comparison="nondecreasing"
or "nonincreasing". Check live order before leaving the collection. Ties can appear in either order.
For explicit inclusive integer bounds on a displayed value, use check="integer_at_least"
or "integer_at_most" with an integer value and a stable target scoped to that record.
Check bounds and sorting separately. Never infer fixed values or a fixed order from mutable seeds.

Produce structured plans only. JavaScript, mock state and implementation-specific routes
are outside this test language. Use semantic UI actions and original evidence. Named
landmarks use accessible names; their names alone do not require separate visible text.
""".replace("__ASSERTIONS__", "|".join(sorted(ASSERTIONS)))


def playwright_role(role: str) -> str:
    """Use the spelling recognized for images by the pinned Playwright runner."""
    return "img" if role == "image" else role


def resolve_names(raw: dict, contracts: dict, resolutions: dict) -> dict:
    """Ground explicit name overrides before the fixed test backend applies defaults."""
    declarations = {item["id"]: deepcopy(item) for item in contracts["ui_declarations"]}
    for declaration in declarations.values():
        declaration["role"] = playwright_role(declaration["role"])
        if alternatives := declaration.get("role_alternatives"):
            declaration["role_alternatives"] = list(dict.fromkeys(map(playwright_role, alternatives)))
    owners = {item["id"]: item["source"] for item in contracts["contracts"]}
    if not isinstance(resolutions, dict):
        raise ValueError("Name resolutions must be a mapping")
    for uid, resolution in resolutions.items():
        if uid not in declarations or not isinstance(resolution, dict):
            raise ValueError("A name resolution needs a known UI declaration")
        source, evidence, name = (resolution.get(key) for key in ("source", "evidence", "name"))
        value = resolve_source(raw, source)
        if not isinstance(value, str) or not isinstance(evidence, str) or not evidence or evidence not in value:
            raise ValueError("A name resolution needs exact original evidence")
        owner = max((pointer for pointer in owners.values() if source == pointer or source.startswith(pointer + "/")), key=len)
        declaration_owner = owners[declarations[uid]["requirement_id"]]
        if declaration_owner != owner and not declaration_owner.startswith(owner + "/"):
            raise ValueError("Name evidence must belong to the requirement or its ancestors")
        if not isinstance(name, str):
            raise ValueError("An accessible name must be a string")
        literal = name.replace("${", "{")
        if name and (literal not in evidence or not re.search(r"accessible name|aria-label|aria-labelledby", evidence, re.I)):
            raise ValueError("Name evidence must explicitly identify the accessible name")
        if not name and not re.search(r"unnamed|no accessible name|without an accessible name", evidence, re.I):
            raise ValueError("An empty name needs explicit unnamed-element evidence")
        declarations[uid].update(resolved_accessible_name=literal, name_resolution=deepcopy(resolution))
    return declarations


def expand_entry_steps(steps: list, entries, raw: dict) -> list:
    expanded = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict) or step.get("op") != "enter":
            expanded.append(step)
            continue
        name = step.get("entry")
        if step.keys() != {"op", "entry"} or not isinstance(name, str) or not name.strip():
            raise ValueError(f"Step {index}: enter needs the name of a shared entry")
        if not isinstance(entries, dict) or name not in entries:
            raise ValueError(f"Step {index}: Unknown shared entry {name!r}")
        entry = entries[name]
        if not isinstance(entry, dict) or entry.keys() != {"source", "click", "arrival"}:
            raise ValueError(f"Shared entry {name!r} needs source, click and arrival")
        if not isinstance(resolve_source(raw, entry["source"]), str):
            raise ValueError(f"Shared entry {name!r} must cite a requirement clause")
        click, arrival = entry["click"], entry["arrival"]
        if not isinstance(click, dict) or not isinstance(arrival, dict) or click == arrival:
            raise ValueError(f"Shared entry {name!r} needs distinct click and arrival targets")
        expanded.extend((
            {"op": "expect", "check": "hidden", "target": deepcopy(arrival)},
            {"op": "click", "target": deepcopy(click)},
            {"op": "expect", "check": "visible", "target": deepcopy(arrival)},
        ))
    return expanded


def bind_seeded_profile(steps, scenario, declarations, descriptions):
    """A login example's profile caption belongs to its account, not every session."""
    accounts = {}
    for part in scenario.get("steps") or []:
        if not isinstance(part, dict) or not isinstance(part.get("Given"), str):
            continue
        for line in part["Given"].splitlines():
            if not line.lstrip().startswith("- ") or "display_name" not in line:
                continue
            try:
                data = json.loads(line.partition(":")[2])
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            for row in data.values():
                if isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k]
                                                for k in ("email", "password", "display_name")):
                    accounts.setdefault(row["email"], set()).add((row["password"], row["display_name"]))
    if not accounts:
        return []

    def identity(step):
        target = step.get("target") or {}
        if not isinstance(target, dict):
            return None, None
        decl = declarations.get(str(target.get("declaration")), {})
        return decl.get("role", target.get("role")), decl.get("label", target.get("name"))

    profiles = {}
    names = {name for rows in accounts.values() for _, name in rows}
    for decl in declarations.values():
        if decl["role"] not in {"button", "link"} or decl.get("template") or decl["label"] not in names:
            continue
        text = descriptions.get(decl.get("requirement_id"), "")
        match = re.search(re.escape('"' + decl["label"] + '"')
                          + r'[^.;\n]{0,45}?\b(?:(header|banner) )?profile action\b', text, re.I)
        if match:
            key = (decl["role"], decl["label"])
            profiles[key] = bool(match[1]) or profiles.get(key, False)
    bound = []
    for email, password, submit, check in zip(steps, steps[1:], steps[2:], steps[3:]):
        group = (email, password, submit, check)
        if [s.get("op") if isinstance(s, dict) else None for s in group] != ["fill", "fill", "click", "expect"]:
            continue
        if any("actor" in s for s in group[1:]) or check.get("check") != "visible":
            continue
        if [str(identity(s)[1]).casefold() for s in group[:2]] != ["email", "password"]:
            continue
        if str(identity(submit)[1]).casefold() not in {"log in", "login", "sign in"}:
            continue
        role, name = identity(check)
        if not isinstance(name, str) or not isinstance(role, str) or (role, name) not in profiles:
            continue
        rows = accounts.get(str(email.get("value")), set())
        if len(rows) != 1 or set(check["target"]) not in ({"declaration"}, {"role", "name"}):
            continue
        expected_password, display = next(iter(rows))
        if password.get("value") == expected_password and not VARIABLE.search(display):
            bound.append(check)
            if display != name:
                check["target"] = {"role": role, "name": display}
                if profiles[(role, name)]:
                    check["target"]["within"] = {"role": "banner"}
    return bound


class CaseCompiler:
    """One resolved requirement index per proposal. No case-local state survives a failure."""

    def __init__(self, raw, contracts, resolutions, *, annotate=False):
        self.raw = raw
        self.annotate = annotate
        self.known = set(contracts["implementation_ids"])
        self.owners = {item["id"]: item["source"] for item in contracts["contracts"]}
        self.descriptions = {item["id"]: str(item.get("description", "")) for item in contracts["contracts"]}
        self.scenario_sources = contracts["scenario_sources"]
        self.declarations = resolve_names(self.raw, contracts, resolutions)
        self.literals = {}
        self.named_containers = {}
        self.link_collections = set()
        self.scoped_buttons = {}
        self.declared_columns = {}
        self.record_collections = set()
        self.navigation_actions = {}
        self.navigation_owners = {}
        self.action_areas = {}
        self.named_amounts = set()
        self.global_nav_names = {"global navigation", "main navigation", "primary navigation",
                            "site navigation", "header navigation", "top navigation", "sidebar"}
        for declaration in self.declarations.values():
            label = self.declared_name(declaration)
            if declaration.get("amount_region_source"):
                self.named_amounts.add((declaration["requirement_id"], label))
            if declaration["role"] in CONTAINER_ROLES and not declaration.get("template"):
                self.action_areas.setdefault(label, []).append(declaration)
            if declaration["role"] == "navigation":
                for action in declaration.get("navigation_actions", {}):
                    self.navigation_actions.setdefault(action, {}).setdefault(label, set())
                    self.navigation_owners.setdefault(action, {}).setdefault(label, set()).add(declaration["requirement_id"])
            allowed = {declaration["role"], *declaration.get("role_alternatives", [])}
            if allowed and allowed <= {"link", "button"} and not declaration.get("template"):
                for uid in [declaration.get("container"), *(item["container"] for item in declaration.get("container_options", []))]:
                    parent = self.declarations.get(uid)
                    if parent and parent["role"] == "navigation":
                        parent_label = self.declared_name(parent)
                        self.navigation_actions.setdefault(label, {}).setdefault(parent_label, set()).add(frozenset(allowed))
                        self.navigation_owners.setdefault(label, {}).setdefault(parent_label, set()).update(
                            (declaration["requirement_id"], parent["requirement_id"]))
            if declaration["role"] in {"region", "list", "table", "grid", "treegrid", "group", "feed"} and label:
                self.record_collections.add((declaration["role"], label))
            if declaration.get("columns") and not declaration.get("template"):
                self.declared_columns[(declaration["role"], label)] = declaration["columns"]
            if declaration.get("destination_role") == "link" and not declaration.get("template"):
                self.link_collections.add((declaration["role"], label))
            if declaration["role"] == "button":
                for owner_id in [declaration.get("container"), *(option["container"] for option in declaration.get("container_options", []))]:
                    if owner_id:
                        owner = self.declarations[owner_id]
                        self.scoped_buttons.setdefault((owner["role"], self.declared_name(owner)), []).append(declaration)
            if not DECLARATION_SLOT.search(label):
                if declaration["role"] in CONTAINER_ROLES and not declaration.get("template"):
                    self.named_containers.setdefault(declaration["label"].casefold(), set()).add((declaration["role"], label))
                for role in [declaration["role"], *declaration.get("role_alternatives", [])]:
                    key = (declaration["requirement_id"], role, label)
                    self.literals.setdefault(key, []).append(declaration)

    def declared_name(self, declaration):
        return declaration.get("resolved_accessible_name", declaration.get("default_accessible_name", declaration["label"]))

    def referenced_declaration(self, selector):
        uid = selector.get("declaration")
        return self.declarations.get(uid) if isinstance(uid, str) else None

    def scope_identity(self, scope):
        if isinstance(scope, dict):
            declaration = self.referenced_declaration(scope)
            if declaration:
                return declaration["role"], self.declared_name(declaration)
            role, name = scope.get("role"), scope.get("name")
            if isinstance(role, str) and isinstance(name, str):
                return playwright_role(role), name
        return None

    def scope_chain(self, scope):
        seen = set()
        while isinstance(scope, dict):
            yield scope
            if "within" in scope:
                scope = scope["within"]
            else:
                declaration = self.referenced_declaration(scope)
                parent = declaration.get("container") if declaration else None
                if not parent or parent in seen:
                    break
                seen.add(parent)
                scope = {"declaration": parent}

    def scope_owners(self, scope, owners):
        """Match only source-linked owners actually named by the locator chain."""
        matches = set()
        for target_scope in self.scope_chain(scope):
            uid = target_scope.get("declaration")
            identity = self.scope_identity(target_scope) if uid is None else None
            matches.update(owner["id"] for owner in owners
                           if uid == owner["id"] or identity == (owner["role"], self.declared_name(owner)))
        return matches

    def bind_unnamed_container(self, selector, rid, location):
        if not isinstance(selector, dict):
            return None
        declaration = self.referenced_declaration(selector)
        role, name = selector.get("role"), selector.get("name")
        if declaration is None and isinstance(role, str) and isinstance(name, str):
            candidates = self.literals.get((rid, playwright_role(role), name), [])
            if len(candidates) == 1:
                declaration = candidates[0]
        if not declaration or not (owner_role := declaration.get("container_role")):
            return None
        scope = selector.setdefault("within", {"role": owner_role})
        if not any((self.referenced_declaration(parent) or {}).get("role", parent.get("role")) == owner_role
                   for parent in self.scope_chain(scope)):
            raise ValueError(f"{location}: {self.declared_name(declaration)!r} belongs inside {owner_role}. "
                             f"Use within for the container required by {declaration['container_source']}.")
        return declaration["container_source"]

    def related_requirement(self, first_id, second_id):
        if first_id == second_id:
            return True
        first_ptr, second_ptr = self.owners.get(first_id, ""), self.owners.get(second_id, "")
        return (not first_ptr.endswith("#") and second_ptr.startswith(first_ptr + "/")) or (
            not second_ptr.endswith("#") and first_ptr.startswith(second_ptr + "/")) or (
            first_ptr.endswith("#") or second_ptr.endswith("#"))

    def scoped_navigation(self, selector, rid, location):
        declaration = self.referenced_declaration(selector) or {}
        role = declaration.get("role", selector.get("role"))
        name = self.declared_name(declaration) if declaration else selector.get("name")
        if role not in {"link", "button"} or not isinstance(name, str) or not name:
            return None
        options = self.navigation_actions.get(name, {})
        parent = selector.get("within")
        if parent is None and (uid := declaration.get("container")):
            parent = {"declaration": uid}
        if parent is None and len(options) > 1:
            nav_owners = self.navigation_owners.get(name, {})
            relevant = [nav for nav in options
                        if nav.casefold() in self.global_nav_names
                        or any(self.related_requirement(rid, owner_id) for owner_id in nav_owners.get(nav, ()))]
            if len(relevant) > 1:
                raise ValueError(f"{location}: use within for {name!r} to select one navigation area: "
                                 + ", ".join(sorted(relevant)))
        identity = self.scope_identity(parent)
        if identity is None or identity[0] != "navigation" or not identity[1]:
            return None
        allowed_sets = options.get(identity[1])
        if declaration and declaration["role"] in {"link", "button"}:
            own = {declaration["role"], *declaration.get("role_alternatives", [])} & {"link", "button"}
            return next(iter(own)) if len(own) == 1 else "either"
        if allowed_sets:
            allowed = set.intersection(*(set(item) for item in allowed_sets))
            # Separate clauses may name the same undeclared-role action differently; the runtime
            # still requires exactly one link-or-button in that navigation area.
            return next(iter(allowed)) if len(allowed) == 1 else "either"
        candidates = [declaration] if declaration else self.literals.get((rid, role, name), [])
        if candidates:
            if any({"link", "button"} <= {item["role"], *item.get("role_alternatives", [])} for item in candidates):
                return "either"
            return role
        if allowed_sets is not None:
            return "either"
        return role

    def require_scope_choice(self, value, declaration):
        options = declaration.get("container_options", [])
        if options:
            containers = [self.declarations[option["container"]] for option in options]
            if len(self.scope_owners(value.get("within"), containers)) != 1:
                allowed = ", ".join(f'{self.declared_name(item)} ({item["id"]})' for item in containers)
                raise ValueError(f"Select one declared container with within for {declaration['label']!r}: {allowed}")

    def explicit_action_scopes(self, scenario_id, clauses):
        hints = {}
        for index, clause in enumerate(clauses if isinstance(clauses, list) else []):
            when = clause.get("When") if isinstance(clause, dict) else None
            match = SCOPED_ACTION_CLAUSE.fullmatch(when.strip()) if isinstance(when, str) else None
            if not match:
                continue
            name = match["items"].rsplit(" then ", 1)[-1].strip(' "`“”')
            area = match["area"].strip(' "`“”')
            candidate_roles = {d["role"] for d in self.action_areas.get(area, [])}
            if len(candidate_roles) == 1:
                hints.setdefault(name, {})[area] = f"{scenario_id}/steps/{index}/When"
        return hints

    def action_name(self, step):
        if not isinstance(step, dict) or step.get("op") != "click" or not isinstance(step.get("target"), dict):
            return None
        target = step["target"]
        declaration = self.referenced_declaration(target)
        if declaration:
            return self.declared_name(declaration) if declaration["role"] in {"link", "button"} else None
        return target.get("name") if target.get("role") in ("link", "button") else None

    def required_navigation_clicks(self, clauses, rid):
        """Require an explicit navigation action before accepting a plan for that scenario."""
        directives = [step["When"] for step in clauses if isinstance(step, dict)
                      and isinstance(step.get("When"), str)] if isinstance(clauses, list) else []
        clicks = set()
        for (requirement, role, name), candidates in self.literals.items():
            if requirement != rid or role not in {"button", "link"} or len(candidates) != 1:
                continue
            if candidates[0].get("container_role") != "navigation":
                continue
            directive = rf'^\s*Click\s+(?:the\s+)?["“`]?{re.escape(name)}["”`]?\s+navigation\s+{role}\b'
            if any(re.match(directive, text, re.I) for text in directives):
                clicks.add(name)
        return clicks

    def bind_reset_values(self, steps, outcome):
        """Keep both explicit reset values, only for the field after the named action."""
        action = None
        for step in steps:
            if step["op"] != "expect":
                action = self.action_name(step)
                continue
            if not action or step.get("check") != "value":
                continue
            field = self.referenced_declaration(step["target"]) or step["target"]
            label = field.get("label") or field.get("name")
            if not label or field.get("template") or field.get("role") not in {"spinbutton", "textbox"}:
                continue
            literal = r"(empty|-?\d+)"
            pattern = (rf"(?:^|[.;]\s+){re.escape(action)} "
                       rf"(?:restores [^.;]+?, and )?resets {re.escape(label)} to "
                       rf"{literal} or {literal}\.?\s*$")
            match = re.search(pattern, outcome)
            if match:
                values = ["" if v == "empty" else v for v in match.groups()]
                if step["value"] in values:
                    step["allowed_values"] = values

    def source_exclusions(self, scenario_id, source_steps, targeted_labels):
        """Read only explicit parent-scoped exclusions in the scenario's expected outcomes."""
        if not targeted_labels:
            return {}
        exclusions = {}
        for offset, source_step in enumerate(source_steps if isinstance(source_steps, list) else []):
            then = source_step.get("Then") if isinstance(source_step, dict) else None
            if not isinstance(then, str):
                continue
            for pattern in EXCLUSION_CLAUSES:
                for match in pattern.finditer(then):
                    owner, child = (match[key].strip(' "`“”').casefold() for key in ("owner", "child"))
                    # Repeated assertions about a child cannot be paired by name alone.
                    if targeted_labels.count(child) != 1:
                        continue
                    for identity in sorted(self.named_containers.get(owner, ())):
                        exclusions.setdefault(child, {})[identity] = f"{scenario_id}/steps/{offset}/Then"
        return exclusions

    def exclusion_label(self, step):
        if not isinstance(step, dict) or step.get("op") != "expect" or step.get("check") != "not_contains_text":
            return None
        selector = step.get("target")
        if not isinstance(selector, dict):
            return None
        declaration = self.referenced_declaration(selector)
        role = declaration["role"] if declaration else selector.get("role")
        label = declaration["label"] if declaration else selector.get("name")
        if not isinstance(role, str) or role not in CONTAINER_ROLES or not isinstance(label, str):
            return None
        return label.casefold()

    def bind_exclusion(self, step, choices, scenario_id, index):
        selector = step["target"]
        if "within" not in selector and len(choices) == 1:
            role, name = next(iter(choices))
            selector["within"] = {"role": role, "name": name}
        source = choices.get(self.scope_identity(selector.get("within")))
        if source is None:
            label = self.exclusion_label(step)
            expected = ", ".join(repr(name) for _, name in choices)
            raise ValueError(f"{scenario_id}, step {index}: exclusion for {label!r} must use within "
                             f"for the parent named in the source: {expected}.")
        return source

    def target(self, value, variables, used, rid, *, location="target"):
        if not isinstance(value, dict):
            raise ValueError("A UI action needs a target")
        fields = {"role", "name", "text", "declaration", "within", "bindings", "record"}
        if unknown := sorted(set(value) - fields):
            raise ValueError(f"{location}: Unknown target options {', '.join(map(repr, unknown))}; "
                             "use role/name, text, a declaration, or a source-declared record")
        source_declaration = self.referenced_declaration(value)
        if source_declaration and source_declaration.get("record_identity"):
            value.setdefault("record", True)
        record = value.get("record")
        text_record = isinstance(record, dict) and "text" in record
        column_record = "record" in value and record is not True and not text_record
        selectors = sum(key in value for key in ("role", "text", "declaration")) + column_record
        if selectors != 1:
            raise ValueError("A target needs exactly one role, text, declaration or record column selector")
        if "bindings" in value and "declaration" not in value:
            raise ValueError("Template bindings require a declaration target")
        role, label = value.get("role"), value.get("name")
        if isinstance(role, str):
            value["role"] = role = playwright_role(role)
        if isinstance(role, str) and isinstance(label, str):
            candidates = self.literals.get((rid, role, label), [])
            if len(candidates) == 1:
                declared = candidates[0]
                scope = value.get("within")
                if "container" in declared and "within" in value:
                    parent = self.declarations[declared["container"]]
                    parent_name = self.declared_name(parent)
                    scope_id = self.scope_identity(scope)
                    distinct_dialog = (parent["role"] == "dialog" and scope_id is not None
                                       and scope_id[0] == "dialog" and bool(scope_id[1]) and scope_id[1] != parent_name
                                       and any(other["role"] == declared["role"] and self.declared_name(other) == label
                                               and (owner := self.declarations.get(other.get("container")))
                                               and owner["role"] == "dialog" and self.declared_name(owner) == scope_id[1]
                                               for other in self.declarations.values()))
                    if not distinct_dialog and not self.scope_owners(scope, [parent]):
                        raise ValueError(f"Target scope disagrees with the declared container for {label!r}: "
                                         f"include {parent['role']} {parent_name!r} ({parent['id']}) in the within chain.")
                self.require_scope_choice(value, declared)
                if ("container" in declared or declared.get("role_alternatives")) and "within" not in value:
                    value["declaration"] = declared["id"]
                    del value["role"], value["name"]
        references = set()
        if "declaration" in value:
            uid = value["declaration"]
            if not isinstance(uid, str) or uid not in self.declarations:
                raise ValueError("Unknown UI declaration")
            declaration = self.declarations[uid]
            if "name" in value:
                raise ValueError("Declared names and ownership come from the compiled contract: " + json.dumps(value))
            if "within" in value and (owner := declaration.get("container")):
                parent = self.declarations[owner]
                name = self.declared_name(parent)
                scope = value["within"]
                direct_scope = ({key: item for key, item in scope.items() if key != "within"}
                                if isinstance(scope, dict) else {})
                same_owner = direct_scope == {"declaration": owner} or (
                    not parent.get("template") and direct_scope == {"role": parent["role"], "name": name})
                scope_key = self.scope_identity(scope)
                reused_for_another_record = (
                    declaration["requirement_id"] != rid and parent["role"] in {"region", "row", "listitem"}
                    and scope_key
                    and scope_key[0] == parent["role"] and bool(scope_key[1]))
                scoped_declaration = self.referenced_declaration(scope) if isinstance(scope, dict) else None
                inside_record = isinstance(scope, dict) and (
                    "record" in scope or (scoped_declaration and scoped_declaration.get("record_identity"))) and bool(
                    self.scope_owners(scope, [parent]))
                if not same_owner and not reused_for_another_record and not inside_record:
                    raise ValueError(f"Declared names and ownership come from the compiled contract: "
                                     f"use the declared container {name!r} ({owner}) for {declaration['label']!r}.")
                if same_owner and "within" not in scope and record is not True:
                    del value["within"]
            self.require_scope_choice(value, declaration)
            bindings = value.get("bindings", {})
            if not isinstance(bindings, dict) or any(not isinstance(key, str) or not isinstance(item, str)
                                                     for key, item in bindings.items()):
                raise ValueError("Template bindings must map slots to case variable names")
            names, chain = set(), set()
            current = declaration
            while current is not None:
                if current["id"] in chain:
                    raise ValueError("Cyclic declaration containers")
                chain.add(current["id"])
                if PLAYWRIGHT_ROLES.isdisjoint([current["role"], *current.get("role_alternatives", [])]):
                    raise ValueError(f"{location}: Unsupported Playwright role {current['role']!r} "
                                     f"in declaration {current['id']}")
                used.add(current["id"])
                name = self.declared_name(current)
                slots = DECLARATION_SLOT.findall(name)
                remainder = DECLARATION_SLOT.sub("", name)
                if "{" in remainder or "}" in remainder or any(not slot.strip() for slot in slots):
                    raise ValueError("Malformed declaration template")
                names.update(slots)
                container = current.get("container")
                if container and container not in self.declarations:
                    raise ValueError("Unknown declaration container")
                current = self.declarations.get(container)
            missing = sorted(name for name in names if bindings.get(name, name) not in variables)
            if bindings.keys() - names:
                hint = (f"use target.bindings to map these exact slots to case variable names: {sorted(names)!r}"
                        if names else "remove target.bindings; this declaration has no slots")
                raise ValueError(f"{location} {uid}: Template bindings contain unknown slots; {hint}")
            if missing:
                raise ValueError(f"{location} {uid}: Unbound declaration templates: {missing!r}; "
                                 "use target.bindings to map each slot to a defined variable name, without ${...}")
            references.update(bindings.get(name, name) for name in names)
        for field in ("role", "name", "text"):
            if field in value and (not isinstance(value[field], str) or not value[field]):
                raise ValueError("Target fields must be nonempty strings")
        if "role" in value and VARIABLE.search(value["role"]):
            raise ValueError("Roles must be declared statically")
        if "role" in value and value["role"] not in PLAYWRIGHT_ROLES:
            raise ValueError(f"{location}: Unsupported Playwright role {value['role']!r}. "
                             "Use a source-backed role or declaration; use {text} only for actual visible text.")
        for field in ("name", "text"):
            references.update(VARIABLE.findall(value.get(field, "")))
        if "within" in value:
            references.update(self.target(value["within"], variables, used, rid, location=f"{location}.within"))
        if record is True:
            declaration = self.referenced_declaration(value)
            if not declaration or declaration["role"] not in RECORD_ROLES:
                raise ValueError("A named record needs a declared record target")
            if "within" in value and self.scope_identity(value["within"]) not in self.record_collections:
                raise ValueError("Use the named record's declared collection")
        elif text_record:
            label = record["text"]
            if (record.keys() != {"text"} or not isinstance(label, str) or not label.strip()
                    or value.get("role") not in RECORD_ROLES):
                raise ValueError(f"{location}: a visible record identity needs a semantic record role and record.text")
            references.update(VARIABLE.findall(label))
        elif column_record:
            if (not isinstance(record, dict) or record.keys() != {"column", "value"}
                    or any(not isinstance(text, str) or not text.strip() for text in record.values())):
                raise ValueError("A record target needs a column and a nonempty identity value")
            if record["column"] not in self.declared_columns.get(self.scope_identity(value.get("within")), ()):
                raise ValueError(f"{location}: A record action needs a source-declared table and column; for an "
                                 "identity stated as visible text, use {role:\"row\",record:{text:\"exact identity\"}} "
                                 "with the original record role")
            references.update(VARIABLE.findall(record["value"]))
        return references

    def compile_case(self, case, entries):
        case = deepcopy(case)
        if (not isinstance(case, dict) or not isinstance(case.get("requirement_id"), str)
                or case["requirement_id"] not in self.known or not isinstance(case.get("title"), str) or not case["title"]):
            raise ValueError("Each case needs a known requirement and title")
        source = case.get("source", "")
        owner = self.owners[case["requirement_id"]]
        if not isinstance(source, str) or not (source == owner or source.startswith(owner + "/")):
            raise ValueError("A case must cite its original requirement")
        cited = resolve_source(self.raw, source)
        source_owner = max((pointer for pointer in self.owners.values()
                            if source == pointer or source.startswith(pointer + "/")), key=len)
        scenario_id = next((pointer for pointer, rid in self.scenario_sources.items() if rid == case["requirement_id"]
                            and (source == pointer or source.startswith(pointer + "/"))), None)
        if source_owner != owner or scenario_id is None:
            raise ValueError("A case must cite its assigned original scenario")
        if "scenario_id" in case and case["scenario_id"] != scenario_id:
            raise ValueError("The scenario ID disagrees with the original source pointer")
        case["scenario_id"] = scenario_id
        variables = case.get("variables", {})
        if not isinstance(variables, dict) or any(not isinstance(item, dict) or not isinstance(item.get("value"), str)
                or ("unique" in item and not isinstance(item["unique"], bool)) for item in variables.values()):
            raise ValueError("Case variables need string values and optional boolean uniqueness")
        if any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) for name in variables):
            raise ValueError("Case variable names must be identifiers")
        for item in variables.values():
            # Earlier plans used plain email values with unique=true. Preserve the
            # domain and put their identity inside the address instead of after it.
            if item.get("unique") and "${unique}" not in item["value"] and re.fullmatch(r"[^\s@]+@[^\s@]+", item["value"]):
                local, domain = item["value"].split("@")
                item["value"] = local[:31] + "+${unique}@" + domain
        steps = case.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError("Each case needs steps")
        if not isinstance(steps[0], dict) or steps[0].get("op") != "goto":
            raise ValueError("Each fresh browser case must start with navigation")
        case["steps"] = steps = expand_entry_steps(steps, entries, self.raw)
        scenario = cited if source == scenario_id else resolve_source(self.raw, scenario_id)
        original_steps = scenario.get("steps") if isinstance(scenario, dict) else None
        bound = bind_seeded_profile(steps, scenario, self.declarations, self.descriptions)
        used = set()
        unique_names = {name for name, item in variables.items() if item.get("unique")}
        supplied_variables = set()
        number_baselines = set()
        count_baselines = set()
        observed_deltas = []
        assertions = 0
        targeted_labels = [label for step in steps if (label := self.exclusion_label(step)) is not None]
        exclusions = self.source_exclusions(scenario_id, original_steps, targeted_labels)
        action_scopes = self.explicit_action_scopes(scenario_id, original_steps)
        actions = [self.action_name(step) for step in steps] if action_scopes else []
        navigation_clicks = self.required_navigation_clicks(original_steps, case["requirement_id"])
        for index, step in enumerate(steps, 1):
            operation = step.get("op") if isinstance(step, dict) else None
            if not isinstance(operation, str) or operation not in ACTIONS:
                raise ValueError(f"{scenario_id}, step {index}: Unknown browser-test operation {operation!r}. "
                                 f"Allowed: {', '.join(sorted(ACTIONS))}")
            if "within" in step:
                scope = step.pop("within")
                selector = step.get("target")
                if not isinstance(selector, dict) or selector.get("within", scope) != scope:
                    raise ValueError("Conflicting or missing target for step scope")
                selector["within"] = scope
            record_check = step["op"] == "expect" and step.get("check") == "record_keys"
            fields = {"op", "target", "url", "value", "key", "check"}
            if operation == "goto":
                fields.add("actor")
            if operation == "viewport":
                fields = {"op", "width", "height"}
            order_check = step["op"] == "expect" and step.get("check") in ("relative_order", "numeric_order")
            if record_check or (order_check and step["check"] == "numeric_order"):
                fields.add("comparison")
            if order_check:
                fields.add("items")
            if set(step) - fields:
                raise ValueError("Unknown browser-step options")
            choices = exclusions.get(self.exclusion_label(step)) if exclusions else None
            scope_source = self.bind_exclusion(step, choices, scenario_id, index) if choices else None
            if step["op"] == "goto":
                url = step.get("url")
                if not isinstance(url, str) or not url.startswith("/") or url.startswith("//") or "\\" in url:
                    raise ValueError("Test navigation must use a same-origin path")
                actor = step.get("actor")
                if "actor" in step and (not isinstance(actor, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", actor)):
                    raise ValueError(f"{scenario_id}, step {index}: actor must be a static session name")
                supplied_variables.update(VARIABLE.findall(url))
            elif operation == "viewport":
                if any(type(step.get(side)) is not int or not 1 <= step[side] <= 4096 for side in ("width", "height")):
                    raise ValueError(f"{scenario_id}, step {index}: viewport needs integer width and height from 1 to 4096")
            elif step["op"] != "reload":
                selector = step.get("target")
                rid = case["requirement_id"]
                targetless_press = operation == "press" and "target" not in step
                url_expect = operation == "expect" and step.get("check") == "url"
                if url_expect and "target" in step:
                    raise ValueError(f"{scenario_id}, step {index}: URL assertions check the current page path without target")
                if not targetless_press and not url_expect:
                    name = self.action_name(step) if action_scopes else None
                    if isinstance(name, str) and len(areas := action_scopes.get(name, {})) == 1 and actions.count(name) == 1:
                        area, scope_source = next(iter(areas.items()))
                        candidates = self.action_areas[area]
                        declaration = self.referenced_declaration(selector) or {}
                        scope = selector.get("within") if isinstance(selector, dict) else None
                        if scope is None and (owner_id := declaration.get("container")):
                            scope = {"declaration": owner_id}
                        record_scoped = isinstance(scope, dict) and (
                            "record" in scope or (self.referenced_declaration(scope) or {}).get("record_identity"))
                        if scope is None:
                            selector["within"] = {"role": candidates[0]["role"], "name": area}
                        elif record_scoped and "within" not in scope and not (
                                self.referenced_declaration(scope) or {}).get("container"):
                            scope["within"] = {"role": candidates[0]["role"], "name": area}
                        elif not self.scope_owners(scope, candidates):
                            raise ValueError(f"{scenario_id}, step {index}: {name!r} uses {area!r} in the scenario. "
                                             "Supply that scope with within.")
                    if (operation == "expect" and isinstance(selector, dict) and "within" in selector
                            and selector.get("role") == "generic" and isinstance(selector.get("name"), str)
                            and (rid, selector["name"]) in self.named_amounts):
                        selector["role"] = "region"
                    checks_entry = operation == "click" or (operation == "expect" and step.get("check") == "visible")
                    if checks_entry:
                        owner_source = self.bind_unnamed_container(selector, rid, f"{scenario_id}, step {index}")
                        scope_source = scope_source or owner_source
                        if owner_source and operation == "click":
                            navigation_clicks.discard(self.action_name(step))
                    references = self.target(selector, variables, used, rid, location=f"step {index}: target")
                    if checks_entry and "within" not in selector and not selector.get("record"):
                        local = self.referenced_declaration(selector)
                        if not local:
                            matches = self.literals.get((rid, selector.get("role"), selector.get("name")), [])
                            local = matches[0] if len(matches) == 1 else None
                        if local and local["requirement_id"] == rid and (hint := local.get("default_container")):
                            selector["within"] = {"declaration": hint["declaration"]}
                            used.add(hint["declaration"])
                            scope_source = hint["source"]
                    if checks_entry:
                        role = self.scoped_navigation(selector, rid, f"{scenario_id}, step {index}")
                        if role and self.annotate:
                            step["navigation_role"] = role
                    if step["op"] == "click":
                        name = selector.get("name")
                        scope = self.scope_identity(selector.get("within"))
                        if (selector.get("role") in {"button", "link"} and name and scope in self.link_collections
                                and (rid, "button", name) not in self.literals
                                and not any(item.get("template") or self.declared_name(item) == name
                                            for item in self.scoped_buttons.get(scope, []))):
                            selector["role"] = "link"
                            if self.annotate:
                                step["unique_destination"] = True
                    if step["op"] in {"click", "dblclick"}:
                        if "value" in step:
                            raise ValueError(f"Put the element name in the {operation} target; {operation} does not accept value")
                        uninjected = (references & unique_names) - supplied_variables
                        if uninjected:
                            raise ValueError(f"{operation.capitalize()} uses a random identity before supplying it to the page: "
                                             + ", ".join(sorted(uninjected))
                                             + ". Use the exact name for a seeded record or create the record first.")
            if step["op"] in {"fill", "press", "select_option"}:
                if not isinstance(step.get("value"), str) or (step["op"] == "press" and not step["value"].strip()):
                    raise ValueError("This action needs a string value")
                supplied_variables.update(VARIABLE.findall(step["value"]))
            if operation in {"remember_number", "remember_count"}:
                key = step.get("key")
                used_baselines = number_baselines if operation == "remember_number" else count_baselines
                if (set(step) != {"op", "target", "key"} or not isinstance(key, str)
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in used_baselines):
                    raise ValueError(f"{scenario_id}, step {index}: {operation} needs a new identifier key and a target")
                used_baselines.add(key)
            if step["op"] == "expect":
                assertions += 1
                check = step.get("check")
                if not isinstance(check, str) or check not in ASSERTIONS:
                    raise ValueError("Unknown browser assertion")
                selector = step.get("target") or {}
                declaration = self.referenced_declaration(selector) if selector else None
                role = declaration["role"] if declaration else selector.get("role")
                if check == "value" and role == "status":
                    step["check"] = check = "text"
                if (check == "attribute" and step.get("key") == "checked" and role in CHECKABLE_ROLES
                        and step.get("value") in ("true", "false")):
                    step["check"] = check = "checked"
                    step["value"] = step["value"] == "true"
                    del step["key"]
                value = step.get("value")
                if check == "number_delta":
                    key = step.get("key")
                    if not isinstance(key, str) or key not in number_baselines:
                        raise ValueError(f"{scenario_id}, step {index}: number_delta needs a prior remember_number key")
                    if type(value) is not int or not -(2**53 - 1) <= value <= 2**53 - 1:
                        raise ValueError(f"{scenario_id}, step {index}: number_delta needs a safe integer offset")
                    observed_deltas.append((key, value))
                if check == "count_delta":
                    key = step.get("key")
                    if not isinstance(key, str) or key not in count_baselines:
                        raise ValueError(f"{scenario_id}, step {index}: count_delta needs a prior remember_count key")
                    if type(value) is not int or not -(2**53 - 1) <= value <= 2**53 - 1:
                        raise ValueError(f"{scenario_id}, step {index}: count_delta needs a safe integer offset")
                if check == "url":
                    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//") or "\\" in value:
                        raise ValueError("URL assertions need a same-origin path value")
                    if "key" in step or "comparison" in step or "items" in step:
                        raise ValueError("URL assertions only accept check and value")
                elif check in {"in_viewport", "focused"} and set(step) != {"op", "target", "check"}:
                    raise ValueError(f"{scenario_id}, step {index}: {check} only needs a target")
                elif check == "count" and (type(value) is not int or value < 0):
                    raise ValueError("Count assertions need nonnegative integers")
                if record_check:
                    scope = step["target"]
                    declaration = self.declarations.get(scope.get("declaration"))
                    role = declaration["role"] if declaration else scope.get("role")
                    named_region = role == "region" and (declaration or scope.get("name"))
                    if role not in {"table", "grid", "treegrid"} and not named_region:
                        raise ValueError("Record keys need a table or named region containing the table")
                    if not isinstance(step.get("key"), str) or not step["key"].strip():
                        raise ValueError("Record keys need a named identity column")
                    if step.get("comparison") not in ("members", "ordered"):
                        raise ValueError("Record keys need a members or ordered comparison")
                    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
                        raise ValueError("Record keys need a list of nonempty identity strings")
                    if len({" ".join(item.split()) for item in value}) != len(value):
                        raise ValueError("Record keys need distinct expected identities")
                elif order_check:
                    scope = step["target"]
                    scope_declaration = self.declarations.get(scope.get("declaration"))
                    scope_role = scope_declaration["role"] if scope_declaration else scope.get("role")
                    valid_scope = scope_role in {"region", "list", "group", "feed", "table", "grid", "treegrid"}
                    if not valid_scope and (check != "relative_order" or scope_role != "navigation"):
                        raise ValueError("Order checks need a semantic collection scope")
                    if "value" in step or "key" in step:
                        raise ValueError("Order checks use item targets, without a separate key or value")
                    items = step.get("items")
                    if check == "relative_order":
                        if not isinstance(items, list) or len(items) < 2:
                            raise ValueError("Relative order needs at least two record targets")
                    else:
                        if step.get("comparison") not in ("nondecreasing", "nonincreasing"):
                            raise ValueError("Numeric order needs a nondecreasing or nonincreasing comparison")
                        items = [items]
                    for position, item in enumerate(items, 1):
                        self.target(item, variables, used, case["requirement_id"], location=f"step {index}: item {position}")
                    if len({json.dumps(item, sort_keys=True) for item in items}) != len(items):
                        raise ValueError("Relative order needs distinct record targets")
                elif check in {"integer_at_least", "integer_at_most"}:
                    if type(value) is not int or abs(value) >= 2**53 or "key" in step or "text" in selector:
                        raise ValueError(f"{scenario_id}, step {index}: {check} needs a safe integer value "
                                         "and a stable role or declaration target, without key")
                elif check == "checked":
                    if role not in CHECKABLE_ROLES or type(value) is not bool or "key" in step:
                        raise ValueError("Checked assertions need a checkable role and a boolean value")
                elif check not in {"visible", "hidden", "count", "count_delta", "number_delta", "in_viewport", "focused"} and not isinstance(value, str):
                    raise ValueError("This assertion needs a string value")
                if check == "contains_text" and (exact := selector.get("text")):
                    if not VARIABLE.search(exact) and not VARIABLE.search(value):
                        normalize = lambda text: " ".join(re.sub(r"[\u200b\u00ad]", "", text).split())
                        if normalize(value) not in normalize(exact):
                            raise ValueError(f"{scenario_id}, step {index}: the exact text locator {exact!r} cannot "
                                             f"contain {value!r}. Check the identity in a separate target or its container.")
                if check == "attribute" and (not isinstance(step.get("key"), str) or not step["key"]):
                    raise ValueError("Attribute assertions need a key")
            missing = set(VARIABLE.findall(json.dumps(step, ensure_ascii=False))) - variables.keys()
            if missing:
                raise ValueError("Undefined case variables: " + ", ".join(sorted(missing)))
            if self.annotate and scope_source:
                step["scope_source"] = scope_source
        if self.annotate:
            for check in bound:
                check["_source_bound"] = True
        if not assertions:
            raise ValueError("Each case needs an executable assertion")
        if navigation_clicks:
            raise ValueError(f"{scenario_id}: the test must click the navigation control named in the When clause: "
                             + ", ".join(sorted(navigation_clicks)) + ". Opening its URL is insufficient.")
        if isinstance(original_steps, list):
            sizes = {(step["width"], step["height"]) for step in steps if step["op"] == "viewport"}
            for clause in original_steps:
                if not isinstance(clause, dict):
                    continue
                when = clause.get("When")
                if isinstance(when, str):
                    for width, height in VIEWPORT_SIZE.findall(when):
                        if (int(width), int(height)) not in sizes:
                            raise ValueError(f"{scenario_id}: original action requires a viewport of {width}×{height}")
                then = clause.get("Then")
                if isinstance(then, str):
                    if self.annotate and len(original_steps) == 1 and "resets " in then and " or " in then:
                        self.bind_reset_values(steps, then)
                    offsets = [int(magnitude) * (1 if sign == "+" else -1)
                               for sign, magnitude in BASELINE_OFFSET.findall(then)]
                    for offset in offsets:
                        if not any(delta == offset for _, delta in observed_deltas):
                            raise ValueError(f"{scenario_id}: original outcome baseline{offset:+d} requires "
                                             "remember_number before the action and number_delta afterward.")
                    if len(offsets) == 1 and offsets[0] != 0 and BASELINE_RESTORATION.search(then):
                        changed_keys = set()
                        restored = False
                        for key, delta in observed_deltas:
                            if delta == offsets[0]:
                                changed_keys.add(key)
                            elif delta == 0 and key in changed_keys:
                                restored = True
                                break
                        if not restored:
                            raise ValueError(f"{scenario_id}: the outcome restores the baseline; check a zero offset "
                                             "against the same key after checking the change.")
                    for pattern, check in ((VIEWPORT_OUTCOME, "in_viewport"), (KEYBOARD_FOCUS_OUTCOME, "focused")):
                        if pattern.search(then) and not any(step.get("check") == check for step in steps):
                            raise ValueError(f"{scenario_id}: use {check} for the corresponding original outcome")
        if number_baselines:
            # An unused snapshot cannot establish a delta. Keep the target check
            # without imposing the numeric parser's format on compound displays.
            consumed = {s["key"] for s in steps if s.get("check") == "number_delta" and s["op"] == "expect"}
            for s in steps:
                if s["op"] == "remember_number" and s["key"] not in consumed:
                    s.update(op="expect", check="visible")
                    del s["key"]
        if count_baselines:
            consumed_counts = {s["key"] for s in steps if s.get("check") == "count_delta" and s["op"] == "expect"}
            for s in steps:
                if s["op"] == "remember_count" and s["key"] not in consumed_counts:
                    raise ValueError(f"{scenario_id}: remember_count key {s['key']!r} requires a count_delta check")
        case["ui_checks"] = sorted(used)
        return case


def _compile_cases(raw, contracts, plan, require_coverage, annotate):
    if not isinstance(plan, dict):
        raise ValueError("A browser-test plan must be an object")
    candidates = plan.get("cases")
    if not isinstance(candidates, list) or (require_coverage and not candidates):
        raise ValueError("A test plan needs cases")
    compiler = CaseCompiler(raw, contracts, plan.get("name_resolutions", {}), annotate=annotate)
    cases = [compiler.compile_case(case, plan.get("entries")) for case in candidates]
    if len({(c["requirement_id"], c["title"]) for c in cases}) != len(cases):
        raise ValueError("Case titles must be unique within a requirement")
    if require_coverage:
        missing_requirements = compiler.known - {case["requirement_id"] for case in cases}
        if missing_requirements:
            raise ValueError("Missing requirement cases: " + ", ".join(sorted(missing_requirements)))
        missing = compiler.scenario_sources.keys() - {case["scenario_id"] for case in cases}
        if missing:
            raise ValueError("Missing scenario cases: " + ", ".join(sorted(missing)))
    return cases, compiler.declarations


def validate_plan(raw: dict, contracts: dict, plan: dict, *, require_coverage=True, _annotate_scope=False) -> list[dict]:
    return _compile_cases(raw, contracts, plan, require_coverage, _annotate_scope)[0]


def preserve_multiline_content(steps: list[dict]) -> list[dict]:
    """Check the full rendered value when a plan splits a submitted value into line lookups."""
    entered = {}
    checked = []
    index = 0
    while index < len(steps):
        step = steps[index]
        text = step.get("value")
        if step["op"] == "fill" and "\n" in text:
            lines = tuple(text.replace("\r\n", "\n").split("\n"))
            if all(lines):
                entered[lines] = text
        scope = (step.get("target") or {}).get("within")
        if (scope and step["op"] == "expect" and step.get("check") == "visible"
                and (first := (step.get("target") or {}).get("text"))):
            for lines in sorted(entered, key=len, reverse=True):
                if lines[0] != first:
                    continue
                expected = [{"op": "expect", "check": "visible", "target": {"text": line, "within": scope}}
                            for line in lines]
                if steps[index:index + len(lines)] == expected:
                    checked.append({"op": "expect", "check": "contains_text", "target": scope,
                                    "value": entered[lines]})
                    index += len(lines)
                    break
            else:
                checked.append(step)
                index += 1
            continue
        checked.append(step)
        index += 1
    return checked


def guard_view_transitions(case: dict, declarations: dict) -> None:
    """Keep a source-declared view container observable when its navigation selects a view."""
    navigations = {uid: item["view_container"] for uid, item in declarations.items() if "view_container" in item}
    if not navigations:
        return
    named_navigation = {}
    for uid, item in declarations.items():
        if item["role"] == "navigation":
            key = item["requirement_id"], item.get("resolved_accessible_name", item["label"])
            named_navigation[key] = uid
    steps, pending_check = [], None
    for step in case["steps"]:
        if pending_check and step["op"] != "expect":
            steps.append(pending_check)
            pending_check = None
        steps.append(step)
        if step["op"] != "click":
            continue
        selector = step["target"]
        if scope := selector.get("within"):
            navigation = scope.get("declaration")
            if navigation is None and scope.get("role") == "navigation":
                navigation = named_navigation.get((case["requirement_id"], scope.get("name")))
        else:
            navigation = declarations.get(selector.get("declaration"), {}).get("container")
        if view := navigations.get(navigation):
            target = view["declaration"]
            # Follow the view's assertions so an old panel cannot pass before loading completes.
            pending_check = {"op": "expect", "check": "visible", "target": {"declaration": target},
                             "scope_source": view["source"]}
            if target not in case["ui_checks"]:
                case["ui_checks"] = sorted([*case["ui_checks"], target])
    if pending_check:
        steps.append(pending_check)
    case["steps"] = steps


def reconcile_shared_clicks(cases: list[dict], declarations: dict) -> None:
    """Compare simple clicks after the same declared opener even if setup paths differ."""
    roles = {}
    for d in declarations.values():
        if not d.get("template"):
            label = d.get("resolved_accessible_name", d.get("default_accessible_name", d["label"]))
            roles.setdefault(label, set()).update([d["role"], *d.get("role_alternatives", [])])

    paths = {}
    for case in cases:
        route = chain = None
        for step in case["steps"]:
            if step["op"] == "expect":
                continue
            previous, chain = chain, None
            if step["op"] == "goto":
                route = (step.get("url"), step.get("actor"))
            if step["op"] != "click" or not route or step.get("actor") != route[1]:
                continue
            target = step["target"]
            if set(target) == {"declaration"}:
                d = declarations.get(target["declaration"])
                if not d or d.get("template") or d.get("container") or d.get("default_container"):
                    continue
                name = d.get("resolved_accessible_name", d.get("default_accessible_name", d["label"]))
                role = d["role"]
            elif set(target) == {"role", "name"}:
                name, role = target["name"], target["role"]
            elif set(target) == {"text"}:
                name, role = target["text"], "text"
            else:
                continue
            if not name or VARIABLE.search(name) or role not in {"button", "link", "menuitem", "text"}:
                continue
            if role in {"button", "link"} and roles.get(name) == {role}:
                chain = (route, role, name)
            elif previous and name not in roles and not step.get("unique_destination") and not step.get("navigation_role"):
                chain = (*previous, name)
                paths.setdefault(chain, []).append((role, step))

    for refs in paths.values():
        guesses = {role for role, _ in refs}
        if len(guesses) < 2 or not guesses.intersection({"button", "link"}):
            continue
        for role, step in refs:
            if role != "text":  # Keep exact visible-text checks intact.
                step["navigation_role"] = "menu_action" if "menuitem" in guesses else "either"


def reconcile_undeclared_action_roles(cases: list[dict], declarations: dict) -> None:
    """Compare action references within one scope, giving explicit roles priority."""
    reconcile_shared_clicks(cases, declarations)
    explicit_single_roles = set()
    local_roles = set()
    for item in declarations.values():
        if item["role"] in {"link", "button"} and not item.get("template"):
            allowed = {item["role"], *item.get("role_alternatives", [])}
            if not ({"link", "button"} <= allowed):
                label = item.get("resolved_accessible_name", item.get("default_accessible_name", item["label"]))
                explicit_single_roles.add(label)
                if item.get("requirement_id"):
                    local_roles.add((item["requirement_id"], label, item["role"]))

    def scope_key(within):
        if not isinstance(within, dict):
            return None
        parent_key = scope_key(within.get("within"))
        if uid := within.get("declaration"):
            decl = declarations.get(uid)
            if decl:
                label = decl.get("resolved_accessible_name", decl.get("default_accessible_name", decl["label"]))
                return (decl["role"], label, parent_key)
        if within.get("role") and within.get("name"):
            return (within["role"], within["name"], parent_key)
        return json.dumps(within, sort_keys=True)

    actions = {}
    def register(scope, name, role, target, *, declared=False, order=None):
        if scope is None or not name or VARIABLE.search(name):
            return
        actions.setdefault((scope, name), []).append((role, target, declared, order))
    for case in cases:
        # Unscoped actions need a common entry route and preceding interaction path.
        path = []
        for step in case["steps"]:
            previous = tuple(path)
            if step["op"] == "goto":
                path = [("goto", step.get("url"), step.get("actor"))]
            elif step["op"] != "expect":
                target = step.get("target") or {}
                if (step["op"] == "click" and target.get("role") in {"button", "link"}
                        and target.get("name") and not VARIABLE.search(target["name"])):
                    target = {**target, "role": "action"}
                path.append((step["op"], step.get("actor"), json.dumps(target, sort_keys=True)))
            if step.get("check") == "relative_order":
                for item in step["items"]:
                    if set(item) == {"role", "name"} and item["role"] in {"link", "button"}:
                        fixed = (case.get("requirement_id"), item["name"], item["role"]) in local_roles
                        register(scope_key(step["target"]), item["name"], item["role"], item,
                                 declared=fixed, order=step["items"])
            if not (step["op"] == "click" or (step["op"] == "expect" and step.get("check") == "visible")):
                continue
            if step.get("unique_destination") or step.get("navigation_role") in {"button", "link", "menu_action"}:
                continue
            selector = step.get("target") or {}
            role, name = selector.get("role"), selector.get("name")
            scope = scope_key(selector.get("within"))
            decl = declarations.get(selector.get("declaration"))
            if (decl and not decl.get("template") and not decl.get("role_alternatives")
                    and decl["role"] in {"link", "button"} and set(selector) == {"declaration", "within"}):
                label = decl.get("resolved_accessible_name", decl.get("default_accessible_name", decl["label"]))
                register(scope, label, decl["role"], step, declared=True)
            if ("declaration" in selector or role not in {"link", "button"} or not isinstance(name, str)
                    or set(selector) - {"role", "name", "within"}):
                continue
            if (scope is None and step["op"] == "click" and len(previous) > 1
                    and previous[0][0] == "goto" and previous[-1][0] == "click"
                    and set(selector) == {"role", "name"}):
                scope = ("path", previous)
            register(scope, name, role, step, declared=(case.get("requirement_id"), name, role) in local_roles)

    for (_, name), refs in actions.items():
        if len({role for role, *_ in refs}) < 2:
            continue
        declared = {role for role, _, fixed, _ in refs if fixed}
        if len(declared) > 1 or (not declared and name in explicit_single_roles):
            continue
        chosen = next(iter(declared), "either")
        for _, target, _, order in refs:
            if order is not None:
                if chosen != "either":
                    target["role"] = chosen
                # Don't force a component to render a second control to pass a sort check.
                for item in order:
                    if (set(item) == {"role", "name"} and item["role"] in {"link", "button"}
                            and item["name"] not in explicit_single_roles and not VARIABLE.search(item["name"])):
                        item["either_action"] = True
            else:
                target["navigation_role"] = chosen


def compile_plan(requirements: Path, output: Path, plan: dict, *, require_coverage=True) -> dict:
    """Produce code and its evidence manifest from the same validated case objects."""
    raw, contracts = compile_requirements(requirements)
    cases, declarations = _compile_cases(raw, contracts, plan, require_coverage, True)
    if not cases:
        raise ValueError("A compiled test suite needs at least one valid case")
    reconcile_undeclared_action_roles(cases, declarations)
    source_bound = {}
    for case in cases:
        case["steps"] = preserve_multiline_content(case["steps"])
        guard_view_transitions(case, declarations)
        # Number the checks after all step insertions. Only positions go into the manifest.
        bound = [i for i, step in enumerate(case["steps"], 1) if step.pop("_source_bound", False)]
        identity = json.dumps([case["scenario_id"], case["title"]], ensure_ascii=False)
        case["selection_tag"] = "@arc-" + sha256(identity.encode("utf-8")).hexdigest()
        if bound:
            source_bound[case["selection_tag"]] = bound
    scenario_sources = contracts["scenario_sources"]
    missing = sorted(scenario_sources.keys() - {case["scenario_id"] for case in cases})
    output = output.resolve()
    if output.exists() or output.is_relative_to(requirements.resolve()) or requirements.resolve().is_relative_to(output):
        raise ValueError("Use a new test-plan output separate from the original input")
    runtime = Path(__file__).with_name("plan_runtime.ts").read_text(encoding="utf-8")
    source = 'import { test } from "./application-fixture";\nimport { execute, type CasePlan } from "./plan-runtime";\n'
    source += "const cases: CasePlan[] = " + json.dumps(cases, ensure_ascii=False, indent=2) + ";\n"
    source += "const declarations = " + json.dumps(declarations, ensure_ascii=False, indent=2) + ";\n"
    source += '''for (const plan of cases) {
  test.describe(() => {
    test.setTimeout((30 + 2 * plan.steps.length) * 1000);
    test(plan.requirement_id + " / " + plan.title, { tag: plan.selection_tag }, async ({ applicationURL, page }) => {
      await execute(page, plan, declarations, applicationURL);
    });
  });
}
'''
    files = {"acceptance.spec.ts": source, "plan-runtime.ts": runtime,
             "application-fixture.ts": Path(__file__).with_name("application_fixture.ts").read_text(encoding="utf-8")}
    report = {"status": "COMPILED_PLAN", "source_sha256": contracts["source_sha256"],
              "compiler": fingerprint(PLAN_INSTRUCTIONS),
              "requirement_sha256": contracts["requirement_sha256"],
              "cases": [{"requirement_id": case["requirement_id"], "source": case["source"], "scenario_id": case["scenario_id"],
                         "file": "acceptance.spec.ts", "title": case["requirement_id"] + " / " + case["title"],
                         "selection_tag": case["selection_tag"],
                         **({"source_bound_checks": source_bound[case["selection_tag"]]} if case["selection_tag"] in source_bound else {}),
                         "ui_checks": case["ui_checks"], "step_count": len(case["steps"])} for case in cases],
              "resolved_accessible_names": {uid: item["resolved_accessible_name"] for uid, item in declarations.items()
                                            if "resolved_accessible_name" in item},
              "uncovered_scenarios": missing,
              "uncovered_requirements": sorted({scenario_sources[source] for source in missing}), "files": {}}
    used = {uid for case in cases for uid in case["ui_checks"]}
    report["unchecked_ui_declarations"] = [item for item in contracts["ui_declarations"] if item["id"] not in used]
    output.mkdir(parents=True)
    for name, content in files.items():
        save_text(output / name, content)
        report["files"][name] = sha256(content.encode("utf-8")).hexdigest()
    save_json(output / "test-plan.json", plan)
    save_json(output / "acceptance-manifest.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("-o", "--output-dir", required=True, type=Path)
    parser.add_argument("--plan", type=Path, help="Compile a local JSON plan without a model request")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    usage = None
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
    else:
        from infrastructure.react_agent.runner import ConversationModel
        _, contracts = compile_requirements(args.requirements)
        plan, usage = ConversationModel().generate(
            [{"role": "user", "content": json.dumps(contracts, ensure_ascii=False)}],
            args.timeout, instructions=PLAN_INSTRUCTIONS)
    report = compile_plan(args.requirements, args.output_dir, plan)
    if usage:
        report["usage"] = usage
        save_json(args.output_dir / "acceptance-manifest.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
