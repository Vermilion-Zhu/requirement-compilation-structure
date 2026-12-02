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
