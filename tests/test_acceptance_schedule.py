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
        step = {"target": {"one_of_roles": ["button", "link"], "name": "Class"}}
        self.assertEqual(schedule.repair_guards("payment", step, passed, declarations), passed[:2])
        declarations[0]["role"] = "link"
        self.assertEqual(schedule.repair_guards("payment", step, passed, declarations), ["owner", "login"])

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

    def test_interrupted_full_resumes_unseen_until_clean_window_then_rechecks_prior_passes(self):
        schedule = self.make_schedule(40)
        tags = list(schedule.cases)
        def observe(mode, selected, failed=None, retain=True):
            schedule.observe({"kind": "ASSERTION_FAILURE" if failed else "ACCEPTANCE_PASSED",
                              "cases": [{"selection_tag": tag, "status": "FAILED" if tag == failed else "PASSED"}
                                        for tag in selected]}, mode=mode, retain=retain)
        observe("full", tags[:12], tags[11])
        observe("targeted", [tags[11]])
        self.assertEqual(schedule.choose(), ("full", None))
        observe("full", tags[:15], tags[14])
        self.assertEqual(schedule.choose(), ("targeted", [tags[14]]))
        observe("targeted", [tags[14]])
        self.assertEqual(schedule.choose(), ("untested", tags[15:27]))
        observe("untested", tags[15:17], tags[16])
        observe("targeted", [tags[16]])
        observe("untested", tags[17:29], retain=False)
        self.assertEqual(schedule.choose(), ("untested", tags[17:29]))
        observe("untested", tags[17:29])
        self.assertEqual(schedule.choose(), ("full", None))
        observe("full", tags[:2], tags[1])
        self.assertEqual(schedule.choose(), ("targeted", [tags[1]]))
        observe("targeted", [tags[1]])
        self.assertEqual(schedule.choose(), ("full", None))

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

    def test_consecutive_rollbacks_defer_at_four_and_reset_on_progress(self):
        schedule = self.make_schedule(2)
        tag = "@arc-case0"
        self.observe(schedule, tag)
        for _ in range(3):
            schedule.begin_repair()
            schedule.record_trial(tag, "rolled_back")
        self.assertFalse(schedule.exhausted(tag))
        schedule.begin_repair()
        schedule.record_trial(tag, "progress")
        self.assertFalse(schedule.exhausted(tag))
        self.assertEqual(schedule.history[tag]["consecutive_rollbacks"], 0)
        self.observe(schedule, tag, status="PASSED", kind="ACCEPTANCE_PASSED")

        other = "@arc-case1"
        self.observe(schedule, other)
        for _ in range(4):
            schedule.begin_repair()
            schedule.record_trial(other, "rolled_back")
        self.assertTrue(schedule.exhausted(other))
        self.assertEqual(schedule.deferred(), [other])
