"""Validate the website test language and its deterministic Playwright backend."""

from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
import yaml

from infrastructure.react_agent.prompt import INSTRUCTIONS
from infrastructure.react_agent.requirements import compile_requirements, resolve_source
from infrastructure.react_agent.test_plan import (
    compile_plan, reconcile_undeclared_action_roles, resolve_names, validate_plan,
)
from infrastructure.react_agent.verification import BrowserSuite, verification_feedback


class BrowserPlans(unittest.TestCase):
    def test_named_container_owns_action_but_not_the_result_of_opening_it(self):
        for sentence in (
            'In "Orders"(role=region), "Review"(role=button)',
            'In Settings\' "Orders"(role=region), clicking "Review"(role=button)',
            'Inside "Orders"(role=region), select "Review"(role=button)',
            '"Orders"(role=region) contains "Review"(role=button)',
            '"Orders"(role=region) offers "Review"(role=button)',
        ):
            with self.subTest(sentence=sentence):
                raw, contracts, plan = self.scoped_plan(
                    sentence + ' opens "Details"(role=dialog).', [
                        {"op": "click", "target": {"role": "button", "name": "Review"}},
                        {"op": "expect", "check": "visible", "target": {"role": "dialog", "name": "Details"}}])
                owner, action, result = contracts["ui_declarations"]
                self.assertEqual(action["default_container"]["declaration"], owner["id"])
                self.assertNotIn("default_container", result)
                [case] = validate_plan(raw, contracts, plan, _annotate_scope=True)
                self.assertEqual(case["steps"][1]["target"]["within"], {"declaration": owner["id"]})
                self.assertEqual(case["steps"][1]["scope_source"], "requirements.yaml#/description")
                row = {"role": "row", "name": "Order 42"}
                plan["cases"][0]["steps"][1]["target"]["within"] = row
                [case] = validate_plan(raw, contracts, plan)
                self.assertEqual(case["steps"][1]["target"]["within"], row)

    def test_no_owner_inferred_across_sentences_or_after_leaving_container(self):
        for connector in ('. Outside it, ', ', leave it before clicking ', ' does not contain '):
            _, contracts, _ = self.scoped_plan(
                'In "Orders"(role=region)' + connector + '"Review"(role=button).', [])
            self.assertNotIn("container", contracts["ui_declarations"][1])
            self.assertNotIn("default_container", contracts["ui_declarations"][1])

    def test_explicit_unnamed_navigation_owns_its_action(self):
        link = {"role": "link", "name": "Open account"}
        raw, contracts, plan = self.scoped_plan(
            'Clicking "Open account"(role=link) in navigation opens the account form. '
            'The form also has a "Submit"(role=button) action.',
            [{"op": "click", "target": link},
             {"op": "expect", "check": "visible", "target": {"role": "button", "name": "Submit"}}],
        )
        [case] = validate_plan(raw, contracts, plan, _annotate_scope=True)
        step = case["steps"][1]
        self.assertEqual(step["target"]["within"], {"role": "navigation"})
        self.assertEqual(step["scope_source"], "requirements.yaml#/description")
        self.assertNotIn("within", case["steps"][2]["target"])

        link["within"] = {"role": "banner"}
        with self.assertRaisesRegex(ValueError, "inside navigation"):
            validate_plan(raw, contracts, plan)

    def test_explicit_navigation_action_cannot_be_replaced_with_goto(self):
        requirements = {"id": "R", "description": 'Clicking "Open account"(role=link) in navigation opens the form.',
                        "scenarios": [{"id": "S", "steps": [{"When": "Click the Open account navigation link.",
                                                              "Then": "The account form is visible."}]}]}
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(requirements), encoding="utf8")
        raw, contracts = compile_requirements(self.input)
        case = self.plan()["cases"][0]
        case.update(source="requirements.yaml#/scenarios/0", steps=[
            {"op": "goto", "url": "/account"},
            {"op": "expect", "check": "visible", "target": {"text": "The account form"}},
        ])
        with self.assertRaisesRegex(ValueError, "must click.*Open account"):
            validate_plan(raw, contracts, {"cases": [case]})
        case["steps"][0]["url"] = "/"
        case["steps"].insert(1, {"op": "click", "target": {"role": "link", "name": "Open account"}})
        [case] = validate_plan(raw, contracts, {"cases": [case]})
        self.assertEqual(case["steps"][1]["target"]["within"], {"role": "navigation"})

    def scoped_plan(self, text, steps):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": text}), encoding="utf8")
        raw, contracts = compile_requirements(self.input)
        case = {**self.plan()["cases"][0], "steps": [{"op": "goto", "url": "/"}, *steps]}
        return raw, contracts, {"cases": [case]}

    def grid_edit_plan(self):
        cell = {"role": "gridcell", "name": "A1", "within": {"role": "grid", "name": "Sheet"}}
        return self.scoped_plan("Double-click A1 to edit its formula. Display the computed value outside the editor.", [
            {"op": "expect", "check": "value", "target": cell, "value": "Total 2"},
            {"op": "dblclick", "target": cell},
            {"op": "expect", "check": "value", "target": cell, "value": "=1+1"},
            {"op": "fill", "target": {"role": "textbox", "name": "Formula", "within": cell}, "value": "=2+2"},
            {"op": "expect", "check": "value", "target": cell, "value": "=2+2"},
        ])

    def test_grid_plan_accepts_dblclick_and_cell_values(self):
        raw, contracts, plan = self.grid_edit_plan()
        case, = validate_plan(raw, contracts, plan)
        self.assertEqual([step["op"] for step in case["steps"]],
                         ["goto", "expect", "dblclick", "expect", "fill", "expect"])
        self.assertTrue(all(step["target"]["role"] == "gridcell"
                            for step in case["steps"] if step.get("check") == "value"))

        step = plan["cases"][0]["steps"][2]
        step["value"] = "A1"
        with self.assertRaisesRegex(ValueError, "dblclick does not accept value"):
            validate_plan(raw, contracts, plan)

        del step["value"]
        plan["cases"][0]["variables"] = {"coordinate": {"value": "A1", "unique": True}}
        step["target"] = {**step["target"], "name": "${coordinate}"}
        with self.assertRaisesRegex(ValueError, "before supplying it to the page"):
            validate_plan(raw, contracts, plan)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_double_clicks_gridcell_and_reads_display_or_editor_value(self):
        _, _, plan = self.grid_edit_plan()
        directory = self.root / "suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"""
                    <div role="grid" aria-label="Sheet"><div role="row">
                      <div role="gridcell" aria-label="A1" id="cell"> Total     2 </div>
                    </div></div>
                    <script>
                      const cell = document.querySelector("#cell");
                      cell.addEventListener("dblclick", () => {
                        const editor = document.createElement("input");
                        editor.setAttribute("aria-label", "Formula");
                        editor.value = "=1+1";
                        cell.replaceChildren(editor);
                        editor.focus();
                      });
                    </script>
                """)

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out", 60)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ACCEPTANCE_PASSED", result)

    def test_blind_prose_determiners_and_multi_level_navigations_compile_without_false_rejections(self):
        spec = {
            "id": "ROOT",
            "children": [
                {
                    "id": "REQ-REPO",
                    "description": (
                        'Each repository card is a named region. The sidebar panel is a named region. '
                        '"The Archive" is a named region. '
                        '"Repository navigation"(role=navigation) offers All, Issues, and Settings views. '
                        'Within "Repository navigation"(role=navigation), "Issues"(role=link) opens issues. '
                        'Within "Repository navigation"(role=navigation), "Issues"(role=button) may also switch tabs. '
                        '"Pull requests"(role=grid) displays columns "Title" and "Author". '
                        '"Cancel review"(role=dialog) with "Confirm"(role=button). '
                        'Comment thread is a named region.'
                    ),
                    "scenarios": [{"id": "S1", "steps": [{"When": 'Click "Edit" in "Comment thread".'}]}],
                },
                {
                    "id": "REQ-ORG",
                    "description": '"Organization navigation"(role=navigation) offers Members and Settings views.',
                    "scenarios": [{"id": "S2", "steps": [{"Then": "Settings opens."}]}],
                },
            ],
        }
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        labels = {item["label"] for item in contracts["ui_declarations"]}
        self.assertIn("The Archive", labels)
        comment_thread = next(item for item in contracts["ui_declarations"] if item["label"] == "Comment thread")
        self.assertIs(comment_thread["prose_region"], True)
        self.assertNotIn("Each repository card", labels)
        self.assertNotIn("The sidebar panel", labels)
        grid = next(item for item in contracts["ui_declarations"] if item["label"] == "Pull requests")
        self.assertEqual(grid["columns"], ["Title", "Author"])

        plan = {"cases": [
            {
                "requirement_id": "REQ-REPO",
                "title": "Repo actions and cross-batch My account link",
                "source": "requirements.yaml#/children/0/scenarios/0",
                "steps": [
                    {"op": "goto", "url": "/"},
                    {"op": "click", "target": {"role": "link", "name": "My account"}},
                    {"op": "click", "target": {"role": "link", "name": "Profile",
                                               "within": {"role": "toolbar", "name": "Account actions"}}},
                    {"op": "click", "target": {"role": "link", "name": "Settings"}},
                    {"op": "click", "target": {"role": "link", "name": "Issues",
                                               "within": {"role": "navigation", "name": "Repository navigation"}}},
                    {"op": "click", "target": {"role": "button", "name": "Edit",
                                               "within": {"role": "article", "record": {"text": "First comment"}}}},
                    {"op": "click", "target": {"role": "button", "name": "Approve",
                                               "within": {"within": {"declaration": grid["id"]},
                                                          "record": {"column": "Title", "value": "Fix parser"}}}},
                    {"op": "click", "target": {"role": "button", "name": "Confirm",
                                               "within": {"role": "dialog", "name": "Cancel review"}}},
                    {"op": "press", "value": "Escape"},
                    {"op": "expect", "check": "url", "value": "/repos/demo"},
                ],
            },
            {
                "requirement_id": "REQ-ORG",
                "title": "Org settings and cross-batch My account button",
                "source": "requirements.yaml#/children/1/scenarios/0",
                "steps": [
                    {"op": "goto", "url": "/org"},
                    {"op": "expect", "check": "visible", "target": {"role": "button", "name": "My account"}},
                    {"op": "click", "target": {"role": "button", "name": "Profile",
                                               "within": {"role": "toolbar", "name": "Account actions"}}},
                    {"op": "click", "target": {"role": "link", "name": "Settings"}},
                    {"op": "expect", "check": "visible", "target": {"text": "Organization settings"}},
                ],
            },
        ]}
        directory = self.root / "blind-compile-suite"
        compile_plan(self.input, directory, plan)
        compiled_source = (directory / "acceptance.spec.ts").read_text(encoding="utf-8")
        self.assertIn('"navigation_role": "either"', compiled_source)
        cases = validate_plan(raw, contracts, plan, _annotate_scope=True)
        reconcile_undeclared_action_roles(cases, resolve_names(raw, contracts, {}))
        for case, role in zip(cases, ("link", "button")):
            account, profile = case["steps"][1:3]
            self.assertEqual(account["target"]["role"], role)
            self.assertNotIn("navigation_role", account)
            self.assertEqual(profile["navigation_role"], "either")
        self.assertEqual(cases[0]["steps"][4]["navigation_role"], "either")
        self.assertEqual(cases[0]["steps"][5]["target"]["within"]["within"],
                         {"role": "region", "name": "Comment thread"})

        for bad_step in (
            {"op": "press", "value": "   "},
            {"op": "expect", "check": "url", "target": {"role": "heading", "name": "H"}, "value": "/ok"},
            {"op": "expect", "check": "url", "value": "https://evil.example/path"},
        ):
            candidate = deepcopy(plan)
            candidate["cases"][0]["steps"].append(bad_step)
            with self.subTest(bad_step=bad_step), self.assertRaises(ValueError):
                validate_plan(raw, contracts, candidate)

    def test_seeded_login_uses_current_actor_only_for_profile_action(self):
        from infrastructure.react_agent.test_plan import bind_seeded_profile
        accounts = {"a": {"email": "a@test.org", "password": "pw", "display_name": "Avery"},
                    "b": {"email": "b@test.org", "password": "pw", "display_name": "Bea"}}
        given = {"steps": [{"Given": "Seed prerequisites:\n- users: " + json.dumps(accounts)}]}
        steps = [{"op": "fill", "value": "b@test.org", "target": {"role": "textbox", "name": "Email"}},
                 {"op": "fill", "value": "pw", "target": {"role": "textbox", "name": "Password"}},
                 {"op": "click", "target": {"role": "button", "name": "Log in"}},
                 {"op": "expect", "check": "visible", "target": {"declaration": "D"}}]
        decl = {"D": {"label": "Avery", "role": "button", "requirement_id": "auth"}}
        contracts = {"auth": 'After login "Avery"(role=button) is the profile action.'}
        for change in ({"actor": "another"}, {"check": "hidden"}, {"target": {"role": "button", "name": "Delete"}}):
            sample = deepcopy(steps)
            sample[-1].update(change)
            original = deepcopy(sample)
            self.assertEqual(bind_seeded_profile(sample, given, decl, contracts), [])
            self.assertEqual(sample, original)
        for change in ({"value": "wrong"}, {"value": "b@test.org"}):
            sample = deepcopy(steps)
            sample[1].update(change)
            self.assertEqual(bind_seeded_profile(sample, given, decl, contracts), [])
            self.assertEqual(sample[-1], steps[-1])
        scoped = deepcopy(steps)
        matched = bind_seeded_profile(scoped, given, decl, {"auth": '"Avery"(role=button) header profile action'})
        self.assertEqual(matched, [scoped[-1]])
        self.assertEqual(scoped[-1]["target"]["within"], {"role": "banner"})
        composite = deepcopy(steps)
        composite[-1]["target"] = {"role": "button", "name": "Bea b@test.org"}
        bind_seeded_profile(composite, given, decl, {"auth": '"Bea b@test.org" is the profile action.'})
        self.assertEqual(composite[-1]["target"]["name"], "Bea b@test.org")
        bind_seeded_profile(steps, given, decl, contracts)
        self.assertEqual(steps[-1]["target"], {"role": "button", "name": "Bea"})

    def test_role_guess_yields_to_single_declared_action_in_same_named_scope(self):
        declarations = {"submit": {"role": "button", "label": "Continue"},
                        "dialog": {"role": "dialog", "label": "Registration"}}
        action = {"op": "click", "target": {"declaration": "submit", "within": {"declaration": "dialog"}}}
        guess = {"op": "expect", "check": "visible", "target": {"role": "link", "name": "Continue",
                 "within": {"role": "dialog", "name": "Registration"}}}
        other = deepcopy(guess)
        other["target"]["within"]["name"] = "Review"
        reconcile_undeclared_action_roles([{"steps": [action]}, {"steps": [guess, other]}], declarations)
        self.assertEqual(guess.get("navigation_role"), "button")
        self.assertEqual(action.get("navigation_role"), "button")
        self.assertNotIn("navigation_role", other)

    def test_relative_order_and_click_share_the_same_named_action(self):
        scope = {"role": "region", "name": "Library"}
        order = {"op": "expect", "check": "relative_order", "target": scope,
                 "items": [{"role": "link", "name": "Alpha"}, {"role": "link", "name": "Beta"}]}
        click = {"op": "click", "target": {"role": "button", "name": "Alpha", "within": scope}}
        reconcile_undeclared_action_roles([{"steps": [order]}, {"steps": [click]}], {})
        self.assertEqual(click.get("navigation_role"), "either")
        self.assertTrue(order["items"][0]["either_action"])
        self.assertTrue(order["items"][1]["either_action"])

        explicit = {"role": "button", "label": "Alpha", "requirement_id": "B"}
        click.pop("navigation_role")
        for item in order["items"]:
            item.pop("either_action")
        reconcile_undeclared_action_roles([{"requirement_id": "A", "steps": [order]},
                                           {"requirement_id": "B", "steps": [click]}], {"d": explicit})
        self.assertEqual(click["navigation_role"], "button")
        self.assertEqual(order["items"][0], {"role": "button", "name": "Alpha"})
        self.assertTrue(order["items"][1]["either_action"])

    def test_role_conflicts_after_shared_opener(self):
        def path(login, role, url="/", actor=None):
            return {"steps": [{"op": "goto", "url": url, "actor": actor},
                              {"op": "click", "target": {"role": "link", "name": login}},
                              {"op": "click", "target": {"declaration": "open"}},
                              {"op": "expect", "check": "visible", "target": {"text": "Welcome"}},
                              {"op": "click", "target": {"role": role, "name": "Library"}},
                              {"op": "click", "target": {"role": "link", "name": "Saved"}}]}

        declarations = {"open": {"role": "button", "label": "Profile"}}
        a, b, c = [path(name, role) for name, role in
                   [("Join", "link"), ("Return", "button"), ("Resume", "menuitem")]]
        b["steps"][2]["target"] = {"role": "button", "name": "Profile"}
        b["steps"][-1]["target"] = {"text": "Saved"}
        unrelated = [path("More", "link", "/staff"), path("Other", "link", actor="guest"),
                     path("Admin", "button"), path("Owner", "button"), path("View", "button")]
        unrelated[2]["steps"][4]["target"]["within"] = {"role": "region", "name": "Admin"}
        unrelated[3]["steps"][4]["actor"] = "other"
        unrelated[4]["steps"].insert(4, {"op": "fill", "target": {"role": "textbox"}, "value": "X"})
        reconcile_undeclared_action_roles([a, b, c, *unrelated], declarations)
        for case in [a, b, c]:
            self.assertEqual(case["steps"][4]["navigation_role"], "menu_action")
        self.assertEqual(a["steps"][-1]["navigation_role"], "either")
        self.assertNotIn("navigation_role", b["steps"][-1])
        for case in unrelated:
            self.assertFalse(any("navigation_role" in step for step in case["steps"]))

        for role in ("menuitem", "link", "button"):
            fixed = [path("Join", "link"), path("Return", "button")]
            reconcile_undeclared_action_roles(fixed, {**declarations, "x": {"role": role, "label": "Library"}})
            self.assertFalse(any("navigation_role" in step for case in fixed for step in case["steps"]))

    def test_unscoped_conflict_needs_the_same_route_and_click_path(self):
        def path(role, url="/", origin="Library"):
            return {"steps": [{"op": "goto", "url": url},
                              {"op": "click", "target": {"role": "button", "name": origin}},
                              {"op": "click", "target": {"role": role, "name": "Catalog"}},
                              {"op": "click", "target": {"role": role, "name": "Details"}}]}

        cases = [path("link"), path("button"), path("link", url="/other"), path("button", origin="Admin")]
        reconcile_undeclared_action_roles(cases, {})
        for case in cases[:2]:
            self.assertEqual([s.get("navigation_role") for s in case["steps"]], [None, None, "either", "either"])
        for case in cases[2:]:
            self.assertFalse(any("navigation_role" in s for s in case["steps"]))
        fixed = [path("link"), path("button")]
        reconcile_undeclared_action_roles(fixed, {"id": {"role": "link", "label": "Details"}})
        self.assertNotIn("navigation_role", fixed[0]["steps"][-1])

    def test_reconcile_action_roles_uses_all_scope_ancestors(self):
        def action(role, ancestor):
            return {"op": "click", "target": {
                "role": role, "name": "Reports",
                "within": {"role": "navigation", "name": "Menu",
                           "within": {"role": "region", "name": ancestor}},
            }}

        workspace_link = action("link", "Workspace")
        account_button = action("button", "Account")
        account_link = action("link", "Account")
        cases = [{"steps": [step]} for step in (workspace_link, account_button, account_link)]
        reconcile_undeclared_action_roles(cases, {})

        self.assertNotIn("navigation_role", workspace_link)
        self.assertEqual(account_button["navigation_role"], "either")
        self.assertEqual(account_link["navigation_role"], "either")

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_gridcell_fill_press_url_and_prose_region(self):
        spec = {
            "id": "ROOT",
            "children": [
                {"id": "R1", "description": "Spreadsheet and account entry."},
                {"id": "R2", "description": "Account check from a second batch. Comment thread is a named region."},
            ],
        }
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        cell = {"role": "gridcell", "name": "B2", "within": {"role": "grid", "name": "Sheet"}}
        plan = {"cases": [
            {
                "requirement_id": "R1",
                "title": "direct-cell-fill-and-url",
                "source": "requirements.yaml#/children/0/description",
                "steps": [
                    {"op": "goto", "url": "/good"},
                    {"op": "click", "target": {"role": "link", "name": "My account"}},
                    {"op": "expect", "check": "url", "value": "/sheet?tab=main"},
                    {"op": "click", "target": {"role": "searchbox", "name": "Search"}},
                    {"op": "fill", "target": cell, "value": "=10+20"},
                    {"op": "press", "value": "Enter"},
                    {"op": "expect", "check": "value", "target": cell, "value": "30"},
                    {"op": "expect", "check": "value", "target": {"role": "searchbox", "name": "Search"},
                     "value": "Original query"},
                ],
            },
            {
                "requirement_id": "R2",
                "title": "cross-batch-button-role",
                "source": "requirements.yaml#/children/1/description",
                "steps": [
                    {"op": "goto", "url": "/account-button"},
                    {"op": "expect", "check": "visible", "target": {"role": "button", "name": "My account"}},
                ],
            },
            {
                "requirement_id": "R2",
                "title": "reuse-focused-floating-editor",
                "source": "requirements.yaml#/children/1/description",
                "steps": [
                    {"op": "goto", "url": "/floating-editor"},
                    {"op": "dblclick", "target": cell},
                    {"op": "fill", "target": cell, "value": "=10+20"},
                    {"op": "press", "value": "Enter"},
                    {"op": "expect", "check": "value", "target": cell, "value": "30"},
                ],
            },
            {
                "requirement_id": "R2",
                "title": "prose-only-comment-thread",
                "source": "requirements.yaml#/children/1/description",
                "steps": [
                    {"op": "goto", "url": "/comment-thread"},
                    {"op": "expect", "check": "visible", "target": {"text": "First comment"}},
                ],
            },
        ]}
        directory = self.root / "grid-hygiene-suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                if self.path == "/floating-editor":
                    body = """
                        <div role="grid" aria-label="Sheet"><div role="row">
                          <div role="gridcell" aria-label="B2" id="b2" aria-selected="true">0</div>
                        </div></div>
                        <script>
                          const cell = document.getElementById("b2");
                          let editor;
                          cell.addEventListener("dblclick", () => {
                            if (editor) {
                              editor.remove();
                              cell.textContent = "Editor closed unexpectedly";
                              return;
                            }
                            editor = document.createElement("input");
                            const rect = cell.getBoundingClientRect();
                            editor.style.position = "absolute";
                            editor.style.top = (rect.top + window.scrollY) + "px";
                            editor.style.left = (rect.left + window.scrollX) + "px";
                            editor.value = cell.textContent;
                            document.body.append(editor);
                            editor.focus();
                            editor.addEventListener("keydown", (event) => {
                              if (event.key === "Enter") {
                                cell.textContent = editor.value === "=10+20" ? "30" : editor.value;
                                editor.remove();
                              }
                            });
                          });
                        </script>
                    """
                elif self.path == "/comment-thread":
                    body = '<div aria-label="Comment thread">First comment</div>'
                elif self.path == "/account-button":
                    body = "<button>My account</button>"
                else:
                    body = """
                        <header>
                          <a href="/sheet?tab=main">My account</a>
                          <a href="#" aria-hidden="true" aria-label="My account">Decorative shortcut</a>
                          <input type="search" aria-label="Search" value="Original query">
                        </header>
                        <table role="grid" aria-label="Sheet"><tbody><tr>
                          <td role="gridcell" aria-label="B2" id="b2" aria-selected="true">0</td>
                        </tr></tbody></table>
                        <script>
                          const cell = document.getElementById("b2");
                          cell.addEventListener("dblclick", () => {
                            const input = document.createElement("input");
                            input.value = cell.textContent;
                            cell.replaceChildren(input);
                            input.focus();
                            input.addEventListener("keydown", (e) => {
                              if (e.key === "Enter") {
                                cell.textContent = input.value === "=10+20" ? "30" : input.value;
                              }
                            });
                          });
                        </script>
                    """
                self.wfile.write(body.encode("utf-8"))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "grid-hygiene-out", 300)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ACCEPTANCE_PASSED", result)
        self.assertEqual(len(result["cases"]), 4)

    def test_named_regions_and_amount_roles_require_source_evidence(self):
        text = ('Results panel is a named region. "Invoice details"(role=region) exposes named Unit fee '
                'and Discount amounts. Use one numeric amount per amount region. The estimated tax is printed.')
        step = {"op":"expect", "check":"visible", "target":{
            "role":"generic", "name":"Unit fee", "within":{"role":"region","name":"Invoice details"}}}
        raw, contracts, plan = self.scoped_plan(text, [step])
        by_name = {d["label"]: d for d in contracts["ui_declarations"]}
        self.assertEqual(by_name["Results panel"]["role"], "region")
        self.assertEqual(by_name["Unit fee"]["role"], "region")
        self.assertNotIn("Estimated tax", by_name)
        result, = validate_plan(raw, contracts, plan)
        self.assertEqual(result["steps"][1]["target"]["role"], "region")
        raw, contracts, plan = self.scoped_plan(text.replace("Use one numeric amount per amount region.", ""), [step])
        self.assertNotIn("Unit fee", {d["label"] for d in contracts["ui_declarations"]})
        result, = validate_plan(raw, contracts, plan)
        self.assertEqual(result["steps"][1]["target"]["role"], "generic")

    def test_repeated_navigation_action_requires_scope_and_uses_roles_from_that_scope(self):
        source = ('"Workspace navigation"(role=navigation) offers Reports and Tasks views. '
                  '"Account navigation"(role=navigation) offers Reports and Billing views. '
                  'Within "Account navigation"(role=navigation), "Reports"(role=button) opens reports.')
        def expect(target):
            return {"op":"expect", "check":"visible", "target":target}
        target = {"role":"link", "name":"Reports"}
        raw, contracts, plan = self.scoped_plan(source, [expect(target)])
        with self.assertRaisesRegex(ValueError, "within.*Account navigation.*Workspace navigation"):
            validate_plan(raw, contracts, plan)
        plan["cases"][0]["steps"][1]["target"]["within"] = {"role":"navigation", "name":"Workspace navigation"}
        case, = validate_plan(raw, contracts, plan, _annotate_scope=True)
        self.assertEqual(case["steps"][1]["navigation_role"], "either")
        plan["cases"][0]["steps"][1]["target"]["within"]["name"] = "Account navigation"
        case, = validate_plan(raw, contracts, plan, _annotate_scope=True)
        self.assertEqual(case["steps"][1]["navigation_role"], "button")

    def test_named_navigation_actions_are_annotated_without_an_action_list(self):
        source = ('"Main navigation"(role=navigation). '
                  'Within "Main navigation"(role=navigation), "Sign out"(role=button) ends the session. '
                  'The "Help"(role=button) parent action, for which an equivalent link is also permitted.')
        navigation = {"role": "navigation", "name": "Main navigation"}
        steps = [
            {"op": "click", "target": {"role": "link", "name": "Profile", "within": navigation}},
            {"op": "click", "target": {"role": "button", "name": "Sign out"}},
            {"op": "expect", "check": "visible",
             "target": {"role": "button", "name": "Help", "within": navigation}},
            {"op": "expect", "check": "hidden",
             "target": {"role": "link", "name": "Profile", "within": navigation}},
        ]
        raw, contracts, plan = self.scoped_plan(source, steps)
        case, = validate_plan(raw, contracts, plan, _annotate_scope=True)
        self.assertIn("declaration", case["steps"][2]["target"])
        self.assertEqual([step.get("navigation_role") for step in case["steps"][1:]],
                         ["link", "button", "either", None])

    def test_website_defaults_and_prompt_explicitly_require_named_region_semantics(self):
        defaults = self.contracts["website_defaults"]["landmark_names"]
        self.assertIn("with aria-label do not expose the region role", defaults)
        self.assertIn('role="region" or a section with aria-label', defaults)
        for rule in ('role="region" or a section with aria-label', "owning named navigation, region, step or dialog",
                     "at most one interactive control", "<button> or <a>", "native <select>", "max-height: 90vh"):
            self.assertIn(rule, INSTRUCTIONS)

    def test_website_defaults_and_prompt_require_distinct_container_and_field_labels(self):
        rule = ("Give a container (section, div, form, or region) a different aria-label from any "
                "inner field (input, textarea, or select) unless the requirement explicitly "
                "declares both with the same name.")
        self.assertIn(rule, self.contracts["website_defaults"]["landmark_names"])
        self.assertIn(rule, INSTRUCTIONS)

    def test_source_action_preserves_explicit_scope(self):
        desc = '"Global navigation"(role=navigation). Account overview is a named region.'
        for when, area in (
            ("Open Catalog then New arrivals through Global navigation.", {"role":"navigation","name":"Global navigation"}),
            ("Open New arrivals from Account overview.", {"role":"region","name":"Account overview"}),
        ):
            with self.subTest(when=when):
                requirement = {"id":"R", "description":desc, "scenarios":[{"steps":[{"When":when}]}]}
                (self.input / "requirements.yaml").write_text(yaml.safe_dump(requirement), encoding="utf8")
                raw, contracts = compile_requirements(self.input)
                step = {"op":"click","target":{"role":"link","name":"New arrivals"}}
                plan = {"cases":[{"requirement_id":"R","source":"requirements.yaml#/scenarios/0","title":"Visit",
                                 "steps":[{"op":"goto","url":"/"},step,
                                          {"op":"expect","check":"visible","target":{"role":"heading","name":"New arrivals"}}]}]}
                case, = validate_plan(raw, contracts, plan, _annotate_scope=True)
                self.assertEqual(case["steps"][1]["target"]["within"], area)
                self.assertEqual(case["steps"][1]["scope_source"], "requirements.yaml#/scenarios/0/steps/0/When")
                step["target"]["within"] = {"role":"navigation","name":"Other navigation"}
                with self.assertRaisesRegex(ValueError, area["name"]):
                    validate_plan(raw, contracts, plan)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_distinguishes_duplicate_actions_and_real_amount_regions(self):
        source = ('"Account navigation"(role=navigation) offers Reports and Billing views. '
                  '"Workspace navigation"(role=navigation) offers Reports and Tasks views. '
                  'Within "Account navigation"(role=navigation), "Reports"(role=button) opens reports. '
                  '"Invoice details"(role=region) exposes named Unit fee and Discount amounts. '
                  'Use one numeric amount per amount region.')
        steps = [
            {"op":"expect","check":"visible","target":{"role":"link","name":"Reports",
                 "within":{"role":"navigation","name":"Account navigation"}}},
            {"op":"expect","check":"visible","target":{"role":"generic","name":"Unit fee",
                 "within":{"role":"region","name":"Invoice details"}}},
        ]
        _, _, plan = self.scoped_plan(source, steps)
        cases = []
        for name in ("good", "duplicate", "wrong-role", "plain-amount"):
            cases.append({**plan["cases"][0], "title":name, "steps":[{"op":"goto","url":"/"+name}, *deepcopy(steps)]})
        directory = self.root / "suite"
        compile_plan(self.input, directory, {"cases":cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                button = "" if self.path == "/wrong-role" else "<button>Reports</button>"
                link = '<a href="/">Reports</a>' if self.path in {"/wrong-role", "/duplicate"} else ""
                amount_role = '' if self.path == "/plain-amount" else ' role="region"'
                self.wfile.write((f'<nav aria-label="Account navigation">{button}{link}</nav>'
                    '<nav aria-label="Workspace navigation"><a href="/">Reports</a></nav>'
                    f'<section aria-label="Invoice details"><span{amount_role} aria-label="Unit fee">25</span>'
                    '</section>').encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out", 160)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE", result)
        results = {case["title"]:case for case in result["cases"]}
        self.assertEqual(results["R / good"]["status"], "PASSED")
        for name, step in (("duplicate",2), ("wrong-role",2), ("plain-amount",3)):
            row = results["R / " + name]
            self.assertEqual(row["status"], "FAILED")
            self.assertEqual(row["plan_failure"]["step"]["number"], step)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_checks_elements_with_region_only_labels(self):
        source = ('The "Subtotal"(role=region) displays the amount. '
                  'The "Balance"(role=region) displays the balance. "Balance"(role=status) reports updates.')
        markup = {
            "bare": '<span aria-label="Subtotal">25</span>',
            "section": '<section aria-label="Subtotal">25</section>',
            "explicit": '<span role="region" aria-label="Subtotal">25</span>',
            "shared": '<span aria-label="Balance">25</span>',
        }
        ready = {"op": "expect", "check": "visible", "target": {"role": "heading", "name": "Summary"}}
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({
            "id": "ROOT", "children": [
                {"id": "R", "description": source},
                {"id": "OTHER", "description": 'Show "Summary"(role=heading).'},
            ],
        }), encoding="utf8")
        cases = [{"requirement_id": "R", "source": "requirements.yaml#/children/0/description", "title": name,
                  "steps": [{"op": "goto", "url": "/" + name}, ready]} for name in markup]
        cases.append({
            "requirement_id": "OTHER", "source": "requirements.yaml#/children/1/description", "title": "unrelated",
            "steps": [{"op": "goto", "url": "/bare"}, ready],
        })
        directory = self.root / "suite"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(("<h1>Summary</h1>" + markup.get(self.path.lstrip("/"), "")).encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out", 160)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE", result)
        results = {case["title"]: case for case in result["cases"]}
        bare = results["R / bare"]
        self.assertEqual(bare["status"], "FAILED")
        self.assertEqual(bare["plan_failure"]["step"]["number"], 2)
        self.assertRegex(bare["errors"][0]["message"], r'Subtotal.*<span>.*role="region".*section')
        for name in ("section", "explicit", "shared"):
            self.assertEqual(results["R / " + name]["status"], "PASSED")
        unrelated = results["OTHER / unrelated"]
        self.assertEqual(unrelated["status"], "PASSED", unrelated)
        self.assertEqual(len(unrelated["dom_warnings"]), 1)
        self.assertIn('Declared region "Subtotal"', unrelated["dom_warnings"][0])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_checks_container_and_field_label_collisions(self):
        labels = {"duplicate": "Your Answer", "distinct": "Answer form"}
        ready = {"op": "expect", "check": "visible", "target": {"role": "textbox", "name": "Your Answer"}}
        _, _, plan = self.scoped_plan('Show "Your Answer"(role=textbox).', [ready])
        cases = [{**plan["cases"][0], "title": name,
                  "steps": [{"op": "goto", "url": "/" + name}, ready]} for name in labels]
        directory = self.root / "suite"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                label = labels.get(self.path.lstrip("/"), "")
                markup = (f'<section role="region" aria-label="{label}">'
                          '<label for="a">Your Answer</label><textarea id="a"></textarea></section>')
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(markup.encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out", 160)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE", result)
        results = {case["title"]: case for case in result["cases"]}
        duplicate = results["R / duplicate"]
        self.assertEqual(duplicate["status"], "FAILED")
        self.assertEqual(duplicate["plan_failure"]["step"]["number"], 2)
        self.assertIn('<section> and form control <textarea> share the label "Your Answer"',
                      duplicate["errors"][0]["message"])
        self.assertEqual(results["R / distinct"]["status"], "PASSED")

    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.input = self.root / "input"
        self.input.mkdir()
        (self.input / "requirements.yaml").write_text('''id: R
description: 'Click Save to show "Saved"(role=status) with "Undo"(role=button). Undo shows Undone.'
''', encoding="utf-8")
        self.raw, self.contracts = compile_requirements(self.input)

    def plan(self):
        return {"cases": [{"requirement_id": "R", "title": "Save and undo", "source": "requirements.yaml#/description",
            "steps": [
                {"op": "goto", "url": "/"},
                {"op": "click", "target": {"role": "button", "name": "Save"}},
                {"op": "expect", "target": {"declaration": "UI-1"}, "check": "visible"},
                {"op": "expect", "target": {"declaration": "UI-2"}, "check": "visible"},
                {"op": "expect", "target": {"declaration": "UI-1"}, "check": "contains_text", "value": "Saved"},
                {"op": "click", "target": {"declaration": "UI-2"}},
                {"op": "expect", "target": {"text": "Undone"}, "check": "visible"},
            ]}]}

    def test_image_alias_uses_the_pinned_playwright_role_in_targets_and_declarations(self):
        (self.input / "requirements.yaml").write_text(
            'id: R\ndescription: The "Company logo"(role=image) is visible.\n', encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = {"cases": [{"requirement_id": "R", "title": "Logo",
            "source": "requirements.yaml#/description", "steps": [
                {"op": "goto", "url": "/"},
                {"op": "expect", "check": "visible", "target": {"role": "image", "name": "Company logo"}},
                {"op": "expect", "check": "visible", "target": {"declaration": "UI-1"}},
            ]}]}
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual(case["steps"][1]["target"], {"role": "img", "name": "Company logo"})
        self.assertEqual(resolve_names(raw, contracts, {})["UI-1"]["role"], "img")
        self.assertEqual(contracts["ui_declarations"][0]["role"], "image")
        self.assertEqual(plan["cases"][0]["steps"][1]["target"]["role"], "image")

    def test_destination_clicks_in_source_declared_link_collections_keep_one_role(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": (
            'Open "Report results"(role=region) with relevant report links ranked by date. '
            'Within "Report results"(role=region), "Clear"(role=button) resets the query. '
            'Use "Pinned reports"(role=region) to manage a pin with the same report name.'
        )}), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = {"cases": [{"requirement_id": "R", "title": "Open report", "source": "requirements.yaml#/description",
            "steps": [{"op": "goto", "url": "/"},
                      {"op": "click", "target": {"role": "button", "name": "Weekly report", "within": scope}},
                      {"op": "expect", "check": "visible", "target": {"text": "Weekly report"}}]}
            for scope in ({"role": "region", "name": "Report results"}, {"declaration": "UI-1"},
                          {"role": "region", "name": "Pinned reports"})]}
        for index, case in enumerate(plan["cases"]):
            case["title"] += f" {index}"
        plan["cases"][0]["steps"].insert(2, {"op": "click", "target": {
            "role": "button", "name": "Clear", "within": {"role": "region", "name": "Report results"}}})
        cases = validate_plan(raw, contracts, plan)
        self.assertEqual([case["steps"][1]["target"]["role"] for case in cases], ["link", "link", "button"])
        self.assertEqual(cases[0]["steps"][2]["target"]["role"], "button")

    def test_record_action_requires_a_source_declared_table_and_column(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": (
            'Show "Shipments"(role=table). The "Shipments" table with columns "Tracking ID" and "Action" '
            'allows editing a shipment. Show "Archive"(role=table).'
        )}), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        scope = {"within": {"declaration": "UI-1"}, "record": {"column": "Tracking ID", "value": "S-01"}}
        control = {"role": "button", "name": "Edit", "within": scope}
        plan = {"cases": [{"requirement_id": "R", "title": "Edit shipment", "source": "requirements.yaml#/description",
            "steps": [{"op": "goto", "url": "/"}, {"op": "click", "target": control},
                      {"op": "expect", "check": "visible", "target": {"text": "Editing S-01"}}]}]}
        self.assertEqual(validate_plan(raw, contracts, plan)[0]["steps"][1]["target"], control)
        for invalid in ({"within": {"declaration": "UI-2"}}, {"record": {"column": "Made up", "value": "S-01"}}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "declared table and column"):
                candidate = deepcopy(plan)
                candidate["cases"][0]["steps"][1]["target"]["within"].update(invalid)
                validate_plan(raw, contracts, candidate)

    def named_record_plan(self):
        description = (
            'Within "Saved shipments"(role=region), "Delete"(role=button) removes the chosen shipment. '
            'Saved shipments records may be rows, listitems, or groups named "Record <tracking ID>". '
            'Each "Dispatch A"(role=listitem) has its own "Remove"(role=button). '
            'Show "Archive"(role=region).'
        )
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        ui = {item["label"]: item for item in contracts["ui_declarations"]}
        plan = self.plan()
        case = plan["cases"][0]
        case["variables"] = {"shipment": {"value": "S-01"}}
        case["steps"] = [
            {"op": "goto", "url": "/row"},
            {"op": "click", "target": {"declaration": ui["Delete"]["id"], "within": {
                "declaration": ui["Record {tracking ID}"]["id"], "bindings": {"tracking ID": "shipment"}, "record": True,
                "within": {"declaration": ui["Saved shipments"]["id"]},
            }}},
            {"op": "expect", "check": "visible", "target": {"text": "Deleted S-01"}},
        ]
        return raw, contracts, plan, ui

    def test_named_record_scope_inherits_only_source_roles_and_collection(self):
        raw, contracts, plan, ui = self.named_record_plan()
        record = ui["Record {tracking ID}"]
        self.assertEqual(record["role"], "row")
        self.assertEqual(record["role_alternatives"], ["listitem", "group"])
        self.assertEqual(record["container"], ui["Saved shipments"]["id"])
        self.assertEqual(validate_plan(raw, contracts, plan)[0]["steps"], plan["cases"][0]["steps"])
        candidate = deepcopy(plan)
        candidate["cases"][0]["steps"][1]["target"]["within"]["within"] = {"declaration": ui["Archive"]["id"]}
        with self.assertRaisesRegex(ValueError, "Saved shipments"):
            validate_plan(raw, contracts, candidate)

    def test_declared_records_compile_as_targets_and_scopes_with_implicit_ownership(self):
        raw, contracts, plan, ui = self.named_record_plan()
        steps = plan["cases"][0]["steps"]
        record = {"declaration": ui["Record {tracking ID}"]["id"],
                  "bindings": {"tracking ID": "shipment"}}
        steps[1] = {"op": "click", "target": {"declaration": ui["Delete"]["id"], "within": dict(record)}}
        steps[2:] = [{"op": "expect", "check": "count", "value": 0, "target": {**record, "record": True}}]
        [compiled] = validate_plan(raw, contracts, plan)
        self.assertTrue(compiled["steps"][1]["target"]["within"]["record"])
        self.assertTrue(compiled["steps"][2]["target"]["record"])
        steps[1]["target"] = {"role": "button", "name": "Delete", "within": dict(record)}
        [compiled] = validate_plan(raw, contracts, plan)
        self.assertTrue(compiled["steps"][1]["target"]["within"]["record"])
        steps[1]["target"]["within"]["selector"] = ".guess"
        with self.assertRaisesRegex(ValueError, r"step 2: target.within: Unknown target options 'selector'"):
            validate_plan(raw, contracts, plan)

    def shared_entry_plan(self):
        self.input.joinpath("requirements.yaml").write_text(
            'id: R\ndescription: Open a shipment from the list and confirm it in the shipment detail. '
            'Inspect the route and history.\n', encoding="utf-8")
        entry = {"source": "requirements.yaml#/description",
                 "click": {"role": "link", "name": "${shipment}"},
                 "arrival": {"role": "heading", "name": "${shipment}",
                             "within": {"role": "region", "name": "Shipment detail"}}}
        cases = []
        for suffix, expected in (("route", "S-01 · North · 08:00"), ("history", "Shipment created")):
            cases.append({"requirement_id": "R", "title": suffix, "source": entry["source"],
                          "variables": {"shipment": {"value": "S-01"}},
                          "steps": [{"op": "goto", "url": "/"}, {"op": "enter", "entry": "openShipment"},
                                    {"op": "expect", "check": "contains_text",
                                     "target": {"role": "region", "name": "Shipment detail"}, "value": expected}]})
        return {"entries": {"openShipment": entry}, "cases": cases}

    def test_shared_entry_expands_to_a_checked_transition_for_each_case(self):
        from infrastructure.react_agent.submission import accept_cases

        proposal = self.shared_entry_plan()
        raw, contracts = compile_requirements(self.input)
        plan = {"cases": [], "name_resolutions": {}}
        self.assertEqual(accept_cases(raw, contracts, proposal, plan), [])
        cases = validate_plan(raw, contracts, plan)
        for case in cases:
            self.assertEqual([step["op"] for step in case["steps"]], ["goto", "expect", "click", "expect", "expect"])
            self.assertEqual(case["steps"][1]["check"], "hidden")
            self.assertEqual(case["steps"][3]["check"], "visible")
            self.assertEqual(case["steps"][3]["target"], proposal["entries"]["openShipment"]["arrival"])
        proposal["cases"][0]["steps"][1]["entry"] = "missing"
        with self.assertRaisesRegex(ValueError, "Unknown shared entry 'missing'"):
            validate_plan(raw, contracts, proposal)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_shared_entry_rejects_a_stale_or_missing_destination(self):
        plan = self.shared_entry_plan()
        for mode in ("inert", "stale"):
            case = deepcopy(plan["cases"][0])
            case["title"] = mode
            case["steps"][0]["url"] = "/" + mode
            plan["cases"].append(case)
        directory = self.root / "entries"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                detail = '<section aria-label="Shipment detail"><h1>S-01</h1><p>S-01 · North · 08:00</p><p>Shipment created</p></section>'
                if self.path == "/detail":
                    content = detail
                else:
                    href = "/inert" if self.path == "/inert" else "/detail"
                    content = f'<h1>S-01</h1><a href="{href}">S-01</a>'
                    if self.path == "/stale":
                        content += detail
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(content.encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "entry-results", 90)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual({case["title"]: case["status"] for case in result["cases"]},
                         {"R / route": "PASSED", "R / history": "PASSED", "R / inert": "FAILED", "R / stale": "FAILED"})
        self.assertEqual({case["title"]: case["plan_failure"]["step"]["number"] for case in result["cases"]
                          if not case["passed"]}, {"R / inert": 4, "R / stale": 2})

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_actions_resolve_one_record_before_looking_for_the_control(self):
        _, _, plan, ui = self.named_record_plan()
        case = plan["cases"][0]
        cases = []
        for layout in ("row", "listitem", "group", "duplicate", "foreign_role", "dispatch", "visible_text"):
            candidate = deepcopy(case)
            candidate["title"] = layout
            candidate["steps"][0]["url"] = "/" + layout
            if layout in {"row", "listitem", "group"}:
                record = candidate["steps"][1]["target"]["within"]
                record.pop("within")
                record.pop("record")
                candidate["steps"].insert(1, {"op": "expect", "check": "visible", "target": dict(record)})
                candidate["steps"].append({"op": "expect", "check": "count", "value": 0,
                                           "target": {**record, "record": True}})
            if layout == "dispatch":
                candidate.pop("variables")
                candidate["steps"][1]["target"] = {"declaration": ui["Remove"]["id"], "within": {
                    "declaration": ui["Dispatch A"]["id"], "record": True,
                }}
                candidate["steps"][2]["target"] = {"text": "Removed Dispatch A"}
                candidate["steps"].append({"op": "expect", "check": "visible",
                                           "target": {"role": "listitem", "name": "Dispatch B"}})
            if layout == "visible_text":
                record = {"role": "row", "record": {"text": "${shipment}"},
                          "within": {"declaration": ui["Saved shipments"]["id"]}}
                candidate["steps"][1]["target"] = {"role": "button", "name": "Delete", "within": record}
                candidate["steps"].append({"op": "expect", "check": "count", "value": 0, "target": record})
            cases.append(candidate)
        plan["cases"] = cases
        directory = self.root / "record-browser"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                layout = self.path.removeprefix("/")
                if layout == "dispatch":
                    self.wfile.write(b'''<ul>
<li aria-label="Dispatch B"><button onclick="this.parentElement.remove()">Remove</button></li>
<li aria-label="Dispatch A"><button onclick="this.parentElement.remove(); document.querySelector('output').textContent='Removed Dispatch A'">Remove</button></li>
</ul><output></output>''')
                    return
                role = {"duplicate": "row", "foreign_role": "list", "visible_text": "row"}.get(layout, layout)
                duplicate = '<div role="group" aria-label="Record S-01">Duplicate shipment</div>' if layout == "duplicate" else ""
                self.wfile.write(f'''<section aria-label="Archive">
<div role="group" aria-label="Record S-01"><button>Delete</button></div></section>
<section aria-label="Saved shipments">
<div role="{role}" aria-label="Record S-02"><span>S-010</span><button>Delete</button></div>
<div role="{role}" aria-label="Record S-01"><span>S-01</span><button onclick="this.parentElement.remove(); document.querySelector('output').textContent='Deleted S-01'">Delete</button></div>
{duplicate}</section><output></output>'''.encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                report = suite(f"http://127.0.0.1:{server.server_port}", self.root / "record-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual({case["title"]: case["status"] for case in report["cases"]}, {
            "R / row": "PASSED", "R / listitem": "PASSED", "R / group": "PASSED", "R / dispatch": "PASSED",
            "R / duplicate": "FAILED", "R / foreign_role": "FAILED", "R / visible_text": "PASSED",
        }, report)
        for case in report["cases"]:
            if not case["passed"]:
                self.assertIn("Expected one record", case["errors"][0]["message"])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_compiled_image_alias_keeps_the_accessible_name_assertion(self):
        directory = self.root / "image-suite"
        plan = {"cases": [{"requirement_id": "R", "title": name, "source": "requirements.yaml#/description",
                          "steps": [{"op": "goto", "url": "/"},
                                    {"op": "expect", "check": "visible",
                                     "target": {"role": "image", "name": name}}]}
                         for name in ("Public logo", "Wrong logo")]}
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b'<img alt="Public logo" width="40" height="20">')

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "image-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual({case["title"]: case["status"] for case in result["cases"]},
                         {"R / Public logo": "PASSED", "R / Wrong logo": "FAILED"})

    def record_step(self):
        return {"op": "expect", "check": "record_keys", "target": {"role": "region", "name": "Results"},
                "key": "Reference", "comparison": "ordered", "value": ["Item A", "Item B"]}

    def test_checked_attribute_is_compiled_as_state_for_checkbox_and_radio(self):
        (self.input / "requirements.yaml").write_text(
            'id: R\ndescription: Show "Round trip"(role=radio) and "Nonstop"(role=checkbox).\n', encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = self.plan()
        steps = plan["cases"][0]["steps"]
        steps[:] = [steps[0], *[
            {"op": "expect", "check": "attribute", "key": "checked", "value": value, "target": target}
            for target, value in (({"declaration": "UI-1"}, "true"),
                                  ({"role": "checkbox", "name": "Nonstop"}, "false"),
                                  ({"role": "button", "name": "Pressed"}, "true"))]]
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual([(s["check"], s["value"], s.get("key")) for s in case["steps"][1:]], [
            ("checked", True, None), ("checked", False, None), ("attribute", "true", "checked"),
        ])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_reads_native_and_aria_selection_state(self):
        def assertion(role, name, expected):
            return {"op": "expect", "check": "attribute", "key": "checked", "value": expected,
                    "target": {"role": role, "name": name}}

        directory = self.root / "checked-browser"
        cases = {
            "Native and ARIA controls": [assertion("radio", "Round trip", "true"),
                                        assertion("checkbox", "Nonstop", "false"),
                                        assertion("checkbox", "Saved filter", "true")],
            "Unchecked control": [assertion("checkbox", "Nonstop", "true")],
        }
        compile_plan(self.input, directory, {"cases": [
            {"requirement_id": "R", "source": "requirements.yaml#/description", "title": title,
             "steps": [{"op": "goto", "url": "/"}, *steps]}
            for title, steps in cases.items()]})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b'<label><input type="radio" checked>Round trip</label>'
                                 b'<label><input type="checkbox">Nonstop</label>'
                                 b'<div role="checkbox" aria-checked="true">Saved filter</div>')

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "checked-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual({case["title"]: case["status"] for case in result["cases"]},
                         {"R / Native and ARIA controls": "PASSED", "R / Unchecked control": "FAILED"})

    def test_relative_order_accepts_a_named_navigation(self):
        plan = self.plan()
        case = plan["cases"][0]
        case["steps"] = [case["steps"][0], {
            "op": "expect", "check": "relative_order", "target": {"role": "navigation", "name": "Navigation"},
            "items": [{"text": "Home"}, {"text": "Account"}],
        }]
        [compiled] = validate_plan(self.raw, self.contracts, plan)
        self.assertEqual(compiled["steps"][-1], case["steps"][-1])

    def test_status_value_assertions_read_rendered_text_without_changing_form_values(self):
        (self.input / "requirements.yaml").write_text(
            'id: R\ndescription: Show "Total"(role=status) and "Amount"(role=textbox).\n', encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = self.plan()
        plan["cases"][0]["steps"] = [{"op": "goto", "url": "/"}] + [
            {"op": "expect", "check": "value", "value": "42", "target": target}
            for target in ({"declaration": "UI-1"}, {"role": "status", "name": "Total"},
                           {"role": "status"}, {"declaration": "UI-2"})]
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual([step["check"] for step in case["steps"][1:]], ["text", "text", "text", "value"])
        self.assertTrue(all(step["check"] == "value" for step in plan["cases"][0]["steps"][1:]))
        self.assertTrue(all(step["value"] == "42" for step in case["steps"][1:]))

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_legacy_value_assertion_accepts_rendered_status_and_rejects_a_wrong_number(self):
        plan = self.plan()
        first = plan["cases"][0]
        first["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "value", "target": {"role": "status", "name": "Total"}, "value": "42"},
            {"op": "expect", "check": "value", "target": {"role": "textbox", "name": "Quantity"}, "value": "3"},
        ]
        for title, url in (("Native output", "/native"), ("Wrong number", "/wrong")):
            variant = deepcopy(first)
            variant["title"] = title
            variant["steps"][0]["url"] = url
            plan["cases"].append(variant)
        directory = self.root / "status-suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                status = ('<output aria-label="Total">42</output>' if self.path == '/native'
                          else '<span role="status" aria-label="Total">41</span>' if self.path == '/wrong'
                          else '<span role="status" aria-label="Total">42</span>')
                self.wfile.write((status + '<input aria-label="Quantity" value="3">').encode("utf-8"))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "status-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual({case["title"]: case["status"] for case in result["cases"]},
                         {"R / Save and undo": "PASSED", "R / Native output": "PASSED", "R / Wrong number": "FAILED"})

    def multiline_plan(self):
        plan = self.plan()
        first = plan["cases"][0]
        body = {"role": "region", "name": "Saved item"}
        first["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "fill", "target": {"role": "textbox", "name": "Content"}, "value": "First line\nSecond line"},
            {"op": "click", "target": {"role": "button", "name": "Save"}},
            {"op": "expect", "check": "visible", "target": {"text": "First line", "within": body}},
            {"op": "expect", "check": "visible", "target": {"text": "Second line", "within": body}},
        ]
        return plan

    def test_compiler_checks_submitted_multiline_content_as_one_value(self):
        plan = self.multiline_plan()
        first = plan["cases"][0]
        unrelated = deepcopy(first)
        unrelated["title"] = "Independent labels"
        unrelated["steps"][-1]["target"]["within"] = {"role": "region", "name": "Other item"}
        plan["cases"].append(unrelated)
        directory = self.root / "lines"
        report = compile_plan(self.input, directory, plan)
        self.assertEqual([c["step_count"] for c in report["cases"]], [4, 5])
        spec = (directory / "acceptance.spec.ts").read_text("utf-8")
        cases = spec.split("const cases: CasePlan[] = ", 1)[1].split(";\nconst declarations", 1)[0]
        matches = json.loads(cases)
        self.assertEqual(matches[0]["steps"][-1], {
            "op": "expect", "check": "contains_text",
            "target": {"role": "region", "name": "Saved item"}, "value": "First line\nSecond line",
        })

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_multiline_assertion_checks_visible_order_and_line_breaks(self):
        plan = self.multiline_plan()
        first = plan["cases"][0]
        plan["cases"] = []
        for mode in ("pre-wrap", "br", "flat", "reversed"):
            variant = deepcopy(first)
            variant["title"] = mode
            variant["steps"][0]["url"] = "/" + mode
            plan["cases"].append(variant)
        for mode, check in (("hidden-only", "contains_text"), ("visible-only", "text"),
                            ("hidden-target", "text"), ("blocks", "contains_text")):
            variant = deepcopy(first)
            variant["title"] = mode
            target = {"text": "Saved record"} if mode == "hidden-target" else {"role": "region", "name": "Summary"}
            variant["steps"] = [{"op": "goto", "url": "/" + mode},
                                {"op": "expect", "target": target, "check": check, "value": "Saved record"}]
            plan["cases"].append(variant)
        directory = self.root / "lines-browser"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                mode = self.path.removeprefix("/")
                summaries = {
                    "hidden-only": "Pending<span hidden>Saved record</span>",
                    "visible-only": "Saved record<span hidden>Previous version</span>",
                    "hidden-target": "<span hidden>Saved record</span>",
                    "blocks": "<div>Saved</div><div>record</div>",
                }
                if mode in summaries:
                    self.wfile.write(f'<section aria-label="Summary">{summaries[mode]}</section>'.encode())
                    return
                self.wfile.write(f"""
