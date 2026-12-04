import unittest

from infrastructure.react_agent.acceptance_schedule import AcceptanceSchedule


class AcceptanceScheduleTests(unittest.TestCase):
    def make_schedule(self, count):
        return AcceptanceSchedule([
            {"selection_tag": f"@arc-case{i}", "title": f"Case {i}",
             "scenario_id": f"requirements.yaml#/children/{i % 3}/scenarios/{i}"}
            for i in range(count)
        ])

    def observe(self, schedule, tag, status="FAILED", step=4, kind="ASSERTION_FAILURE"):
        schedule.observe({"kind": kind, "cases": [{"selection_tag": tag, "status": status,
                          "plan_failure": {"step": {"number": step, "op": "click"}}}]})

    def test_failed_control_owner_is_guarded_within_the_existing_two_slots(self):
        cases = [{"selection_tag": name, "requirement_id": name, "scenario_id": f"spec#/children/0/{name}"}
                 for name in ["login", "landing", "owner", "payment", "other"]]
        schedule = AcceptanceSchedule(cases)
        declarations = [{"id": "c1", "requirement_id": "owner", "role": "combobox", "label": "Class"}]
        passed = ["login", "landing", "owner"]
        step = {"target": {"role": "combobox", "name": "Class"}}
        self.assertEqual(schedule.repair_guards("payment", step, passed, declarations), ["owner", "login"])
        self.assertEqual(schedule.repair_guards("payment", {}, passed, declarations), ["login", "landing"])
        self.assertEqual(schedule.repair_guards("payment", step, passed[:2], declarations), passed[:2])

    def test_impact_guard_prefers_cases_checking_the_touched_declaration(self):
        schedule = AcceptanceSchedule([
            {"selection_tag": key, "requirement_id": owner, "ui_checks": checks}
            for key, owner, checks in [
                ("target", "repair", ["own"]), ("fallback", "summary", []),
                ("preferred", "summary", ["panel"]), ("later", "summary", ["panel"]),
                ("template", "template-owner", ["item"]),
            ]
        ])
        declarations = [
            {"id": "own", "requirement_id": "repair", "label": "Editor"},
            {"id": "panel", "requirement_id": "summary", "label": "Summary", "default_accessible_name": "Overview",
             "resolved_accessible_name": "Activity"},
            {"id": "item", "requirement_id": "template-owner", "label": "Item {name}", "template": True},
        ]
        passed = ["target", "template", "fallback", "preferred", "later"]
        for panel_name in ("Summary", "Overview", "Activity"):
            with self.subTest(panel_name=panel_name):
                touched = {"Editor", "Item {name}", panel_name}
                self.assertEqual(schedule.impact_guard("target", touched, passed, declarations), "preferred")
                self.assertEqual(schedule.impact_guard("target", touched, passed[:3], declarations), "fallback")
        self.assertIsNone(schedule.impact_guard("target", {"Editor", "Item {name}"}, passed, declarations))

        declarations.extend({"id": f"shared-{i}", "requirement_id": f"owner-{i}", "label": "Summary"}
                            for i in range(3))
        self.assertEqual(schedule.impact_guard("target", {"Summary"}, passed, declarations[:-1]), "preferred")
        self.assertIsNone(schedule.impact_guard("target", {"Summary"}, passed, declarations))

    def test_case_budget_survives_changes_in_the_failing_step(self):
        schedule = self.make_schedule(15)
        tag = "@arc-case0"
        self.assertEqual(schedule.choose(), ("sample", ["@arc-case0", "@arc-case1", "@arc-case2"]))
        self.observe(schedule, tag)
        for index in range(schedule.repair_limit):
            self.assertEqual(schedule.choose(), ("targeted", [tag]))
            self.assertEqual(schedule.begin_repair()["round"], index + 1)
            self.observe(schedule, tag, step=4 + index % 2)
        self.assertEqual(schedule.history[tag]["failed_checks"], schedule.repair_limit + 1)
        self.assertEqual(schedule.deferred(), [tag])
        self.assertIsNone(schedule.begin_repair())
        mode, tags = schedule.choose()
        self.assertEqual(mode, "untested")
        self.assertNotIn(tag, tags)

    def test_full_failure_does_not_reopen_exhausted_case_but_other_failures_still_qualify(self):
        schedule = self.make_schedule(2)
        exhausted, other = "@arc-case0", "@arc-case1"
        self.observe(schedule, exhausted)
        for _ in range(schedule.repair_limit):
            schedule.begin_repair()
        self.observe(schedule, other, status="PASSED", kind="ACCEPTANCE_PASSED")
        self.assertEqual(schedule.choose(), ("full", None))
        self.observe(schedule, exhausted)
        self.assertIsNone(schedule.begin_repair())
        self.observe(schedule, other)
        self.assertEqual(schedule.choose(), ("targeted", [other]))
        self.assertEqual(schedule.begin_repair()["round"], 1)

    def test_a_pass_clears_active_failure_without_refunding_rounds(self):
        schedule = self.make_schedule(1)
        tag = "@arc-case0"
        self.observe(schedule, tag)
        schedule.begin_repair()
        self.observe(schedule, tag, status="PASSED", kind="ACCEPTANCE_PASSED")
        self.assertEqual(schedule.choose(), ("full", None))
        self.assertEqual(schedule.history[tag]["last_status"], "PASSED")
        self.observe(schedule, tag, step=13)
        self.assertEqual(schedule.begin_repair()["round"], 2)
        self.assertEqual(schedule.history[tag]["failed_checks"], 2)

    def test_infra_errors_and_skipped_cases_do_not_record_failures(self):
        schedule = self.make_schedule(1)
        tag = "@arc-case0"
        self.observe(schedule, tag, kind="CHECK_ENVIRONMENT_ERROR")
        self.observe(schedule, tag, status="UNVERIFIED")
        self.assertEqual(schedule.history, {})
        self.assertEqual(schedule.seen, set())
        self.assertIsNone(schedule.begin_repair())

    def test_shared_prerequisite_failure_takes_priority_and_rotates_after_two_stalled_rounds(self):
        schedule = self.make_schedule(3)
        downstream, prereq, sibling = "@arc-case0", "@arc-case1", "@arc-case2"
        schedule.observe({"kind": "ASSERTION_FAILURE", "cases": [
            {"selection_tag": downstream, "status": "FAILED",
             "plan_failure": {"step": {"number": 9, "op": "expect"}}, "errors": [{"message": "Missing summary"}]},
            {"selection_tag": prereq, "status": "FAILED",
             "plan_failure": {"step": {"number": 2, "op": "click"}}, "errors": [{"message": "Ambiguous sign-in"}]},
            {"selection_tag": sibling, "status": "PASSED"},
        ]})
        self.assertEqual(schedule.active(), [prereq, downstream])
        self.assertEqual(schedule.begin_repair()["selection_tag"], prereq)
        schedule.observe({"kind": "ASSERTION_FAILURE", "cases": [
            {"selection_tag": prereq, "status": "FAILED",
             "plan_failure": {"step": {"number": 2, "op": "click"}}, "errors": [{"message": "Ambiguous sign-in"}]},
        ]})
        self.assertEqual(schedule.active()[0], prereq)
        self.assertEqual(schedule.begin_repair()["selection_tag"], prereq)
        schedule.observe({"kind": "ASSERTION_FAILURE", "cases": [
            {"selection_tag": prereq, "status": "FAILED",
             "plan_failure": {"step": {"number": 2, "op": "click"}}, "errors": [{"message": "Ambiguous sign-in"}]},
        ]}, retain=False)
        self.assertEqual(schedule.active(), [downstream, prereq])
        self.assertEqual(schedule.begin_repair()["selection_tag"], downstream)
        schedule.observe({"kind": "ASSERTION_FAILURE", "cases": [
            {"selection_tag": downstream, "status": "FAILED",
             "plan_failure": {"step": {"number": 11, "op": "expect"}}, "errors": [{"message": "Later step"}]},
        ]})
        self.assertEqual(schedule.history[downstream]["stalled_rounds"], 0)
        self.assertEqual(schedule.active()[0], downstream)
        self.assertEqual(schedule.begin_repair()["selection_tag"], downstream)
        schedule.observe({"kind": "ACCEPTANCE_PASSED", "cases": [{"selection_tag": downstream, "status": "PASSED"}]})
        self.assertEqual(schedule.active(), [prereq])
        self.assertEqual(schedule.begin_repair()["round"], 3)
