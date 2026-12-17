import copy
import json
import unittest

from history_core.continuity_state import validate_plan, plan_view, unresolved
from history_core.task_anchor import seal, amend, validate


class ContinuityStateTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"task_id": "continuity", "goal": "Fix the editable asset",
                     "source": {"ref": "user:1", "quote": "Fix the asset; keep the reference unchanged"},
                     "constraints": ["Keep the reference unchanged"],
                     "allowed_write_scope": ["assets"],
                     "criteria": {"motion": "The selected motion passes", "visual": "Reference stays unchanged"}}
        self.anchor = seal(self.spec)
        self.plan = {
            "anchor_digest": self.anchor["digest"],
            "next_action": {"criterion_ids": ["motion"], "action": "Repair the motion",
                            "write_paths": ["assets/scene.blend"]},
            "files": ["assets/scene.blend", "assets/reference.png", "checks/smoke.py"],
            "protected_files": ["assets/reference.png"], "check_files": ["checks/smoke.py"],
            "environment": {"blender": "4.5.15"},
            "checks": [{"id": "health", "phase": "startup", "argv": ["python3", "checks/smoke.py"],
                        "criterion_ids": ["motion"]},
                       {"id": "motion", "phase": "finish", "argv": ["python3", "checks/smoke.py", "--motion"],
                        "criterion_ids": ["motion", "visual"]}],
        }

    def question(self, **overrides):
        return {"id": "U-1", "text": "Does the motion pass?", "criterion_ids": ["motion"],
                "blocking_on": "finish", "check_ids": ["motion"], **overrides}

    def constraint(self, identity="C-1", **overrides):
        return {"id": identity, "scope": "task", "applies_when": "Using the selected asset",
                "rationale": "Preserve the approved reference", "source": {"ref": "user:1", "quote": "keep the reference unchanged"},
                "status": "active", "superseded_by": None, **overrides}

    def test_defaults_are_detached_and_do_not_change_v1_anchor(self):
        before_anchor = json.dumps(self.anchor, sort_keys=True)
        before_plan = copy.deepcopy(self.plan)
        result = validate_plan(self.anchor, self.plan)
        self.assertEqual(result["unverified"], [])
        self.assertEqual(result["decisions"], [])
        self.assertEqual(result["constraints"], [])
        self.assertEqual(result["checks"][0]["timeout"], 30)
        self.assertEqual(result["checks"][0]["expected_exit"], 0)
        self.assertEqual(self.plan, before_plan)
        self.assertEqual(json.dumps(self.anchor, sort_keys=True), before_anchor)
        self.assertEqual(validate(self.anchor), self.anchor)
        result["next_action"]["write_paths"].append("assets/another.blend")
        result["checks"][0]["argv"].append("--extra")
        self.assertEqual(self.plan, before_plan)

    def test_explicit_amendment_makes_old_plan_stale(self):
        updated = amend(self.anchor, {"previous_digest": self.anchor["digest"],
                                     "correction": {"ref": "user:2", "quote": "Also repair the face"},
                                     "task": {**self.spec, "goal": "Fix the editable asset and face"}})
        with self.assertRaisesRegex(ValueError, "stale_or_wrong_anchor"):
            validate_plan(updated, self.plan)

    def test_plan_cannot_create_second_goal_or_criteria(self):
        for key, value in (("goal", "Rebuild everything"), ("criteria", {"new": "Anything passes"}),
                           ("allowed_write_scope", ["."]), ("unexpected", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, key: value})
        changed = copy.deepcopy(self.plan)
        changed["next_action"]["goal"] = "Different task"
        with self.assertRaises(ValueError):
            validate_plan(self.anchor, changed)

    def test_next_action_reuses_scope_and_criterion_gates(self):
        for action in ({"criterion_ids": ["missing"]}, {"write_paths": ["checks/smoke.py"]},
                       {"write_paths": ["assets/other.blend"]}, {"write_paths": ["assets/reference.png"]}):
            changed = copy.deepcopy(self.plan)
            changed["next_action"].update(action)
            with self.subTest(action=action), self.assertRaises(ValueError):
                validate_plan(self.anchor, changed)

    def test_files_are_exact_canonical_and_subsets(self):
        for path in ("../secret", "/tmp/secret", "assets//scene.blend", "assets/./scene.blend", "assets\\scene.blend"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "files": self.plan["files"] + [path]})
        for field in ("protected_files", "check_files"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, field: ["not/selected"]})
        with self.assertRaises(ValueError):
            validate_plan(self.anchor, {**self.plan, "files": self.plan["files"] * 2})
        with self.assertRaises(ValueError):
            validate_plan(self.anchor, {**self.plan, "files": [f"assets/{i}" for i in range(513)]})

    def test_files_cannot_be_empty_or_include_git_metadata(self):
        empty = {**self.plan, "files": [], "protected_files": [], "check_files": [],
                 "next_action": {**self.plan["next_action"], "write_paths": []}}
        with self.assertRaisesRegex(ValueError, "at least one"):
            validate_plan(self.anchor, empty)
        for path in (".git", ".git/config", "assets/.git/index", "assets/.GIT/config"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "outside .git"):
                validate_plan(self.anchor, {**self.plan, "files": self.plan["files"] + [path]})

    def test_check_script_cannot_be_edited_even_inside_anchor_scope(self):
        changed = copy.deepcopy(self.plan)
        changed["files"].append("assets/smoke.py")
        changed["check_files"] = ["assets/smoke.py"]
        changed["next_action"]["write_paths"] = ["assets/smoke.py"]
        with self.assertRaisesRegex(ValueError, "cannot write check_files"):
            validate_plan(self.anchor, changed)

    def test_checks_need_both_phases_and_unique_ids(self):
        for selected in ([], self.plan["checks"][:1], self.plan["checks"][1:]):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "checks": selected})
        both = {**self.plan["checks"][0], "phase": "both"}
        self.assertEqual(len(validate_plan(self.anchor, {**self.plan, "checks": [both]})["checks"]), 1)
        with self.assertRaises(ValueError):
            validate_plan(self.anchor, {**self.plan, "checks": [both, both]})

    def test_check_commands_and_timeouts_are_bounded(self):
        cases = [{"argv": []}, {"argv": "python3 script.py"}, {"argv": ["python3", 5]},
                 {"argv": [""]}, {"argv": ["x"] * 129}, {"timeout": 0}, {"timeout": 121},
                 {"timeout": True}, {"timeout": float("nan")}, {"timeout": "30"}, {"timeout": 10 ** 309},
                 {"expected_exit": True}, {"phase": "always"}, {"criterion_ids": ["missing"]},
                 {"shell": True}]
        for update in cases:
            changed = copy.deepcopy(self.plan)
            changed["checks"][0].update(update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate_plan(self.anchor, changed)

    def test_startup_expected_failure_is_allowed_but_finish_requires_zero(self):
        changed = copy.deepcopy(self.plan)
        changed["checks"][0]["expected_exit"] = 1
        self.assertEqual(validate_plan(self.anchor, changed)["checks"][0]["expected_exit"], 1)
        for phase in ("finish", "both"):
            changed["checks"][0]["phase"] = phase
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, "exit 0"):
                validate_plan(self.anchor, changed)

    def test_unverified_missing_checks_never_pass_vacuously(self):
        self.plan["unverified"] = [self.question(check_ids=[])]
        plan = validate_plan(self.anchor, self.plan)
        result = unresolved(plan, {"motion": {"status": "pass"}}, "finish")
        self.assertEqual(result["blockers"], ["U-1"])
        self.assertEqual(result["items"][0]["check_statuses"], {})

    def test_all_linked_checks_must_pass_before_question_closes(self):
        self.plan["unverified"] = [self.question(check_ids=["health", "motion"])]
        plan = validate_plan(self.anchor, self.plan)
        for status in (None, "unknown", "fail", "blocked", "stale", "unrecognized", []):
            results = {"health": "pass", "motion": {"status": status}}
            with self.subTest(status=status):
                self.assertEqual(unresolved(plan, results, "finish")["blockers"], ["U-1"])
        self.assertEqual(unresolved(plan, {"health": "pass", "motion": {"status": "pass"}}, "finish"),
                         {"items": [], "blockers": []})

    def test_phase_unrelated_and_nonblocking_items_remain_visible(self):
        self.plan["unverified"] = [self.question(), self.question(id="U-2", blocking_on="none"),
                                    self.question(id="U-3", blocking_on="startup"),
                                    self.question(id="U-4", blocking_on="both")]
        plan = validate_plan(self.anchor, self.plan)
        result = unresolved(plan, {}, "startup")
        self.assertEqual(result["blockers"], ["U-3", "U-4"])
        self.assertEqual([row["id"] for row in result["items"]], ["U-1", "U-2", "U-3", "U-4"])
        self.assertEqual(unresolved(plan, {}, "finish")["blockers"], ["U-1", "U-4"])
        with self.assertRaises(ValueError):
            unresolved(plan, {}, "both")

    def test_unverified_references_and_fields_are_checked(self):
        cases = [self.question(check_ids=["missing"]), self.question(criterion_ids=["missing"]),
                 self.question(blocking_on="always"), self.question(check_ids=["motion", "motion"]),
                 {**self.question(), "status": "pass"}]
        for item in cases:
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "unverified": [item]})

    def test_decisions_preserve_source_and_reason_without_replacing_anchor(self):
        decision = {"id": "D-1", "decision": "Keep the camera", "rationale": "Preserve the approved framing",
                    "source": {"ref": "user:1", "quote": "Keep the reference unchanged"}}
        plan = validate_plan(self.anchor, {**self.plan, "decisions": [decision]})
        self.assertEqual(plan["decisions"], [decision])
        self.assertEqual(self.anchor["task"]["constraints"], ["Keep the reference unchanged"])
        for broken in ({**decision, "rationale": ""}, {**decision, "source": {"ref": "user:1"}},
                       {**decision, "authority": True}):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "decisions": [broken]})

    def test_constraint_lifecycle_is_explanatory_and_chains_are_validated(self):
        previous = self.constraint(status="superseded", superseded_by="C-2")
        current = self.constraint("C-2", scope="project", status="needs_revalidation")
        plan = validate_plan(self.anchor, {**self.plan, "constraints": [previous, current]})
        self.assertEqual(plan["constraints"][0]["superseded_by"], "C-2")
        self.assertEqual(self.anchor["task"]["constraints"], ["Keep the reference unchanged"])
        invalid = [[previous], [previous, previous],
                   [self.constraint(status="superseded", superseded_by="C-1")],
                   [previous, self.constraint("C-2", status="superseded", superseded_by="C-1")],
                   [self.constraint(status="superseded")],
                   [self.constraint(superseded_by="C-2"), current],
                   [self.constraint(scope="host")], [self.constraint(status="expired")]]
        for records in invalid:
            with self.subTest(records=records), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "constraints": records})

    def test_environment_requires_bounded_string_mapping(self):
        for environment in ([], {"blender": 4.5}, {"blender": ""}, {"x": "v" * 4001},
                            {str(index): "x" for index in range(65)}):
            with self.subTest(environment=environment), self.assertRaises(ValueError):
                validate_plan(self.anchor, {**self.plan, "environment": environment})

    def test_view_reports_omissions_and_does_not_claim_authority(self):
        self.plan["unverified"] = [self.question(id=f"U-{i}", text="x" * 500) for i in range(8)]
        view = plan_view(self.anchor, self.plan)
        self.assertEqual(view["omitted_counts"]["unverified"], 2)
        self.assertTrue(view["text_shortened"])
        self.assertEqual(view["file_counts"]["files"], 3)
        self.assertIn("cannot relax", view["authority"])
        self.assertIn("not recorded", view["next"])
        self.assertNotIn("argv", json.dumps(view))


if __name__ == "__main__":
    unittest.main()