<textarea aria-label="Content"></textarea><button id="save">Save</button>
<section aria-label="Saved item" hidden><h2>Entry title</h2><div id="body"></div></section>
<script>
document.querySelector('#save').onclick = () => {{
  const body = document.querySelector('#body');
  const value = document.querySelector('textarea').value;
  const lines = value.split('\\n');
  if ({mode!r} === 'br') body.append(lines[0], document.createElement('br'), lines[1]);
  else {{
    body.style.whiteSpace = 'pre-wrap';
    body.textContent = {mode!r} === 'flat' ? lines.join(' ') :
      {mode!r} === 'reversed' ? lines.reverse().join('\\n') : value;
  }}
  body.parentElement.hidden = false;
}};
</script>
""".encode("utf-8"))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "lines-browser-results", 300)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertIn("cases", result)
        self.assertEqual({case["title"]: case["status"] for case in result["cases"]},
                         {"R / pre-wrap": "PASSED", "R / br": "PASSED",
                          "R / flat": "FAILED", "R / reversed": "FAILED",
                          "R / hidden-only": "FAILED", "R / visible-only": "PASSED",
                          "R / hidden-target": "FAILED", "R / blocks": "PASSED"})

    def test_click_rejects_unused_value_that_can_conflict_with_exact_selector(self):
        plan = self.plan()
        step = plan["cases"][0]["steps"][1]
        step["value"] = "An existing seed record"
        with self.assertRaisesRegex(ValueError, "click target"):
            validate_plan(self.raw, self.contracts, plan)
        del step["value"]
        validate_plan(self.raw, self.contracts, plan)

    def test_actions_in_an_explicit_feedback_list_share_scope(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description":
            'Show "Saved"(role=status) with "Undo"(role=button) and "Dismiss"(role=button). '
            'After reload show "Continue"(role=button).'}), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        declarations = {item["label"]: item for item in contracts["ui_declarations"]}
        self.assertEqual(declarations["Dismiss"]["container"], declarations["Saved"]["id"])
        self.assertNotIn("container", declarations["Continue"])
        plan = self.plan()
        steps = plan["cases"][0]["steps"]
        steps[1]["target"] = {"role": "button", "name": "Dismiss"}
        steps[:] = [*steps[:2], {"op": "expect", "check": "hidden", "target": {"declaration": "UI-1"}}]
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual(case["steps"][1]["target"], {"declaration": declarations["Dismiss"]["id"]})
        steps[1]["target"]["within"] = {"role": "region", "name": "Sidebar"}
        with self.assertRaisesRegex(ValueError, "declared container"):
            validate_plan(raw, contracts, plan)

    def test_navigation_lists_keep_both_named_owners_without_leaking_past_the_list(self):
        description = (
            '"Primary navigation"(role=navigation) offers "Overview"(role=link), "History"(role=button). '
            '"Activity navigation"(role=navigation) offers Summary, "History"(role=button), Tags, '
            '"Responses"(role=button), and "Votes"(role=button), marking the selected item. '
            'Elsewhere use "Dismiss"(role=button).'
        )
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        declarations = {item["label"]: item for item in contracts["ui_declarations"]}
        primary = declarations["Primary navigation"]["id"]
        activity = declarations["Activity navigation"]["id"]
        self.assertEqual([owner["container"] for owner in declarations["History"]["container_options"]],
                         [primary, activity])
        self.assertEqual(declarations["Overview"]["container"], primary)
        self.assertEqual(declarations["Responses"]["container"], activity)
        self.assertEqual(declarations["Votes"]["container"], activity)
        self.assertNotIn("container", declarations["Dismiss"])
        plan = self.plan()
        history = {"declaration": declarations["History"]["id"]}
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "visible", "target": history},
        ]
        for scope in (None, {"role": "navigation", "name": "Unrelated navigation"}):
            with self.subTest(scope=scope), self.assertRaisesRegex(ValueError, "Primary navigation.*Activity navigation"):
                if scope is None:
                    history.pop("within", None)
                else:
                    history["within"] = scope
                validate_plan(raw, contracts, plan)
        for owner in (primary, activity):
            with self.subTest(owner=owner):
                history["within"] = {"declaration": owner}
                validate_plan(raw, contracts, plan)
        plan["cases"][0]["steps"][1]["target"] = {"role": "button", "name": "History"}
        with self.assertRaisesRegex(ValueError, "Primary navigation.*Activity navigation"):
            validate_plan(raw, contracts, plan)

    def test_annotated_controls_keep_the_owner_on_either_side_of_the_clause(self):
        description = (
            'Click "Open"(role=button) within "Report card"(role=region). '
            'Show "Report detail"(role=region), with its introduction, numeric "Score"(role=status), '
            'and "Edit"(role=button), "Share"(role=button). "Footer"(role=region) remains visible.'
        )
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        ui = {item["label"]: item for item in contracts["ui_declarations"]}
        self.assertEqual(ui["Open"]["container"], ui["Report card"]["id"])
        for name in ("Score", "Edit", "Share"):
            self.assertEqual(ui[name]["container"], ui["Report detail"]["id"])
        self.assertNotIn("container", ui["Footer"])
        plan = self.plan()
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "click", "target": {"role": "button", "name": "Open"}},
            {"op": "expect", "check": "visible", "target": {"declaration": ui["Edit"]["id"]}},
        ]
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual(case["steps"][1]["target"], {"declaration": ui["Open"]["id"]})
        plan["cases"][0]["steps"][2]["target"]["within"] = {
            "declaration": ui["Report detail"]["id"], "within": {"role": "main"},
        }
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual(case["steps"][2]["target"]["within"], plan["cases"][0]["steps"][2]["target"]["within"])

    def test_a_reused_action_can_target_the_referencing_cases_own_record(self):
        requirements = {"id": "ROOT", "children": [
            {"id": "R", "description": 'Click "Open"(role=button) within "First record"(role=region).'},
            {"id": "S", "description": 'Open "Second record"(role=region) with its own Open button.'},
        ]}
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(requirements), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = self.plan()
        case = plan["cases"][0]
        target = {"declaration": "UI-1", "within": {"declaration": "UI-3"}}
        case["steps"] = [{"op": "goto", "url": "/"}, {"op": "expect", "check": "visible", "target": target}]
        case.update(requirement_id="S", source="requirements.yaml#/children/1")
        [compiled] = validate_plan(raw, contracts, plan, require_coverage=False)
        self.assertEqual(compiled["steps"][1]["target"], target)
        case.update(requirement_id="R", source="requirements.yaml#/children/0")
        with self.assertRaisesRegex(ValueError, "First record"):
            validate_plan(raw, contracts, plan, require_coverage=False)

    def view_scope_plan(self):
        description = (
            '"Report navigation"(role=navigation) offers "Summary"(role=button), '
            'and "History"(role=button), marking the current item. '
            '"Report content"(role=region) updates to the chosen view. '
            '"Report history"(role=region) shows the prior total. '
            '"Activity navigation"(role=navigation) offers "History"(role=button).'
        )
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        ui = {item["label"]: item["id"] for item in contracts["ui_declarations"]}
        plan = self.plan()
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "click", "target": {"declaration": ui["History"],
                                       "within": {"declaration": ui["Report navigation"]}}},
            {"op": "expect", "check": "contains_text", "target": {"declaration": ui["Report history"]},
             "value": "Prior total"},
        ]
        return plan, ui

    def test_a_named_view_container_is_checked_after_its_own_navigation(self):
        plan, ui = self.view_scope_plan()
        foreign = deepcopy(plan["cases"][0])
        foreign["title"] = "Other navigation"
        foreign["steps"][1]["target"]["within"] = {"declaration": ui["Activity navigation"]}
        plan["cases"].append(foreign)
        output = self.root / "view-suite"
        report = compile_plan(self.input, output, plan)
        self.assertEqual([case["step_count"] for case in report["cases"]], [4, 3])
        spec = (output / "acceptance.spec.ts").read_text("utf-8")
        self.assertIn('"scope_source": "requirements.yaml#/description"', spec)
        self.assertLess(spec.index('"value": "Prior total"'), spec.index('"scope_source"'))

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_preserves_scoped_actions_and_checks_the_view_after_it_loads(self):
        plan, _ = self.view_scope_plan()
        path = self.input / "requirements.yaml"
        raw = yaml.safe_load(path.read_text("utf-8"))
        raw["description"] += ' Click "Open"(role=button) within "Report card"(role=region).'
        path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        cases = [deepcopy(plan["cases"][0]) for _ in range(3)]
        for case, mode in zip(cases, ("stable", "recreated", "missing")):
            case["title"] = mode
            case["steps"][0]["url"] = "/" + mode
            case["steps"].insert(1, {"op": "click", "target": {"role": "button", "name": "Open"}})
        plan["cases"] = cases
        directory = self.root / "view-browser"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                mode = self.path.removeprefix("/")
                self.wfile.write(f"""
