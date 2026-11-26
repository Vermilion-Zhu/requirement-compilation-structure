import unittest

from infrastructure.react_agent.acceptance_schedule import AcceptanceSchedule


class AcceptanceScheduleTests(unittest.TestCase):
    def make_schedule(self, count):
        return AcceptanceSchedule([
            {"selection_tag": f"@arc-case{i}", "scenario_id": f"requirements.yaml#/children/{i % 3}/scenarios/{i}"}
            for i in range(count)
        ])

    @staticmethod
    def result(tag, status, step=4, message="Error: locator.click: strict mode violation"):
        return {"selection_tag": tag, "status": status,
                "plan_failure": {"step": {"number": step, "op": "click"}},
                "errors": [{"message": message}]}

    def test_deferred_case_gives_way_then_appears_in_full_acceptance(self):
        schedule = self.make_schedule(15)
        mode, tags = schedule.choose()
        self.assertEqual((mode, tags), ("sample", ["@arc-case0", "@arc-case1", "@arc-case2"]))
        for count in range(3):
            schedule.observe(mode, {"kind": "ASSERTION_FAILURE",
                "cases": [self.result("@arc-case0", "FAILED", message=f"Error: strict mode violation {count}"),
                          self.result("@arc-case1", "PASSED"), self.result("@arc-case2", "PASSED")]})
            if count < 2:
                mode, tags = schedule.choose()
                self.assertEqual((mode, tags), ("targeted", ["@arc-case0"]))
        mode, tags = schedule.choose()
        self.assertEqual(mode, "untested")
        self.assertNotIn("@arc-case0", tags)
        schedule.observe(mode, {"kind": "ACCEPTANCE_PASSED", "cases": [self.result(tag, "PASSED") for tag in tags]})
        self.assertEqual(schedule.choose(), ("full", None))
        schedule.observe("full", {"kind": "ASSERTION_FAILURE", "cases": [self.result("@arc-case0", "FAILED")]})
        self.assertEqual(schedule.choose(), ("revisit", ["@arc-case0"]))
        schedule.observe("revisit", {"kind": "ACCEPTANCE_PASSED", "cases": [self.result("@arc-case0", "PASSED")]})
        self.assertFalse(schedule.stalled)
        self.assertEqual(schedule.choose(), ("full", None))

    def test_pass_and_step_progress_clear_same_failure_streak(self):
        schedule = self.make_schedule(3)
        tag = "@arc-case0"
        schedule.observe("full", {"kind": "ASSERTION_FAILURE", "cases": [self.result(tag, "FAILED")]})
        schedule.observe("targeted", {"kind": "CHECK_ENVIRONMENT_ERROR", "cases": [self.result(tag, "FAILED")]})
        schedule.observe("targeted", {"kind": "ASSERTION_FAILURE", "cases": [self.result(tag, "FAILED", step=5)]})
        self.assertEqual(schedule.streaks[tag][1], 1)
        schedule.observe("targeted", {"kind": "ACCEPTANCE_PASSED", "cases": [self.result(tag, "PASSED")]})
        self.assertNotIn(tag, schedule.streaks)
        self.assertEqual(schedule.choose(), ("full", None))

    def test_only_stops_after_full_and_revisit_confirm_the_deferred_failure(self):
        schedule = self.make_schedule(2)
        failure = self.result("@arc-case0", "FAILED")
        evidence = {"kind": "ASSERTION_FAILURE", "cases": [failure, self.result("@arc-case1", "PASSED")]}
        for mode in ("full", "targeted", "targeted"):
            schedule.observe(mode, evidence)
        self.assertFalse(schedule.stalled)
        self.assertEqual(schedule.choose(), ("full", None))
        schedule.observe("full", evidence)
        self.assertEqual(schedule.choose(), ("revisit", ["@arc-case0"]))
        schedule.observe("revisit", {"kind": "ASSERTION_FAILURE", "cases": [failure]})
        self.assertTrue(schedule.stalled)

    def test_interrupted_revisit_does_not_count_as_confirmation(self):
        schedule = self.make_schedule(2)
        failure = self.result("@arc-case0", "FAILED")
        evidence = {"kind": "ASSERTION_FAILURE", "cases": [failure, self.result("@arc-case1", "PASSED")]}
        for mode in ("full", "targeted", "targeted", "full"):
            schedule.observe(mode, evidence)
        schedule.observe("revisit", {"kind": "ASSERTION_FAILURE",
            "cases": [self.result("@arc-case0", "UNVERIFIED")]})
        self.assertFalse(schedule.stalled)
