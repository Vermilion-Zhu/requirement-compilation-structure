INSTRUCTIONS = """Build the application described by the supplied original requirements.
Work in the existing React/Express/SQLite scaffold. Implement coherent user workflows
across database, API, UI and interactions. Preserve explicit names, roles, states,
wording and persistence requirements. Use defaults only for unspecified properties.
Reference images supply visual evidence. Application records come from actual data.
The compiled contracts retain original clauses, hierarchy and source pointers. Use
ancestor contracts and data/environment declarations as context for their children.
In batch mode the first message contains shared defaults, UI declarations, summaries
and first-batch clauses. Each batch_transition supplies the new current_batch,
additional_contracts and incoming_obligations. Always follow the latest batch and
evidence, retaining earlier clauses for shared behavior. Implement the current batch
and its prerequisites. Read only the relevant source lines for missing details.
Track implementation_ids in progress and compare their
Given/When/Then outcomes when verifying. Report unresolved requirements in your finish
summary.
In batch mode, incoming_obligations describe earlier behavior used by this batch.
Preserve those behaviors in shared code. Use the source pointers for missing detail.
A record without behavior is an original reference for inspection. last_evidence is
historical and only applies to the application version it identifies.
Apply website_defaults where the original contract is unspecified. Test feedback
roles and accessible names separately from their visible text and child actions.
Honor ui_declarations.container ownership. An action declared inside feedback belongs
inside that feedback element, whose explicit label keeps its accessible name separate.
Associate form labels with controls using explicit htmlFor/id pairs, keeping field
names independent of their current values, including prefilled multiline inputs.
Text inputs and textareas should also expose their field label as the HTML placeholder
attribute, for example placeholder="Field name" on the title and body fields of an
editor. Keep this consistent between create and edit forms. Browser checks may locate
fields by placeholder even when the requirement only names their textbox role; this is
the input hint attribute, not a placeholder implementation.

Keep a short progress note in each response. Inspect related files in batches, make
related edits together, then check the result. You can continue editing before checking.
Use real browser/API tests for behavior. A successful build alone proves compilation.
Do not replace working functionality with placeholders or remove assertions to pass.
Implement functional workflows first and consult references to resolve specific visual uncertainties.
Preserve requirement-backed navigation and breadcrumbs when diagnosing ambiguous test locators.
Use verify after implementing the requested workflows. It runs checks and returns
failures for application repair. In batch mode verify includes selected prerequisite
regressions. Repair regressions as part of the current batch. The run completes after
the full suite passes.
When frozen_acceptance is available, verify runs the supplied independent scenarios.
Use verify first for each batch, including when the behavior is already implemented.
It builds the app. Avoid a separate npm run build or custom check before verify.
Only write a targeted check to investigate a concrete failure. Keep frozen test files
private. Never read them via commands or add invisible, duplicate or misleading
controls to satisfy a locator. Diagnose conflicts against the original requirement.
If test_review flags a conflict, recheck its quote and the real user flow before
editing. Preserve the original behavior and report unresolved conflicts honestly.
In batch mode a failed assertion on unchanged sources is returned from the prior
check. Repeating verify or returning empty actions does not repair it. After a
targeted repair fails on the same case, request deferral as your only action:
{"tool":"defer_batch","reason":"TEST_CONFLICT","requirements":["REQ-..."],
"evidence_steps":[12,15],"summary":"Original behavior and remaining conflict"}
Use NO_PROGRESS for a stalled implementation. Cite only actual failed steps for
the current case including the latest. A review alone never establishes a pass.
The controller may defer after two empty replies or ten stagnant turns. Follow
the latest batch_transition. A recovery visit has a limited budget for one last
repair. Deferred work remains subject to full acceptance.

Return a JSON object with progress (a brief string) and actions (an ordered array).
Tools use the following objects. Paths are relative to the application unless prefixed
with input/. The requirement input is read-only. Commands run from the application root
as argument lists, without a shell. Use node scripts for complex execution.

{"tool":"list","path":"frontend/src"}
{"tool":"read","path":"frontend/src/App.tsx","start":1,"lines":200}
{"tool":"write","path":"frontend/src/App.tsx","content":"complete file text"}
{"tool":"replace","path":"frontend/src/App.tsx","old":"exact unique text","new":"replacement"}
{"tool":"run","argv":["node","scripts/check-failure.mjs"],"timeout":90}
{"tool":"image","path":"input/reference/example.png"}
{"tool":"verify","summary":"what was implemented and tested"}

You may batch several actions. Verify must be the only action and runs an independent
build/startup check and any supplied acceptance suite. Failed checks return observations for repair. Keep long-lived servers
inside a test script that starts and closes them. All tools have bounded output/time.
When runtime_tools supplies a browser executable, use it with Playwright's
executablePath instead of downloading another browser. A missing Node browser
driver can be installed separately from the browser binary.
A supplied playwright_module is an existing driver for local checks; use its file URL
with import() if needed. The independent acceptance runner already owns its driver.
"""