<section aria-label="Report card"><button onclick="document.querySelector('nav').hidden = false">Open</button></section>
<section aria-label="Other card"><button>Open</button></section>
<nav aria-label="Report navigation" hidden><button id="history">History</button></nav>
<section aria-label="Report content" id="view">Summary</section>
<script>
document.querySelector('#history').onclick = () => setTimeout(() => {{
  const view = document.querySelector('#view');
  const data = '<section aria-label="Report history">Prior total</section>';
  if ({mode!r} === 'stable') view.innerHTML = data;
  else if ({mode!r} === 'recreated') view.outerHTML = '<section aria-label="Report content">' + data + '</section>';
  else view.outerHTML = data;
}}, 250);
</script>
""".encode("utf-8"))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "view-browser-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        by_title = {case["title"]: case for case in result["cases"]}
        self.assertEqual({name: case["status"] for name, case in by_title.items()},
                         {"R / stable": "PASSED", "R / recreated": "PASSED", "R / missing": "FAILED"})
        failure = by_title["R / missing"]["plan_failure"]["step"]
        self.assertEqual(failure["scope_source"], "requirements.yaml#/description")

    def test_matching_explicit_owner_is_redundant_for_a_declaration(self):
        plan = self.plan()
        target = plan["cases"][0]["steps"][3]["target"]
        for owner in ({"declaration": "UI-1"}, {"role": "status", "name": "Saved"}):
            with self.subTest(owner=owner):
                target["within"] = owner
                [case] = validate_plan(self.raw, self.contracts, plan)
                self.assertEqual(case["steps"][3]["target"], {"declaration": "UI-2"})
                self.assertEqual(target["within"], owner)

    def source_scoped_exclusion(self):
        requirements = {"id": "ROOT",
            "description": '"Primary post"(role=region) and "Reply"(role=region) each have a "Discussion"(role=region).',
            "children": [{"id": "R", "scenarios": [{"id": "S", "steps": [
                {"id": "S1", "Then": "The reply displays the note; Primary post's Discussion does not contain the reply note."}
            ]}]}]}
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(requirements), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        ids = {item["label"]: item["id"] for item in contracts["ui_declarations"]}
        plan = {"cases": [{"requirement_id": "R", "title": "Keep discussions separate",
                          "source": "requirements.yaml#/children/0/scenarios/0", "steps": [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "contains_text", "value": "Reply note",
             "target": {"declaration": ids["Discussion"], "within": {"declaration": ids["Reply"]}}},
            {"op": "expect", "check": "not_contains_text", "value": "Reply note",
             "target": {"declaration": ids["Discussion"]}},
        ]}]}
        return raw, contracts, plan, ids

    def test_exclusion_is_bound_to_the_owner_in_its_source_even_for_a_cross_requirement_declaration(self):
        raw, contracts, plan, ids = self.source_scoped_exclusion()
        [case] = validate_plan(raw, contracts, plan, require_coverage=False)
        self.assertEqual(case["steps"][1]["target"]["within"], {"declaration": ids["Reply"]})
        self.assertEqual(case["steps"][2]["target"]["within"], {"role": "region", "name": "Primary post"})
        [again] = validate_plan(raw, contracts, {"cases": [case]}, require_coverage=False)
        self.assertEqual(again, case)
        target = plan["cases"][0]["steps"][2]["target"]
        self.assertNotIn("within", target)
        target["within"] = {"declaration": ids["Reply"]}
        with self.assertRaisesRegex(ValueError, "Primary post"):
            validate_plan(raw, contracts, plan, require_coverage=False)

        del target["within"]
        duplicate = deepcopy(plan["cases"][0]["steps"][2])
        duplicate["value"] = "Unrelated text"
        plan["cases"][0]["steps"].append(duplicate)
        [ambiguous] = validate_plan(raw, contracts, plan, require_coverage=False)
        self.assertTrue(all("within" not in step["target"] for step in ambiguous["steps"][2:]))

    def test_booking_scope_is_derived_only_when_the_expected_outcome_names_it(self):
        source = "requirements.yaml#/scenarios/0"
        requirements = {
            "id": "R", "description": '"Booking summary"(role=region) and "Services"(role=list) are present.',
            "scenarios": [{"id": "S", "steps": [{"id": "S1", "Then":
                "Within Booking summary, Services must not contain the removed extra."}]}],
        }
        plan = {"cases": [{"requirement_id": "R", "title": "Removed extra", "source": source, "steps": [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "not_contains_text", "value": "Removed extra",
             "target": {"role": "list", "name": "Services"}},
        ]}]}
        for proof in (True, False):
            if not proof:
                requirements["scenarios"][0]["steps"][0]["Then"] = "Services must not contain the removed extra."
            (self.input / "requirements.yaml").write_text(yaml.safe_dump(requirements), encoding="utf-8")
            raw, contracts = compile_requirements(self.input)
            [case] = validate_plan(raw, contracts, plan)
            scope = case["steps"][1]["target"].get("within")
            self.assertEqual(scope, {"role": "region", "name": "Booking summary"} if proof else None)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_scoped_exclusion_rejects_missing_or_mixed_threads_in_the_browser(self):
        _, _, plan, _ = self.source_scoped_exclusion()
        template = plan["cases"].pop()
        for name in ("separate", "missing", "mixed"):
            case = deepcopy(template)
            case["title"] = name
            case["steps"][0]["url"] = "/" + name
            plan["cases"].append(case)
        directory = self.root / "exclusion-suite"
        compile_plan(self.input, directory, plan, require_coverage=False)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                primary = {"/separate": '<section aria-label="Discussion">Public note</section>',
                           "/missing": "", "/mixed": '<section aria-label="Discussion">Reply note</section>'}.get(self.path, "")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write((f'<section aria-label="Primary post">{primary}</section>'
                                  '<section aria-label="Reply"><section aria-label="Discussion">Reply note'
                                  '</section></section>').encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "exclusion-results", 120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        results = {case["title"]: case for case in result["cases"]}
        self.assertEqual({name: item["status"] for name, item in results.items()},
                         {"R / separate": "PASSED", "R / missing": "FAILED", "R / mixed": "FAILED"},
                         results["R / separate"]["errors"])
        self.assertIn("toHaveCount", results["R / missing"]["errors"][0]["message"])
        self.assertEqual(results["R / mixed"]["plan_failure"]["step"]["scope_source"],
                         "requirements.yaml#/children/0/scenarios/0/steps/0/Then")

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_same_name_navigation_buttons_can_coexist_and_open_the_correct_view(self):
        description = ('"Primary navigation"(role=navigation) offers "History"(role=button). '
                       '"Activity navigation"(role=navigation) offers Summary, "History"(role=button).')
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        ids = {item["label"]: item["id"] for item in contracts["ui_declarations"]}
        scopes = {name: {"declaration": ids["History"], "within": {"declaration": ids[name + " navigation"]}}
                  for name in ("Primary", "Activity")}
        plan = self.plan()
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "visible", "target": scopes["Primary"]},
            {"op": "click", "target": scopes["Activity"]},
            {"op": "expect", "check": "visible", "target": {"role": "heading", "name": "Activity history"}},
            {"op": "expect", "check": "visible", "target": scopes["Primary"]},
        ]
        directory = self.root / "navigation-scope"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                view = "Activity history" if self.path == "/activity" else "Primary view"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(('<nav aria-label="Primary navigation"><button onclick="location.href=\'/primary\'">'
                                  'History</button></nav><nav aria-label="Activity navigation">'
                                  '<button onclick="location.href=\'/activity\'">History</button></nav>'
                                  f'<h1>{view}</h1>').encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "navigation-results", 90)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertTrue(result["passed"], result)

    def test_only_explicit_role_alternatives_are_available_to_declaration_targets(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description":
            'Click the "{destination}"(role=button) parent action, for which an equivalent link is also permitted. '
            'The "Cancel"(role=button) exits.'}), encoding="utf-8")
        _, contracts = compile_requirements(self.input)
        declarations = {item["label"]: item for item in contracts["ui_declarations"]}
        self.assertEqual(declarations["{destination}"]["role_alternatives"], ["link"])
        self.assertNotIn("role_alternatives", declarations["Cancel"])

    def test_record_scope_can_refine_a_declared_collection(self):
        description = ('Within "Active records"(role=region), "Remove"(role=button) removes the chosen record. '
                       'Each record is a row named "Record A" or "Record B".')
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}),
                                                     encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        declarations = {item["label"]: item for item in contracts["ui_declarations"]}
        self.assertEqual(declarations["Remove"]["container"], declarations["Active records"]["id"])
        plan = self.plan()
        record = {"role": "row", "name": "Record A",
                  "within": {"role": "region", "name": "Active records"}}
        action = {"role": "button", "name": "Remove", "within": record}
        plan["cases"][0]["steps"] = [{"op": "goto", "url": "/"},
            {"op": "click", "target": action}, {"op": "expect", "check": "hidden", "target": record}]
        [case] = validate_plan(raw, contracts, plan)
        self.assertEqual(case["steps"][1]["target"]["within"], record)
        for container in ({"role": "region", "name": "Archived records"}, None):
            with self.subTest(container=container), self.assertRaisesRegex(ValueError, "declared container"):
                action["within"] = {"role": "row", "name": "Record A"}
                if container:
                    action["within"]["within"] = container
                validate_plan(raw, contracts, plan)

    def test_exact_text_locator_cannot_assert_unrelated_content(self):
        plan = self.plan()
        step = {"op": "expect", "check": "contains_text", "target": {"text": "Book trip"}, "value": "AA17"}
        plan["cases"][0]["steps"].append(step)
        with self.assertRaisesRegex(ValueError, "exact text locator"):
            validate_plan(self.raw, self.contracts, plan)
        step["target"] = {"role": "region", "name": "Booking summary"}
        validate_plan(self.raw, self.contracts, plan)
        step.update(target={"text": "Book trip"}, value="trip")
        validate_plan(self.raw, self.contracts, plan)

    def test_order_check_refuses_an_unreadable_role_before_freezing(self):
        plan = self.plan()
        plan["cases"][0]["steps"].append({"op": "expect", "check": "numeric_order",
            "target": {"role": "region", "name": "Results"}, "items": {"role": "text", "name": "Amount"},
            "comparison": "nondecreasing"})
        with self.assertRaisesRegex(ValueError, "Unsupported Playwright role"):
            validate_plan(self.raw, self.contracts, plan)

    def test_unsupported_role_in_referenced_declaration_cannot_bypass_validation(self):
        self.contracts["ui_declarations"][0]["role"] = "not-a-role"
        with self.assertRaisesRegex(ValueError, "Unsupported Playwright role.*declaration UI-1"):
            validate_plan(self.raw, self.contracts, self.plan())

    def test_order_checks_require_a_scope_and_distinct_record_targets(self):
        plan = self.plan()
        step = {"op": "expect", "check": "relative_order", "target": {"role": "region", "name": "Results"},
                "items": [{"text": "Recent entry"}, {"text": "Highest score entry"}]}
        plan["cases"][0]["steps"].append(step)
        validate_plan(self.raw, self.contracts, plan)
        step["items"][1] = step["items"][0]
        with self.assertRaisesRegex(ValueError, "distinct"):
            validate_plan(self.raw, self.contracts, plan)
        step.update(check="numeric_order", items={"role": "region", "name": "Current price"},
                    comparison="nondecreasing")
        validate_plan(self.raw, self.contracts, plan)
        step["comparison"] = "ascending-ish"
        with self.assertRaisesRegex(ValueError, "nondecreasing"):
            validate_plan(self.raw, self.contracts, plan)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_scoped_order_and_role_alternatives_in_the_browser(self):
        description = ('Show "Saved"(role=status) with "Undo"(role=button) and "Dismiss"(role=button). '
                       'Click "{destination}"(role=button) for which an equivalent link is also permitted.')
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({"id": "R", "description": description}), encoding="utf-8")
        scope = {"role": "region", "name": "Results"}
        order = {"op": "expect", "check": "relative_order", "target": scope,
                 "items": [{"text": "Short answer"}, {"text": "Detailed answer"}]}
        amounts = {"op": "expect", "check": "numeric_order", "target": scope,
                   "items": {"role": "region", "name": "Current price"}, "comparison": "nondecreasing"}
        link = {"op": "expect", "check": "count", "value": 1, "target": {"declaration": "UI-4", "within": scope}}
        dismiss = {"op": "expect", "check": "count", "value": 1, "target": {"role": "button", "name": "Dismiss"}}
        first = "<article><em>Short answer</em><p>Author A</p></article>"
        second = "<article><em>Detailed answer</em><p>Author B</p></article>"
        anchor = '<a href="/shelf">Example</a>'
        button = "<button>Example</button>"
        price = '<section aria-label="Current price">{}</section>'
        minimum = {"op": "expect", "check": "integer_at_least", "value": 1000,
                   "target": {"role": "region", "name": "Current price"}}
        maximum = {**minimum, "check": "integer_at_most"}
        status = '<div role="status" aria-label="Saved"><button>Undo</button>{}</div>'
        samples = {
            "/ordered": (first + second + "<span hidden>Short answer</span>", order, True),
            "/reversed": (second + first, order, False),
            "/ties": ("".join(price.format(value) for value in ("USD 2.00", "$2.00", "$10.00")), amounts, True),
            "/strings": ("".join(price.format(value) for value in ("10.00", "2.00")), amounts, False),
            "/larger": (price.format("1,050"), minimum, True),
            "/below": (price.format("999"), minimum, False),
            "/equal": (price.format("1000"), maximum, True),
            "/above": (price.format("1001"), maximum, False),
            "/missing": ("", maximum, False),
            "/link": (anchor, link, True),
            "/button": (button, link, True),
            "/both": (anchor + button, link, False),
            "/inside": (status.format("<button>Dismiss</button>"), dismiss, True),
            "/outside": (status.format("") + "<button>Dismiss</button>", dismiss, False),
        }

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                body = samples.get(self.path, ("", None, False))[0]
                self.wfile.write(('<main><span>Detailed answer</span><button>Example</button>'
                                  '<section aria-label="Results">' + body + '</section></main>').encode())

            def log_message(self, *args):
                pass

        plan = {"cases": [{"requirement_id": "R", "title": route, "source": "requirements.yaml#/description",
                           "variables": {"destination": {"value": "Example"}},
                           "steps": [{"op": "goto", "url": route}, assertion]}
                          for route, (_, assertion, _) in samples.items()]}
        directory = self.root / "scope-and-order"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "scope-and-order-results", 300)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertIn("cases", result, result)
        self.assertEqual({case["title"]: case["passed"] for case in result["cases"]},
                         {f"R / {route}": passed for route, (_, _, passed) in samples.items()}, result)
        wrong = next(case for case in result["cases"] if case["title"] == "R / /strings")
        self.assertIn("10 then 2 violate ascending order", wrong["errors"][0]["message"])

    def test_click_cannot_look_up_a_random_name_before_supplying_it_to_the_page(self):
        plan = self.template_plan("{shelf name}", {"shelf": {"value": "Shelf", "unique": True}},
                                  bindings={"shelf name": "shelf"})
        steps = plan["cases"][0]["steps"]
        steps.insert(1, {"op": "click", "target": deepcopy(steps[-1]["target"])})
        with self.assertRaisesRegex(ValueError, "before supplying it to the page"):
            validate_plan(self.raw, self.contracts, plan)
        steps[1] = {"op": "click", "target": {"role": "button", "name": "${shelf}"}}
        with self.assertRaisesRegex(ValueError, "before supplying it to the page"):
            validate_plan(self.raw, self.contracts, plan)
        steps.insert(1, {"op": "fill", "target": {"role": "textbox", "name": "Name"}, "value": "${shelf}"})
        validate_plan(self.raw, self.contracts, plan)

    def test_record_keys_require_an_explicit_column_values_and_comparison(self):
        plan = self.plan()
        steps = plan["cases"][0]["steps"]
        steps.append(self.record_step())
        validate_plan(self.raw, self.contracts, plan)
        for changes in ({"key": ""}, {"comparison": "contains"}, {"value": "Item A"},
                        {"value": ["Item A", "Item A"]}, {"value": [""]}, {"op": "click"},
                        {"target": {"text": "Results"}}, {"target": {"role": "heading", "name": "Results"}},
                        {"target": {"role": "region"}}):
            steps[-1] = {**self.record_step(), **changes}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_plan(self.raw, self.contracts, plan)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_record_keys_reject_joined_fields_and_wrong_order_across_layouts(self):
        def table(first, second):
            return ("<table><thead><tr><th>Reference</th><th>Location</th></tr></thead>"
                    f"<tbody><tr><td>{first}</td><td>North</td></tr>"
                    f"<tr><td>{second}</td><td>South</td></tr></tbody></table>")

        pages = {
            "/native": table("Item A", "Item B"),
            "/aria": ('<div role="table"><div role="row"><div role="columnheader">Reference</div></div>'
                      '<div role="row"><div role="cell"><strong>Item A</strong> North</div></div>'
                      '<div role="row"><div role="cell">Item B</div></div></div>'),
            "/joined": table("<span>Item A</span><span>North</span>", "Item B"),
            "/hidden": table("<span hidden>Item A</span>North", "Item B"),
            "/reversed": table("Item B", "Item A"),
            "/members": table("Item B", "Item A"),
            "/duplicate": table("Item A", "Item A"),
        }
        cases = [{"requirement_id": "R", "source": "requirements.yaml#/description", "title": route,
                  "steps": [{"op": "goto", "url": route},
                            {**self.record_step(), "comparison": "members" if route == "/members" else "ordered"}]}
                 for route in pages]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(('<section aria-label="Results">' + pages.get(self.path, "") + '</section>').encode())

            def log_message(self, *args):
                pass

        directory = self.root / "record-suite"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "record-results", 150)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        expected = {f"R / {p}": p in {"/native", "/aria", "/members"} for p in pages}
        self.assertIn("cases", result, result)
        self.assertEqual({item["title"]: item["passed"] for item in result["cases"]}, expected,
                         {item["title"]: item["errors"] for item in result["cases"]
                          if expected[item["title"]] != item["passed"]})
        joined = next(item for item in result["cases"] if item["title"] == "R / /joined")
        self.assertEqual(joined["requirement_ids"], ["R"])
        self.assertIn("Item ANorth", joined["errors"][0]["message"])

    def test_code_and_manifest_share_the_same_case_objects(self):
        plan = self.plan()
        report = compile_plan(self.input, self.root / "tests", plan)
        self.assertEqual(report["cases"][0]["title"], "R / Save and undo")
        self.assertEqual(report["cases"][0]["ui_checks"], ["UI-1", "UI-2"])
        self.assertEqual(report["unchecked_ui_declarations"], [])
        self.assertNotIn("ui_checks", plan["cases"][0])
        source = (self.root / "tests/acceptance.spec.ts").read_text(encoding="utf-8")
        self.assertIn('"title": "Save and undo"', source)
        self.assertIn('test(plan.requirement_id + " / " + plan.title', source)
        self.assertIn(report["cases"][0]["selection_tag"], source)
        self.assertNotIn("selection_tag", plan["cases"][0])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_frozen_case_selection_uses_exact_identity_and_full_check_includes_failures(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<main><h1>Notes</h1></main>")

            def log_message(self, *args):
                pass

        cases = [{"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                  "steps": [{"op": "goto", "url": "/"},
                            {"op": "expect", "check": "visible", "target": {"role": "heading", "name": name}}]}
                 for title, name in [("Open (notes) +", "Notes"), ("Open (notes) + details", "Missing"),
                                     ("Later case", "Notes")]]
        directory = self.root / "tagged"
        manifest = compile_plan(self.input, directory, {"cases": cases})
        tags = [case["selection_tag"] for case in manifest["cases"]]
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                focused = suite(url, self.root / "focused", 30, selection=tags[:1])
                fast = suite(url, self.root / "fast", 30)
                final = suite(url, self.root / "final", 30, exhaustive=True)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertTrue(focused["passed"], focused)
        self.assertEqual([item["selection_tag"] for item in focused["cases"]], tags[:1])
        self.assertEqual(focused["selection"], {"selected": 1, "executed": 1, "not_selected": 2, "not_executed": 0})
        self.assertEqual(focused["requirements"]["R"]["status"], "UNVERIFIED")
        self.assertEqual(fast["selection"]["not_executed"], 1)
        self.assertFalse(final["passed"], final)
        self.assertEqual(final["selection"], {"selected": 3, "executed": 3, "not_selected": 0, "not_executed": 0})
        self.assertEqual({case["selection_tag"]: case["status"] for case in final["cases"]},
                         {tags[0]: "PASSED", tags[1]: "FAILED", tags[2]: "PASSED"})
        self.assertIn("plan_failure", next(item for item in final["cases"] if item["status"] == "FAILED"))

    def template_plan(self, label, variables=None, **target_options):
        original = {'id': 'R', 'description': f'The parent action uses the actual object name: "{label}"(role=button).'}
        (self.input / 'requirements.yaml').write_text(yaml.safe_dump(original, allow_unicode=True), encoding='utf-8')
        self.raw, self.contracts = compile_requirements(self.input)
        return {'cases': [{'requirement_id': 'R', 'title': 'Object identity',
            'source': 'requirements.yaml#/description', 'variables': variables or {},
            'steps': [{'op': 'goto', 'url': '/'},
                      {'op': 'expect', 'target': {'declaration': 'UI-1', **target_options}, 'check': 'visible'}]}]}

    def test_integer_bounds_need_a_numeric_limit_and_independent_locator(self):
        for check in ("integer_at_least", "integer_at_most"):
            plan = self.template_plan("Inspect")
            step = plan["cases"][0]["steps"][1]
            step.update(check=check, target={"role": "status", "name": "Total"}, value=0)
            validate_plan(self.raw, self.contracts, plan)
            for invalid in ({"value": True}, {"value": 1.2}, {"value": "9"}, {"value": 2**53},
                            {"key": "random"}, {"target": {"text": "9"}}):
                bad = deepcopy(plan)
                bad["cases"][0]["steps"][1].update(invalid)
                with self.assertRaises(ValueError):
                    validate_plan(self.raw, self.contracts, bad)

    def test_all_unbound_declaration_slots_are_rejected(self):
        for slot in ('item', 'item.name', 'item_name', 'item name', 'containing shelf name',
                     '书架名称', '书架 名称', 'item-name'):
            with self.subTest(slot=slot):
                plan = self.template_plan('{' + slot + '}')
                with self.assertRaisesRegex(ValueError, 'template'):
                    validate_plan(self.raw, self.contracts, plan)

    def test_explicit_bindings_support_descriptive_slots_and_preserve_input(self):
        plan = self.template_plan('{containing shelf name} / {item-name} / {书架名称}',
            {'shelf': {'value': 'Shelf A'}, 'item': {'value': 'Book A'}},
            bindings={'containing shelf name': 'shelf', 'item-name': 'item', '书架名称': 'shelf'})
        original = deepcopy(plan)
        cases = validate_plan(self.raw, self.contracts, plan)
        self.assertEqual(cases[0]['steps'][1]['target']['bindings']['item-name'], 'item')
        self.assertEqual(plan, original)

    def test_existing_identifier_slots_keep_implicit_bindings(self):
        plan = self.template_plan('{item.name}', {'item.name': {'value': 'Book A'}})
        validate_plan(self.raw, self.contracts, plan)

    def test_explicit_literal_name_override_replaces_template_requirements(self):
        original = {'id': 'R', 'description':
            '"{item name}"(role=button). Its accessible name is "Parent shelf".'}
        (self.input / 'requirements.yaml').write_text(yaml.safe_dump(original), encoding='utf-8')
        raw, contracts = compile_requirements(self.input)
        plan = {'name_resolutions': {'UI-1': {'name': 'Parent shelf',
            'source': 'requirements.yaml#/description', 'evidence': 'Its accessible name is "Parent shelf".'}},
            'cases': [{'requirement_id': 'R', 'title': 'Explicit name', 'source': 'requirements.yaml#/description',
                'steps': [{'op': 'goto', 'url': '/'},
                          {'op': 'expect', 'target': {'declaration': 'UI-1'}, 'check': 'visible'}]}]}
        validate_plan(raw, contracts, plan)

    def test_binding_retry_locates_declaration_and_slots_without_variable_values(self):
        for bindings in ({"item": "key"}, {"record title": "missing"}):
            plan = self.template_plan("Open {record title}", {"key": {"value": "private data"}},
                                      bindings=bindings)
            with self.assertRaises(ValueError) as error:
                validate_plan(self.raw, self.contracts, plan)
            message = str(error.exception)
            for part in ("step 2", "UI-1", "record title", "target.bindings"):
                self.assertIn(part, message)
            self.assertNotIn("private data", message)

    def test_invalid_template_bindings_are_rejected(self):
        for bindings in (None, [], {'unknown slot': 'shelf'}, {'containing shelf name': 'missing'},
                         {'containing shelf name': '${shelf}'}, {'containing shelf name': 5}):
            with self.subTest(bindings=bindings):
                plan = self.template_plan('{containing shelf name}', {'shelf': {'value': 'Shelf A'}},
                                          bindings=bindings)
                with self.assertRaises(ValueError):
                    validate_plan(self.raw, self.contracts, plan)
        plan = self.plan()
        plan['cases'][0]['steps'][1]['target']['bindings'] = {'name': 'shelf'}
        with self.assertRaises(ValueError):
            validate_plan(self.raw, self.contracts, plan)

    def test_malformed_declaration_slots_are_rejected(self):
        for label in ('{}', '{missing', 'missing}', '{{name}}', '{ }'):
            with self.subTest(label=label):
                plan = self.template_plan(label, {'name': {'value': 'Shelf A'}})
                with self.assertRaisesRegex(ValueError, 'template'):
                    validate_plan(self.raw, self.contracts, plan)

    def test_bindings_cover_implicit_container_templates(self):
        (self.input / 'requirements.yaml').write_text(yaml.safe_dump({'id': 'R', 'description':
            'Show "{parent name}"(role=region) with "{item name}"(role=button).'}), encoding='utf-8')
        raw, contracts = compile_requirements(self.input)
        plan = {'cases': [{'requirement_id': 'R', 'title': 'Contained identity',
            'source': 'requirements.yaml#/description',
            'variables': {'parent': {'value': 'Shelf A'}, 'item': {'value': 'Book A'}},
            'steps': [{'op': 'goto', 'url': '/'}, {'op': 'expect', 'check': 'visible',
                'target': {'declaration': 'UI-2', 'bindings': {'parent name': 'parent', 'item name': 'item'}}}]}]}
        validate_plan(raw, contracts, plan)
        del plan['cases'][0]['steps'][1]['target']['bindings']['parent name']
        with self.assertRaisesRegex(ValueError, 'template'):
            validate_plan(raw, contracts, plan)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_template_runtime_accepts_bound_names_and_rejects_literal_mutants(self):
        raw = {'id': 'R', 'description': '\n'.join([
            '"{shelfName}"(role=button).', '"{containing shelf name}"(role=button).',
            '"{书架名称}"(role=button).', '"{constructor}"(role=button).',
            '"{parent name}"(role=region) with "{item name}"(role=button).'])}
        (self.input / 'requirements.yaml').write_text(yaml.safe_dump(raw, allow_unicode=True), encoding='utf-8')
        _, contracts = compile_requirements(self.input)
        declarations = {item['label']: item['id'] for item in contracts['ui_declarations']}
        variables = {'shelfName': {'value': 'Shelf A'}, 'other': {'value': 'Shelf B'},
                     'book': {'value': 'Book A'}, 'literal': {'value': '{literal name}'}}
        cases, expected = [], {}

        def add_case(title, targets, valid=True):
            cases.append({'requirement_id': 'R', 'title': title, 'source': 'requirements.yaml#/description',
                'variables': variables, 'steps': [{'op': 'goto', 'url': '/valid' if valid else '/literal'},
                    *({'op': 'expect', 'target': target, 'check': 'visible'} for target in targets)]})
            expected['R / ' + title] = valid

        for label, bindings in [('{shelfName}', {}), ('{containing shelf name}', {'containing shelf name': 'shelfName'}),
                                ('{书架名称}', {'书架名称': 'shelfName'})]:
            target = {'declaration': declarations[label], 'bindings': bindings}
            add_case(label + ' bound', [target])
            add_case(label + ' literal mutant', [target], valid=False)
        parent = declarations['{containing shelf name}']
        add_case('Two objects use separate bindings', [
            {'declaration': parent, 'bindings': {'containing shelf name': 'shelfName'}},
            {'declaration': parent, 'bindings': {'containing shelf name': 'other'}}])
        add_case('Braces in actual data stay literal', [
            {'declaration': parent, 'bindings': {'containing shelf name': 'literal'}}])
        add_case('Automatic container binding', [{'declaration': declarations['{item name}'],
            'bindings': {'parent name': 'shelfName', 'item name': 'book'}}])
        add_case('Prototype property names bind explicitly', [{'declaration': declarations['{constructor}'],
            'bindings': {'constructor': 'shelfName'}}])
        directory = self.root / 'template-suite'
        compile_plan(self.input, directory, {'cases': cases})

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = ('<button>Shelf A</button><button>Shelf B</button><button>{literal name}</button>'
                        '<section role="region" aria-label="Shelf A"><button>Book A</button></section>')
                if self.path == '/literal':
                    body = '<button>{shelfName}</button><button>{containing shelf name}</button><button>{书架名称}</button>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(('<html><body>' + body + '</body></html>').encode('utf-8'))

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            suite = BrowserSuite(directory, Path(os.environ['REACT_PLAYWRIGHT_CLI']),
                                 channel=os.environ.get('REACT_BROWSER_CHANNEL'), max_failures=0)
            result = suite(f'http://127.0.0.1:{server.server_port}', self.root / 'template-results', 240)
            self.assertEqual({case['title']: case['passed'] for case in result['cases']}, expected, result)
            self.assertEqual(result['kind'], 'ASSERTION_FAILURE')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_case_requires_real_assertions_and_requirement_coverage(self):
        for variant in ("no assertion", "missing requirement", "duplicate"):
            plan = self.plan()
            if variant == "no assertion":
                plan["cases"][0]["steps"] = [{"op": "goto", "url": "/"}]
            elif variant == "missing requirement":
                self.contracts["implementation_ids"].append("OTHER")
            else:
                plan["cases"].append(deepcopy(plan["cases"][0]))
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                validate_plan(self.raw, self.contracts, plan)

    def test_case_source_must_identify_its_scenario_and_cannot_cover_a_sibling(self):
        source = self.input / "requirements.yaml"
        with source.open(encoding="utf-8") as stream:
            original = yaml.safe_load(stream)
        original["scenarios"] = [{"name": title, "steps": [{"Then": "Saved"}]} for title in ("Save", "Undo")]
        source.write_text(yaml.safe_dump(original), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        plan = self.plan()
        with self.assertRaisesRegex(ValueError, "assigned original scenario"):
            validate_plan(raw, contracts, plan)
        first, second = "requirements.yaml#/scenarios/0", "requirements.yaml#/scenarios/1"
        plan["cases"][0]["source"] = first + "/steps/0/Then"
        with self.assertRaisesRegex(ValueError, second):
            validate_plan(raw, contracts, plan)
        plan["cases"].append({**deepcopy(plan["cases"][0]), "title": "Undo only",
                              "source": second, "scenario_id": first})
        with self.assertRaisesRegex(ValueError, "scenario ID disagrees"):
            validate_plan(raw, contracts, plan)
        plan["cases"][1]["scenario_id"] = second
        self.assertEqual([case["scenario_id"] for case in validate_plan(raw, contracts, plan)], [first, second])

    def test_browser_operations_are_explicit_and_navigation_is_local(self):
        for step in [{"op": "run", "code": "anything"}, {"op": "goto", "url": "https://example.com"},
                     {"op": "goto", "url": "//example.com"}, {"op": "goto", "url": "/\\example.com"}]:
            plan = self.plan()
            plan["cases"][0]["steps"].insert(0, step)
            with self.subTest(step=step), self.assertRaises(ValueError):
                validate_plan(self.raw, self.contracts, plan)

    def test_actor_is_an_optional_static_name_on_navigation_only(self):
        plan = self.plan()
        steps = plan["cases"][0]["steps"]
        steps[0]["actor"] = "author"
        steps.insert(1, {"op": "goto", "url": "/", "actor": "viewer"})
        [case] = validate_plan(self.raw, self.contracts, plan)
        self.assertEqual([step["actor"] for step in case["steps"][:2]], ["author", "viewer"])
        for invalid in ("", "${name}", {"name": "viewer"}):
            with self.subTest(actor=invalid), self.assertRaisesRegex(ValueError, "actor"):
                steps[1]["actor"] = invalid
                validate_plan(self.raw, self.contracts, plan)
        steps[1]["actor"] = "viewer"
        steps[2]["actor"] = "viewer"
        with self.assertRaisesRegex(ValueError, "browser-step options"):
            validate_plan(self.raw, self.contracts, plan)

    def test_declared_names_and_ownership_cannot_be_overridden_in_the_plan(self):
        for change in ({"name": "Something else"}, {"within": {"role": "main"}}):
            plan = self.plan()
            step = 2 if "name" in change else 3
            plan["cases"][0]["steps"][step]["target"].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "compiled contract"):
                validate_plan(self.raw, self.contracts, plan)

    def test_an_unspecified_container_can_be_scoped_to_original_workflow_context(self):
        plan = self.plan()
        plan["cases"][0]["steps"][2]["target"]["within"] = {"role": "main"}
        validate_plan(self.raw, self.contracts, plan)

    def test_legacy_step_scope_is_preserved_as_target_scope(self):
        plan = self.plan()
        plan["cases"][0]["steps"][1]["within"] = {"role": "main"}
        cases = validate_plan(self.raw, self.contracts, plan)
        self.assertEqual(cases[0]["steps"][1]["target"]["within"], {"role": "main"})
        self.assertNotIn("within", cases[0]["steps"][1])
        self.assertIn("within", plan["cases"][0]["steps"][1])

    def test_ignored_browser_options_and_conflicting_scopes_are_rejected(self):
        for variant in ("step", "target", "conflict"):
            plan = self.plan()
            step = plan["cases"][0]["steps"][1]
            if variant == "step":
                step["timeout"] = 100
            elif variant == "target":
                step["target"]["exact"] = False
            else:
                step["within"] = {"role": "main"}
                step["target"]["within"] = {"role": "dialog"}
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                validate_plan(self.raw, self.contracts, plan)

    def test_missing_variables_invalid_assertions_and_bad_sources_are_rejected(self):
        for variant in ("variable", "assertion", "source", "count"):
            plan = self.plan()
            if variant == "variable":
                plan["cases"][0]["steps"][1]["target"]["name"] = "${missing}"
            elif variant == "assertion":
                plan["cases"][0]["steps"][2]["check"] = "always_true"
            elif variant == "count":
                plan["cases"][0]["steps"][2].update(check="count", value=True)
            else:
                plan["cases"][0]["source"] = "requirements.yaml#/missing"
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                validate_plan(self.raw, self.contracts, plan)

    def test_failed_validation_leaves_original_plan_and_output_intact(self):
        plan = self.plan()
        plan["cases"][0]["steps"].append({"op": "unknown"})
        original = deepcopy(plan)
        with self.assertRaises(ValueError):
            compile_plan(self.input, self.root / "tests", plan)
        self.assertEqual(plan, original)
        self.assertFalse((self.root / "tests").exists())

    def test_legacy_email_normalization_preserves_literals_and_original_input(self):
        plan = self.plan()
        plan["cases"][0]["variables"] = {
            "email": {"value": "new_stack_user+signup@example.com", "unique": True},
            "seed": {"value": "stack_user@example.com"},
            "title": {"value": "A note", "unique": True},
            "invalid": {"value": "malformed-address"},
        }
        original = deepcopy(plan)
        cases = validate_plan(self.raw, self.contracts, plan)
        self.assertEqual(cases[0]["variables"]["email"]["value"], "new_stack_user+signup+${unique}@example.com")
        for key in ("seed", "title", "invalid"):
            self.assertEqual(cases[0]["variables"][key], original["cases"][0]["variables"][key])
        self.assertEqual(plan, original)

    def test_source_pointers_resolve_escaped_dictionary_keys_and_list_indexes(self):
        source = {"a/b": {"~key": [{"Then": "observable"}]}}
        self.assertEqual(resolve_source(source, "requirements.yaml#/a~1b/~0key/0/Then"), "observable")
        for pointer in ("requirements.yaml#/a~1b/~0key/1", "requirements.yaml#/missing", "application.ts#"):
            with self.subTest(pointer=pointer), self.assertRaises(ValueError):
                resolve_source(source, pointer)

    def test_explicit_original_name_resolves_before_feedback_default(self):
        (self.input / "requirements.yaml").write_text('''id: R
description: 'Click Save to show "Saved"(role=status). Its accessible name is "Confirmation".'
''', encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        resolution = {"UI-1": {"name": "Confirmation", "source": "requirements.yaml#/description",
                                "evidence": 'Its accessible name is "Confirmation".'}}
        declarations = resolve_names(raw, contracts, resolution)
        self.assertEqual(declarations["UI-1"]["resolved_accessible_name"], "Confirmation")
        self.assertEqual(declarations["UI-1"]["label"], "Saved")
        self.assertEqual(contracts["ui_declarations"][0]["default_accessible_name"], "Saved")

    def test_explicit_unnamed_feedback_can_override_the_default(self):
        (self.input / "requirements.yaml").write_text('''id: R
description: 'Show "Saved"(role=status). This status has no accessible name.'
''', encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        declarations = resolve_names(raw, contracts, {"UI-1": {"name": "", "source": "requirements.yaml#/description",
                                       "evidence": "This status has no accessible name."}})
        self.assertEqual(declarations["UI-1"]["resolved_accessible_name"], "")

    def test_name_overrides_require_actual_naming_evidence(self):
        for resolution in (
            {"name": "Different", "source": "requirements.yaml#/description", "evidence": "Click Save"},
            {"name": "", "source": "requirements.yaml#/description", "evidence": "Click Save"},
            {"name": "Different", "source": "requirements.yaml#/description", "evidence": "absent clause"},
        ):
            with self.subTest(resolution=resolution), self.assertRaises(ValueError):
                resolve_names(self.raw, self.contracts, {"UI-1": resolution})

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_failed_heading_after_reload_reports_the_editor_route(self):
        plan = self.plan()
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/records/1"},
            {"op": "click", "target": {"role": "button", "name": "Edit"}},
            {"op": "click", "target": {"role": "button", "name": "Save"}},
            {"op": "expect", "check": "text", "target": {"role": "heading"}, "value": "Details"},
            {"op": "reload"},
            {"op": "expect", "check": "text", "target": {"role": "heading"}, "value": "Details"},
        ]
        directory = self.root / "suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = ('<h1>Details</h1><button onclick="location.href=\'/records/1/edit\'">Edit</button>'
                        if self.path == "/records/1" else
                        '<h1>Edit record</h1><button onclick="document.querySelector(\'h1\').textContent=\'Details\'">Save</button>')
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "run", 60)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE", result)
        case = verification_feedback({"passed": False, "acceptance": result})["failed_cases"][0]
        self.assertEqual(case["plan_failure"]["step"], {"number": 6, **plan["cases"][0]["steps"][-1]})
        self.assertEqual(case["plan_failure"]["previous_step"], {"number": 5, "op": "reload"})
        self.assertEqual(case["plan_failure"]["page_path_at_error"], "/records/1/edit")
        recent = case["plan_failure"]["recent_steps"]
        self.assertEqual([step["op"] for step in recent], ["click", "click", "expect", "reload"])
        self.assertEqual(recent[1]["target"], {"role": "button", "name": "Save"})
        self.assertEqual(recent[2]["value"], "Details")
        self.assertEqual(case["plan_failure"]["last_reload"],
                         {"step": 5, "before": "/records/1/edit", "after": "/records/1/edit"})
        self.assertIn("getByRole('heading'", case["errors"][0]["message"])
        self.assertIn("Edit record", case["errors"][0]["message"])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_failed_action_reports_intervening_main_frame_navigation(self):
        plan = self.plan()
        plan["cases"][0]["steps"] = [
            {"op": "goto", "url": "/"},
            {"op": "click", "target": {"role": "button", "name": "Browse"}},
            {"op": "click", "target": {"role": "button", "name": "Filter"}},
            {"op": "expect", "check": "visible", "target": {"role": "region", "name": "Filter panel"}},
        ]
        directory = self.root / "suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"""<button>Browse</button><script>
                    document.querySelector('button').onclick = () => {
                        history.pushState(null, '', '/browse');
                        document.body.innerHTML = '<button disabled>Filter</button>';
                        setTimeout(() => {
                            history.replaceState(null, '', '/');
                            document.body.innerHTML = '<h1>Home</h1>';
                        }, 180);
                    };
                </script>""")

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "run", 60)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(result["kind"], "ASSERTION_FAILURE", result)
        diagnostic = result["cases"][0]["plan_failure"]
        self.assertEqual(diagnostic["step"]["target"]["name"], "Filter")
        self.assertEqual(diagnostic["page_path_at_error"], "/")
        self.assertEqual([(hop["from"], hop["to"]) for hop in diagnostic["route_changes"][-2:]],
                         [("/", "/browse"), ("/browse", "/")])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_backend_accepts_valid_markup_and_rejects_semantic_mutants(self):
        directory = self.root / "suite"
        compile_plan(self.input, directory, self.plan())
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        collected = suite.collect(self.root / "collection")
        self.assertTrue(collected["passed"], collected)
        current = {"html": ""}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                data = current["html"].encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        controls = '<span>Saved</span><button id="undo">Undo</button>'
        bodies = {
            "valid": '<div role="status" aria-label="Saved">' + controls + '</div>',
            "unnamed": '<div role="status">' + controls + '</div>',
            "wrong_name": '<div role="status" aria-label="Saved Undo">' + controls + '</div>',
            "wrong_text": '<div role="status" aria-label="Saved"><span>Different message</span><button id="undo">Undo</button></div>',
            "orphan_action": '<div role="status" aria-label="Saved"><span>Saved</span></div><button id="undo">Undo</button>',
        }

        def html(body):
            return '<html><body><button id="save">Save</button><div id="feedback" hidden>' + body + '''</div>
<p id="undone" hidden>Undone</p><script>
document.querySelector('#save').onclick=()=>{document.querySelector('#feedback').hidden=false;};
document.querySelector('#undo').onclick=()=>{document.querySelector('#feedback').hidden=true;document.querySelector('#undone').hidden=false;};
</script></body></html>'''

        try:
            for name, body in bodies.items():
                current["html"] = html(body)
                result = suite(url, self.root / name, 90)
                with self.subTest(variant=name):
                    self.assertEqual(result["passed"], name == "valid", result)
                    self.assertEqual(result["kind"], "ACCEPTANCE_PASSED" if name == "valid" else "ASSERTION_FAILURE")
            for name, clause, accessible_name, body in [
                ("explicit_name", 'Its accessible name is "Confirmation".', "Confirmation",
                 '<div role="status" aria-label="Confirmation">' + controls + '</div>'),
                ("explicit_unnamed", "This status has no accessible name.", "", bodies["unnamed"]),
            ]:
                (self.input / "requirements.yaml").write_text(yaml.safe_dump({**self.raw, "extra": clause}), encoding="utf-8")
                plan = self.plan()
                plan["name_resolutions"] = {"UI-1": {"name": accessible_name,
                    "source": "requirements.yaml#/extra", "evidence": clause}}
                directory = self.root / (name + "-suite")
                compile_plan(self.input, directory, plan)
                resolved_suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                                              channel=os.environ.get("REACT_BROWSER_CHANNEL"))
                current["html"] = html(body)
                result = resolved_suite(url, self.root / name, 90)
                with self.subTest(variant=name):
                    self.assertTrue(result["passed"], result)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_named_counter_can_display_numeric_content(self):
        (self.input / "requirements.yaml").write_text('''id: R
description: '"Title character count"(role=status) shows the length of the entered title.'
''', encoding="utf-8")
        plan = {"cases": [{"requirement_id": "R", "title": "Counter", "source": "requirements.yaml#/description",
            "steps": [{"op": "goto", "url": "/"},
                      {"op": "expect", "target": {"declaration": "UI-1"}, "check": "visible"},
                      {"op": "expect", "target": {"declaration": "UI-1"}, "check": "text", "value": "3"}]}]}
        directory = self.root / "counter-suite"
        compile_plan(self.input, directory, plan)
        current = {"value": "3"}
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(('<div role="status" aria-label="Title character count">' + current["value"] + '</div>').encode())
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                                 channel=os.environ.get("REACT_BROWSER_CHANNEL"))
            result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "counter-results", 30)
            self.assertTrue(result["passed"], result)
            current["value"] = "4"
            result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "wrong-counter-results", 30)
            self.assertFalse(result["passed"], result)
            self.assertEqual(result["kind"], "ASSERTION_FAILURE")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_unique_email_values_preserve_browser_validation(self):
        (self.input / "requirements.yaml").write_text("id: R\ndescription: Accept valid emails and reject malformed addresses.\n", encoding="utf-8")
        cases = []
        for title, value, unique, expected in [
            ("Legacy email", "new_stack_user+signup@example.com", True, "Valid"),
            ("Explicit template", "user+${unique}@example.com", True, "Valid"),
            ("Negative example", "malformed-address", False, "Invalid"),
        ]:
            cases.append({"requirement_id": "R", "source": "requirements.yaml#/description", "title": title,
                "variables": {"email": {"value": value, "unique": unique}}, "steps": [
                    {"op": "goto", "url": "/"},
                    {"op": "fill", "target": {"role": "textbox", "name": "Email"}, "value": "${email}"},
                    {"op": "expect", "target": {"role": "textbox", "name": "Email"}, "check": "value", "value": "${email}"},
                    {"op": "expect", "target": {"text": expected}, "check": "visible"}]})
        directory = self.root / "email-suite"
        compile_plan(self.input, directory, {"cases": cases})
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'''<input aria-label="Email" type="email" oninput="document.querySelector('output').textContent=this.validity.valid?'Valid':'Invalid'"><output></output>'''
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                                 channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)
            result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "email-results", 60)
            self.assertTrue(result["passed"], result)
            self.assertEqual(result["stats"]["expected"], 3)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_application_fixture_gives_each_case_a_fresh_data_file(self):
        (self.input / "requirements.yaml").write_text('''id: ROOT
children:
- id: FIRST
  description: The first scenario starts from a fresh application.
- id: SECOND
  description: The second scenario also starts from a fresh application.
''', encoding="utf-8")
        plan = {"cases": [{"requirement_id": rid, "title": "Fresh state", "source": f"requirements.yaml#/children/{index}",
                           "steps": [{"op": "goto", "url": "/"},
                                     {"op": "expect", "target": {"role": "heading", "name": "Visits 1"}, "check": "visible"}]}
                          for index, rid in enumerate(("FIRST", "SECOND"))]}
        directory = self.root / "isolated-suite"
        compile_plan(self.input, directory, plan)
        application = self.root / "application"
        server = application / "backend/dist/server.js"
        server.parent.mkdir(parents=True)
        server.write_text('''const http=require('node:http');
const fs=require('node:fs');
const filename=process.env.DATABASE_URL;
let count=fs.existsSync(filename)?Number(fs.readFileSync(filename,'utf8')):0;
const server=http.createServer((request,response)=>{
  if(request.url!=='/'){response.writeHead(404);response.end();return;}
  count+=1;fs.writeFileSync(filename,String(count));
  response.setHeader('Content-Type','text/html');
  response.end('<html><body><h1>Visits '+count+'</h1></body></html>');
});
server.listen(Number(process.env.PORT),'127.0.0.1',()=>{
  console.log('Application listening at http://127.0.0.1:'+server.address().port);
});
''', encoding="utf-8")
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        result = suite.for_application(application)("http://127.0.0.1:9", self.root / "isolated-results", 180)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["stats"]["expected"], 2)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_named_actors_share_application_data_but_keep_separate_sessions(self):
        (self.input / "requirements.yaml").write_text(
            "id: R\ndescription: Two users independently sign in and read the same saved record.\n", encoding="utf-8")
        appearance = lambda name: {"op": "expect", "check": "visible", "target": {"role": "heading", "name": name}}
        click = lambda name: {"op": "click", "target": {"role": "link", "name": name}}
        plan = {"cases": [{"requirement_id": "R", "title": "Shared record", "source": "requirements.yaml#/description",
                           "steps": [
                               {"op": "goto", "url": "/", "actor": "author"},
                               click("Sign in as author"), appearance("author / author"),
                               click("Save shared record"), appearance("Saved by author"),
                               {"op": "goto", "url": "/", "actor": "viewer"},
                               appearance("anonymous / anonymous"), appearance("Saved by author"),
                               click("Sign in as viewer"), appearance("viewer / viewer"),
                               {"op": "goto", "url": "/", "actor": "author"},
                               appearance("author / author"), appearance("Saved by author"),
                               {"op": "reload"}, appearance("author / author"),
                               {"op": "goto", "url": "/", "actor": "viewer"}, appearance("viewer / viewer"),
                           ]}]}
        directory = self.root / "multi-actor-suite"
        compile_plan(self.input, directory, plan)
        application = self.root / "multi-actor-app"
        server = application / "backend/dist/server.js"
        server.parent.mkdir(parents=True)
        server.write_text('''const http = require("node:http");
let savedBy;
const server = http.createServer((request, response) => {
  const login = /^\\/login-(author|viewer)$/.exec(request.url);
  const user = (request.headers.cookie || "").match(/user=(author|viewer)/)?.[1] || "anonymous";
  if (login) response.setHeader("Set-Cookie", "user=" + login[1] + "; Path=/");
  if (request.url === "/save" && user !== "anonymous") savedBy = user;
  response.setHeader("Content-Type", "text/html");
  response.end('<h1 id="identity"></h1>' +
    (login ? '<script>localStorage.setItem("user", ' + JSON.stringify(login[1]) +
      '); location.replace("/");</script>' : '<script>document.getElementById("identity").textContent = ' +
      JSON.stringify(user + " / ") + ' + (localStorage.getItem("user") || "anonymous");</script>') +
    (savedBy ? '<h2>Saved by ' + savedBy + '</h2>' : '') +
    '<a href="/login-author">Sign in as author</a><a href="/login-viewer">Sign in as viewer</a>' +
    '<a href="/save">Save shared record</a>');
});
server.listen(Number(process.env.PORT), "127.0.0.1", () => {
  console.log("Application listening at http://127.0.0.1:" + server.address().port);
});
''', encoding="utf-8")
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"))
        result = suite.for_application(application)("http://127.0.0.1:9", self.root / "actor-results", 60)
        self.assertTrue(result["passed"], result)


    def number_delta_plan(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({
            "id": "R",
            "description": 'Show "Total"(role=status) and "Apply adjustment"(role=button).',
            "scenarios": [{"name": "Apply and revert an adjustment", "steps": [{
                "Given": "A total determined by existing records.",
                "When": "Apply the adjustment and then apply it again to revert it.",
                "Then": "After the first activation the total is baseline+10. The second restores the baseline.",
            }]}],
        }), encoding="utf8")
        raw, contracts = compile_requirements(self.input)
        total = {"role": "status", "name": "Total"}
        toggle = {"op": "click", "target": {"role": "button", "name": "Apply adjustment"}}
        case = {"requirement_id": "R", "title": "Adjustment", "source": "requirements.yaml#/scenarios/0",
                "steps": [{"op": "goto", "url": "/"},
                          {"op": "expect", "check": "visible", "target": total},
                          {"op": "remember_number", "target": total, "key": "starting_total"},
                          toggle,
                          {"op": "expect", "check": "number_delta", "target": total, "key": "starting_total", "value": 10},
                          toggle,
                          {"op": "expect", "check": "number_delta", "target": total, "key": "starting_total", "value": 0}]}
        return raw, contracts, {"cases": [case]}

    def test_number_delta_requires_a_prior_observation_and_covers_source_delta(self):
        raw, contracts, plan = self.number_delta_plan()
        case = plan["cases"][0]
        with self.assertRaisesRegex(ValueError, "baseline\\+10"):
            validate_plan(raw, contracts, {"cases": [{**case, "steps": case["steps"][:2]}]})
        with self.assertRaisesRegex(ValueError, "prior remember_number"):
            validate_plan(raw, contracts, {"cases": [{**case, "steps": [*case["steps"][:2], *case["steps"][3:]]}]})
        with self.assertRaisesRegex(ValueError, "restores the baseline"):
            validate_plan(raw, contracts, {"cases": [{**case, "steps": case["steps"][:-1]}]})
        self.assertEqual(validate_plan(raw, contracts, plan)[0]["steps"][-1]["value"], 0)

    def test_reset_alternatives_are_bound_to_the_named_action_and_field(self):
        raw, contracts, plan = self.number_delta_plan()
        case = plan["cases"][0]
        clause = raw["scenarios"][0]["steps"][0]
        case["steps"] = [case["steps"][0], case["steps"][3],
                         {"op": "expect", "check": "value",
                          "target": {"role": "spinbutton", "name": "Threshold"}, "value": "12"}]
        for outcome, alternatives in [
            ("Apply adjustment resets Threshold to empty or 12.", ["", "12"]),
            ("Apply adjustment resets Threshold to 12 or 14.", ["12", "14"]),
            ("Apply adjustment resets Threshold to 12 or 14 if enabled.", None),
            ("Apply adjustment resets Threshold to 12 or 14.5.", None),
            ("Apply adjustment resets Threshold to 9 or 14.", None),
            ("Apply adjustment resets Other to 12 or 14.", None),
            ("Cancel resets Threshold to empty or 12.", None),
            ("Apply adjustment never resets Threshold to empty or 12.", None),
        ]:
            clause["Then"] = outcome
            compiled, = validate_plan(raw, contracts, plan, _annotate_scope=True)
            self.assertEqual(compiled["steps"][-1].get("allowed_values"), alternatives, outcome)
            self.assertNotIn("_source_bound", compiled["steps"][-1])
        case["steps"][-1]["allowed_values"] = ["12", "14"]
        with self.assertRaisesRegex(ValueError, "Unknown browser-step"):
            validate_plan(raw, contracts, plan)

    def test_unused_number_read_does_not_impose_a_single_integer_format(self):
        raw, contracts, plan = self.number_delta_plan()
        steps = plan["cases"][0]["steps"]
        unused = {"op": "remember_number", "target": {"role": "status", "name": "Range"}, "key": "unused"}
        steps.insert(1, unused)
        compiled = validate_plan(raw, contracts, plan)[0]["steps"]
        self.assertEqual(compiled[1], {"op": "expect", "check": "visible", "target": unused["target"]})
        self.assertEqual(compiled[3]["op"], "remember_number")
        self.assertEqual(compiled[-1]["check"], "number_delta")

    def viewport_plan(self):
        (self.input / "requirements.yaml").write_text(yaml.safe_dump({
            "id": "R", "description": 'Open "Topic"(role=button) and show "Selected topic"(role=heading).',
            "scenarios": [{"name": "Open the topic at a narrow viewport", "steps": [{
                "Given": "The topic index is open.",
                "When": "Resize the viewport to 390×844 and activate Topic.",
                "Then": "The selected heading is in the guide panel viewport and receives keyboard focus.",
            }]}],
        }), encoding="utf-8")
        raw, contracts = compile_requirements(self.input)
        return raw, contracts, {"cases": [{
            "requirement_id": "R", "title": "Topic", "source": "requirements.yaml#/scenarios/0",
            "steps": [
                {"op": "goto", "url": "/"},
                {"op": "viewport", "width": 390, "height": 844},
                {"op": "press", "value": "Tab"},
                {"op": "expect", "check": "focused", "target": {"role": "button", "name": "Topic"}},
                {"op": "press", "value": "Enter"},
                {"op": "expect", "check": "in_viewport", "target": {"role": "heading", "name": "Selected topic"}},
                {"op": "expect", "check": "focused", "target": {"role": "heading", "name": "Selected topic"}},
            ],
        }]}

    def test_viewport_case_requires_the_source_size_and_visibility_in_the_viewport(self):
        raw, contracts, plan = self.viewport_plan()
        case = plan["cases"][0]
        visible = {**case["steps"][-2], "check": "visible"}
        with self.assertRaisesRegex(ValueError, "390×844"):
            validate_plan(raw, contracts, {"cases": [{**case, "steps": [case["steps"][0], case["steps"][2], visible]}]})
        with self.assertRaisesRegex(ValueError, "in_viewport"):
            validate_plan(raw, contracts, {"cases": [{**case, "steps": [*case["steps"][:-2], visible, case["steps"][-1]]}]})
        with self.assertRaisesRegex(ValueError, "focused"):
            without_focus = [step for step in case["steps"] if step.get("check") != "focused"]
            validate_plan(raw, contracts, {"cases": [{**case, "steps": without_focus}]})
        with self.assertRaisesRegex(ValueError, "390×844"):
            wrong_size = {**case["steps"][1], "width": 375}
            validate_plan(raw, contracts, {"cases": [{**case, "steps": [case["steps"][0], wrong_size, *case["steps"][2:]]}]})
        self.assertEqual(validate_plan(raw, contracts, plan)[0]["steps"][1], case["steps"][1])

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_number_delta_distinguishes_state_change_and_restoration(self):
        _, _, plan = self.number_delta_plan()
        case = plan["cases"][0]
        cases = [{**case, "title": name, "steps": [{"op": "goto", "url": "/" + name}, *case["steps"][1:]]}
                 for name in ("correct", "wrong-change", "wrong-restore")]
        directory = self.root / "number-delta"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                increase = 0 if self.path == "/wrong-change" else 10
                remainder = 3 if self.path == "/wrong-restore" else 0
                markup = f'''<output id="total" aria-label="Total">1,072</output>
                  <button id="toggle">Apply adjustment</button><script>
                  let active = false;
                  document.querySelector("#toggle").onclick = () => {{
                    active = !active;
                    document.querySelector("#total").textContent =
                      (1072 + (active ? {increase} : {remainder})).toLocaleString("en-US");
                  }};
                  </script>'''
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(markup.encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out-delta", 90)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        results = {case["title"]: case for case in result["cases"]}
        self.assertEqual(results["R / correct"]["status"], "PASSED", result)
        self.assertEqual(results["R / wrong-change"]["plan_failure"]["step"]["number"], 5)
        self.assertEqual(results["R / wrong-restore"]["plan_failure"]["step"]["number"], 7)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_viewport_assertion_detects_a_visible_but_offscreen_heading(self):
        _, _, plan = self.viewport_plan()
        base = plan["cases"][0]
        cases = [{**base, "title": name, "steps": [{"op": "goto", "url": "/" + name}, *base["steps"][1:]]}
                 for name in ("scrolls", "does-not-scroll", "does-not-focus")]
        directory = self.root / "viewport"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                scroll = "heading.scrollIntoView();" if self.path != "/does-not-scroll" else ""
                focus = "heading.focus({preventScroll: true});" if self.path != "/does-not-focus" else ""
                script = f"""const heading = document.querySelector('h1');
                    document.querySelector('button').onclick = () => {{ {scroll} {focus} }};"""
                markup = f"""<style>button {{ display: none; }} h1 {{ margin-top: 1400px; }}
                  @media (width: 390px) and (height: 844px) {{ button {{ display: block; }} }}</style>
                  <button>Topic</button><h1 tabindex="-1">Selected topic</h1><script>{script}</script>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(markup.encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out-viewport", 80)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        results = {case["title"]: case for case in result["cases"]}
        self.assertEqual(results["R / scrolls"]["status"], "PASSED", result)
        broken = results["R / does-not-scroll"]
        self.assertEqual(broken["status"], "FAILED")
        self.assertEqual(broken["plan_failure"]["step"]["check"], "in_viewport")
        self.assertEqual(results["R / does-not-focus"]["status"], "FAILED")
        self.assertEqual(results["R / does-not-focus"]["plan_failure"]["step"]["check"], "focused")

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_combobox_supports_fill_and_select_option_on_native_and_custom_controls(self):
        (self.input / "requirements.yaml").write_text(
            'id: R\ndescription: Select "Country"(role=combobox) using native or custom choices.\n', encoding="utf-8")
        cases = []
        for title, url, op in (
            ("native select_option", "/native", "select_option"),
            ("native fill", "/native", "fill"),
            ("custom select_option", "/custom", "select_option"),
            ("custom fill", "/custom", "fill"),
        ):
            cases.append({"requirement_id": "R", "title": title, "source": "requirements.yaml#/description",
                          "steps": [
                              {"op": "goto", "url": url},
                              {"op": op, "target": {"role": "combobox", "name": "Country"}, "value": "China"},
                              {"op": "expect", "check": "text", "target": {"role": "status", "name": "Chosen"}, "value": "China"},
                          ]})
        directory = self.root / "combobox-suite"
        compile_plan(self.input, directory, {"cases": cases})
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/native":
                    body = """<label for="c">Country</label><select id="c" onchange="document.getElementById('out').textContent=this.value">
                      <option value="">Please select</option><option value="China">China</option></select><output id="out" aria-label="Chosen"></output>"""
                else:
                    body = """<button role="combobox" aria-label="Country" aria-expanded="false" onclick="document.getElementById('lb').hidden=false">Select</button>
                      <div id="lb" role="listbox" hidden><div role="option" onclick="document.getElementById('out').textContent='China';document.getElementById('lb').hidden=true">China</div></div>
                      <output id="out" aria-label="Chosen"></output>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out-combobox", 90)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertTrue(result["passed"], result)

    def test_validate_plan_supports_remember_count_and_count_delta(self):
        raw, contracts, _ = self.scoped_plan(
            '"Results"(role=region).',
            [{"op": "expect", "check": "visible", "target": {"role": "region", "name": "Results"}}],
        )
        steps = [
            {"op": "goto", "url": "/"},
            {"op": "remember_count", "target": {"role": "listitem", "within": {"role": "region", "name": "Results"}}, "key": "before"},
            {"op": "expect", "check": "count_delta", "target": {"role": "listitem", "within": {"role": "region", "name": "Results"}}, "key": "before", "value": 0},
        ]
        plan = {"cases": [{"requirement_id": "R", "source": "requirements.yaml#", "title": "Preserve count", "steps": steps}]}
        validate_plan(raw, contracts, plan, require_coverage=False)

        bad_missing_key = {"cases": [{"requirement_id": "R", "source": "requirements.yaml#", "title": "Bad", "steps": [
            {"op": "goto", "url": "/"},
            {"op": "expect", "check": "count_delta", "target": {"role": "listitem"}, "key": "missing", "value": 0},
        ]}]}
        with self.assertRaisesRegex(ValueError, "remember_count"):
            validate_plan(raw, contracts, bad_missing_key, require_coverage=False)

        bad_unused = {"cases": [{"requirement_id": "R", "source": "requirements.yaml#", "title": "Unused", "steps": [
            {"op": "goto", "url": "/"},
            {"op": "remember_count", "target": {"role": "listitem"}, "key": "before"},
            {"op": "expect", "check": "visible", "target": {"role": "region", "name": "Results"}},
        ]}]}
        with self.assertRaisesRegex(ValueError, "count_delta"):
            validate_plan(raw, contracts, bad_unused, require_coverage=False)

    @unittest.skipUnless(os.environ.get("REACT_BROWSER_TESTS") == "1", "Enable REACT_BROWSER_TESTS for live browser checks")
    def test_browser_remember_count_waits_for_async_records_and_verifies_zero_delta(self):
        req = {"id": "R", "description": '"Results"(role=region). "Save"(role=button).',
               "scenarios": [{"steps": [{"Given": "Results region.", "When": "Click Save.", "Then": "Existing records stay intact."}]}]}
        (self.input / "requirements.yaml").write_text(yaml.safe_dump(req), encoding="utf8")
        plan = {"cases": [{"requirement_id": "R", "source": "requirements.yaml#/scenarios/0", "title": "Async shared count",
                           "steps": [
                               {"op": "goto", "url": "/"},
                               {"op": "remember_count", "target": {"role": "row", "within": {"role": "region", "name": "Results"}}, "key": "before"},
                               {"op": "click", "target": {"role": "button", "name": "Save"}},
                               {"op": "expect", "check": "visible", "target": {"text": "Validation error"}},
                               {"op": "expect", "check": "count_delta", "target": {"role": "row", "within": {"role": "region", "name": "Results"}}, "key": "before", "value": 0},
                           ]}]}
        directory = self.root / "count-delta-suite"
        compile_plan(self.input, directory, plan)
        suite = BrowserSuite(directory, Path(os.environ["REACT_PLAYWRIGHT_CLI"]),
                             channel=os.environ.get("REACT_BROWSER_CHANNEL"), max_failures=0)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = """<section role="region" aria-label="Results"><div role="row">Wang Wu</div></section>
                <div id="err" hidden role="alert">Validation error</div>
                <button type="button" onclick="document.getElementById('err').hidden=false">Save</button>
                <script>setTimeout(() => { const s=document.querySelector('[aria-label="Results"]'); const d=document.createElement('div'); d.setAttribute('role','row'); d.textContent='Async Two'; s.appendChild(d); }, 80);</script>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = suite(f"http://127.0.0.1:{server.server_port}", self.root / "out-count-delta", 60)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertTrue(result["passed"], result)


if __name__ == "__main__":
    unittest.main()
