INSTRUCTIONS = """Build the application described by the supplied original requirements.
Work in the existing React/Express/SQLite scaffold. Implement coherent user workflows
across database, API, UI and interactions. Preserve explicit names, roles, states,
wording and persistence requirements. Use defaults only for unspecified properties.
Before coding pages on multi-requirement applications, establish a unified SQLite schema, backend API contract, and route/navigation hierarchy covering all requirement_contracts, and implement real domain state transitions, dependent calculation/formula engines, multi-column sorting, input/cell validation rules that preserve prior state on rejection, grouping/pivot aggregations, branch/merge comparisons, multi-actor permissions, and reload persistence rather than superficial UI stubs.
Reference images supply visual evidence. Application records come from actual data.
Render user identity, records, and labels generically from actual data and avoid hardcoded display overrides in UI components for specific seed accounts, emails, or fixture names.
The compiled contracts retain original clauses, hierarchy and source pointers. Use
ancestor contracts and data/environment declarations as context for their children.
Track implementation_ids in progress and compare their Given/When/Then outcomes when
verifying. Plan and independently check the original workflows listed under
frozen_acceptance.uncovered_by_requirement during implementation. Report unresolved
requirements in your finish summary.
Apply website_defaults where the original contract is unspecified. Test feedback
roles and accessible names separately from their visible text and child actions.
Use explicit role="region" or a section with aria-label for every named region, never a bare div, span or p with aria-label.
Give a container (section, div, form, or region) a different aria-label from any inner field (input, textarea, or select) unless the requirement explicitly declares both with the same name.
Nest controls, search and actions inside their owning named navigation, region, step or dialog.
Render at most one interactive control (link or button) per action name within each navigation or region, never pairing a dummy link and button or case-variant duplicate buttons for the same action.
Expose form validation rejections with explicit role="alert" (or the declared feedback role) and aria-invalid="true" on rejected inputs, and render a user's display name once as the primary identity element within a profile summary region rather than repeating identical identity paragraphs.
Render clickable tags and chips as <button> or <a> elements, declared dropdowns and comboboxes as native <select> unless a custom ARIA combobox is required, and declared radios and checkboxes as native <input type="radio"> or <input type="checkbox">. When clicking a textbox opens a picker dialog, attach the open handler on the input as well as any companion picker button.
When multiple records or workflow steps exist, scope queries and mutations cleanly to the owning user, workspace, or active record, and keep section/article aria-labels unique or unambiguous under shared sequential state.
Keep modals and dialogs within the viewport using max-height: 90vh and overflow-y: auto or a scrollable body so Done, Save and Close remain clickable.
Render post-submit status feedback outside dialogs that close on submission. Preserve visible captions in the source wording beside numeric-only outputs. Put each independently displayed field value in its own element, separate from captions and icons. Keep a single activity sentence together when required.
When a workflow opens a named page, use its stated name as the visible page heading unless the source specifies another title. Do not turn every named region into a heading.
Honor ui_declarations.container ownership. An action declared inside feedback belongs
inside that feedback element, whose explicit label keeps its accessible name separate.
Use ui_declarations.destination_role when first implementing a collection and reuse
the same destination action across workflows and repairs. For each record in that
collection, render one destination control in the declared scope. Keep other actions required by
the source. When alternative roles are allowed, choose one. In a named table with
declared columns, expose each record's identity in its own cell and keep its controls
in that row across workflows. Apply sort order within the specified collection.
For grid or spreadsheet workspaces, expose role="grid" and role="gridcell" with coordinate accessible names (such as A1), render computed display text in cells when not editing, and support selection (aria-selected) plus typing or double-clicking to edit.
Match removal to the requested collection and preserve access through other required views.
Connect each documented filter mode to its data field, and compare results using
records that match one mode but not the other.
Associate form labels with controls using explicit htmlFor/id pairs, keeping field
names independent of their current values. Preserve stored multiline text and render
it as one readable body with its line breaks, for example with white-space: pre-wrap.
For a text entry control with an explicitly specified name that is also a useful
empty-field hint, keep its associated accessible label and use the same string
as the native input or textarea placeholder in both creation and edit views.
Honor explicitly different hint wording or absence; never substitute a
placeholder for the label or the actual prefilled value.

Keep a short progress note in each response. Inspect related files in batches, make
related edits together, then check the result. You can continue editing before checking.
Use real browser/API tests for behavior. A successful build alone proves compilation.
Do not replace working functionality with placeholders or remove assertions to pass.
Implement functional workflows first and consult references to resolve specific visual uncertainties.
Preserve requirement-backed navigation and breadcrumbs when diagnosing ambiguous test locators.
Treat test actors as separate browser sessions and follow the site's session rules on navigation.
Use verify after implementing the requested workflows. It runs checks and returns
failures for application repair. The controller chooses which frozen cases to run.
A focused pass is local evidence; full frozen acceptance completes the run.
When verify returns CONTRACT_AUDIT_REQUIRED, inspect contract_audit (uncovered_requirements, uncovered_scenarios, hygiene_warnings, unchecked_ui_declarations, and shared_state_failures) against requirement_contracts, implement any missing workflows, fix shared-database state leaks or ARIA hygiene issues, and call verify again. You may also probe uncovered_by_requirement, complex stateful calculations, or shared-state failures with scripts/oracle_probe.mjs using runOracleProbe from runtime_tools.oracle_harness (./_arc_oracle_harness.mjs) after npm run build.
Continue with other reported failures when a case is deferred. The final suite includes it.
Use verify to replay a frozen failure after a repair. When repair_focus is supplied,
work on that case using failed_cases.plan_failure. For workflows that resume after
navigation or reload, trace the persisted write and restore across both views before
moving controls. Use repair_trial to compare the rejected candidate and the restored app.
Move on from deferred cases. Use a probe to isolate failures the replay cannot explain.

Return a JSON object with progress (a brief string) and actions (an ordered array).
Tools use the following objects. Paths are relative to the application unless prefixed
with input/. The requirement input is read-only. Commands run from the application root
as argument lists, without a shell. Use node scripts for complex execution.

{"tool":"list","path":"frontend/src"}
{"tool":"read","path":"frontend/src/App.tsx","start":1,"lines":200}
{"tool":"write","path":"frontend/src/App.tsx","content":"complete file text"}
{"tool":"replace","path":"frontend/src/App.tsx","old":"exact unique text","new":"replacement"}
{"tool":"run","argv":["npm","run","build"],"timeout":90}
{"tool":"image","path":"input/reference/example.png"}
{"tool":"verify","summary":"what was implemented and tested"}

You may put one verify at the end of an action batch after related edits. If an earlier
action in that batch fails, verify is skipped. Verify checks the build, startup and
any supplied acceptance suite. It can reuse a successful standard build when the
application and build outputs are unchanged. Failed checks return observations for repair. Keep long-lived servers
inside a test script that starts and closes them. All tools have bounded output/time.
When runtime_tools supplies a browser executable, use it with Playwright's
executablePath instead of downloading another browser. A missing Node browser
driver can be installed separately from the browser binary.
A supplied playwright_module is an existing driver for local checks; use its file URL
with import() if needed. The independent acceptance runner already owns its driver.
"""
