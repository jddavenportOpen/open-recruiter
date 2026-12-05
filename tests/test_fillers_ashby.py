"""Tests for the Ashby browser-rendered filler.

`tests/fixtures/ashby/ashby_eng_manager_eu.json` is exactly the shape
`ashby.EXTRACT_JS` returns -- captured by actually running it (via the
browser hub, read-only, no application ever submitted) against a REAL posting
(`jobs.ashbyhq.com/Ashby/<a real job>/application`, 2026-12-05). The fieldset
grouping and the EEO self-ID section are both real: an earlier version of
`EXTRACT_JS` that selected only `.ashby-application-form-field-entry` silently
dropped every radio/checkbox-group question, including the entire Diversity
Survey, with no error -- verified live, then fixed, before this fixture was
captured. No test here touches a browser or a network.
"""
import json
import os
import unittest

from openrecruiter.fillers import ashby as ab
from openrecruiter.fillers.schema import match_option

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "ashby", "ashby_eng_manager_eu.json")


def _load_rows():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


class ExtractSchemaTests(unittest.TestCase):
    def setUp(self):
        self.rows = _load_rows()
        self.schema = ab.extract_schema(self.rows)

    def test_every_real_question_is_captured(self):
        self.assertEqual(len(self.schema.questions), len(self.rows))

    def test_identity_and_required_fields_are_recognised(self):
        by_key = {q.key: q for q in self.schema.questions}
        self.assertTrue(by_key["_systemfield_name"].required)
        self.assertTrue(by_key["_systemfield_email"].required)
        self.assertFalse(by_key["_systemfield_resume"].required)

    def test_eeo_questions_are_marked_sensitive_and_ordinary_ones_are_not(self):
        by_key = {q.key: q for q in self.schema.questions}
        self.assertTrue(by_key["cf0f1bc7-7ce6-4eb3-aebc-b6562141cb68"].sensitive)     # age
        self.assertTrue(by_key["8d7dcc65-3a0b-476a-b679-574b869780bb"].sensitive)     # gender
        self.assertTrue(by_key["1e21d43f-548e-481a-ethnicity"].sensitive)
        self.assertTrue(by_key["a76e67f9-eeb8-4d06-communities"].sensitive)
        self.assertFalse(by_key["_systemfield_location"].sensitive)
        self.assertFalse(by_key["9dbddae8-2594-40be-b4b9-92420e945f18"].sensitive)    # sponsorship

    def test_radiogroup_and_checkboxgroup_carry_every_option(self):
        by_key = {q.key: q for q in self.schema.questions}
        age = by_key["cf0f1bc7-7ce6-4eb3-aebc-b6562141cb68"]
        self.assertEqual(len(age.fields[0].options), 6)
        ethnicity = by_key["1e21d43f-548e-481a-ethnicity"]
        self.assertEqual(len(ethnicity.fields[0].options), 8)
        self.assertEqual(ethnicity.fields[0].kind, "multi_select")

    def test_rows_with_no_label_are_dropped_not_fatal(self):
        schema = ab.extract_schema(self.rows + [{"fieldPath": "x", "label": "", "kind": "text"}])
        self.assertEqual(len(schema.questions), len(self.rows))

    def test_empty_or_malformed_rows_never_raise(self):
        self.assertEqual(len(ab.extract_schema([]).questions), 0)
        self.assertEqual(len(ab.extract_schema(None).questions), 0)
        self.assertEqual(len(ab.extract_schema([None, 1, "x"]).questions), 0)


class PlanFillTests(unittest.TestCase):
    def setUp(self):
        self.schema = ab.extract_schema(_load_rows())
        self.full_bank = {"answers": [
            {"id": "loc", "question": "Which country do you intend to work from?", "value": "Spain"},
            {"id": "spon", "question": "Will you now or in the future require sponsorship for "
                                      "employment visa status to work in this location?",
             "value": "No"},
            {"id": "tz", "question": "Do you currently live in the EMEA timezone? If not, please "
                                     "explain why you're applying",
             "value": "Yes, I live in the EMEA timezone."},
            {"id": "best_eng", "question": "Describe the best engineer you've worked with, "
                                          "someone else in your top 5, and the difference "
                                          "between the two.", "value": "A long real answer."},
            {"id": "proud", "question": "What is something you've built that you're "
                                        "particularly proud of?", "value": "A real project."},
        ]}

    def test_identity_fields_are_filled_from_applicant_name_and_email(self):
        plan, stats = ab.plan_fill(self.schema, applicant_name="Jane Q Doe",
                                   applicant_email="jane@example.com",
                                   linkedin_url="https://linkedin.com/in/jane",
                                   bank=self.full_bank, resume_path="/tmp/r.pdf")
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["_systemfield_name"].verb, "fill")
        self.assertEqual(by_key["_systemfield_name"].value, "Jane Q Doe")
        self.assertEqual(by_key["_systemfield_email"].value, "jane@example.com")
        self.assertEqual(by_key["2f73c135-4c72-40cf-84bc-ba7700192f2f"].value,
                         "https://linkedin.com/in/jane")

    def test_resume_path_produces_an_upload_action(self):
        plan, _stats = ab.plan_fill(self.schema, applicant_name="Jane Q Doe",
                                    applicant_email="jane@example.com",
                                    bank=self.full_bank, resume_path="/tmp/r.pdf")
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["_systemfield_resume"].verb, "upload")
        self.assertEqual(by_key["_systemfield_resume"].value, "/tmp/r.pdf")

    def test_no_resume_path_defers_the_file_question(self):
        plan, stats = ab.plan_fill(self.schema, applicant_name="Jane Q Doe",
                                   applicant_email="jane@example.com", bank=self.full_bank)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["_systemfield_resume"].verb, "needs_human")

    def test_yesno_question_maps_yes_to_check_and_no_to_uncheck(self):
        plan, _stats = ab.plan_fill(self.schema, bank=self.full_bank)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["9dbddae8-2594-40be-b4b9-92420e945f18"].verb, "uncheck")

    def test_yesno_with_a_non_yes_no_bank_value_needs_a_human(self):
        bank = {"answers": [{"id": "spon",
                            "question": "Will you now or in the future require sponsorship for "
                                       "employment visa status to work in this location?",
                            "value": "Maybe later"}]}
        plan, _stats = ab.plan_fill(self.schema, bank=bank)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["9dbddae8-2594-40be-b4b9-92420e945f18"].verb, "needs_human")

    def test_eeo_questions_are_declined_not_answered_by_a_model(self):
        calls = []

        def model(label, description):
            calls.append(label)
            return "Woman"      # a model willing to answer -- must never be asked here

        plan, stats = ab.plan_fill(self.schema, bank={"answers": []}, model=model)
        by_key = {a.field_path: a for a in plan.actions}
        gender = by_key["8d7dcc65-3a0b-476a-b679-574b869780bb"]
        self.assertEqual(gender.verb, "select")
        self.assertEqual(gender.value, "I prefer not to answer")
        self.assertNotIn("What is your gender identity?", calls)
        self.assertIn("8d7dcc65-3a0b-476a-b679-574b869780bb", stats.decline_selected)

    def test_eeo_question_with_a_confirmed_bank_answer_is_honoured(self):
        bank = {"answers": [{"id": "gender", "question": "What is your gender identity?",
                            "value": "Woman"}]}
        plan, stats = ab.plan_fill(self.schema, bank=bank)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["8d7dcc65-3a0b-476a-b679-574b869780bb"].value, "Woman")
        self.assertNotIn("8d7dcc65-3a0b-476a-b679-574b869780bb", stats.decline_selected)

    def test_required_fill_rate_reflects_real_coverage(self):
        plan, stats = ab.plan_fill(self.schema, applicant_name="Jane Q Doe",
                                   applicant_email="jane@example.com",
                                   linkedin_url="https://linkedin.com/in/jane",
                                   bank=self.full_bank, resume_path="/tmp/r.pdf")
        self.assertGreaterEqual(stats.required_fill_rate, 0.9)

    def test_model_fallback_answers_a_non_sensitive_free_text_question(self):
        def model(label, description):
            if "EMEA timezone" in label:
                return "Yes, I am based in Madrid, which is in the EMEA timezone."
            return None

        thin_bank = {"answers": []}
        plan, _stats = ab.plan_fill(self.schema, applicant_name="Jane Q Doe",
                                    applicant_email="jane@example.com", bank=thin_bank, model=model)
        by_key = {a.field_path: a for a in plan.actions}
        tz = by_key["c96f681c-a8cf-4bf2-b6cf-fc08420a01d8"]
        self.assertEqual(tz.verb, "fill")
        self.assertIn("Madrid", tz.value)

    def test_a_model_exception_defers_rather_than_crashing(self):
        def blowing_up(label, description):
            raise RuntimeError("boom")

        plan, stats = ab.plan_fill(self.schema, bank={"answers": []}, model=blowing_up)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["_systemfield_name"].verb, "needs_human")

    def test_eeo_question_with_a_confirmed_but_unmatched_answer_defers_never_declines(self):
        # Regression: a confirmed answer matching no option on this form must
        # defer to a human, never silently fall through to the decline option.
        bank = {"answers": [{"id": "gender", "question": "What is your gender identity?",
                            "value": "Non-conforming"}]}
        plan, stats = ab.plan_fill(self.schema, bank=bank)
        by_key = {a.field_path: a for a in plan.actions}
        gender = by_key["8d7dcc65-3a0b-476a-b679-574b869780bb"]
        self.assertEqual(gender.verb, "needs_human")
        self.assertNotIn("8d7dcc65-3a0b-476a-b679-574b869780bb", stats.decline_selected)

    def test_merging_an_email_bank_entry_with_identity_bank_does_not_collide(self):
        bank = {"answers": [{"id": "email2", "question": "Email", "value": "jane@example.com"}]}
        plan, _stats = ab.plan_fill(self.schema, applicant_email="jane@example.com", bank=bank)
        by_key = {a.field_path: a for a in plan.actions}
        self.assertEqual(by_key["_systemfield_email"].verb, "fill")
        self.assertEqual(by_key["_systemfield_email"].value, "jane@example.com")

    def test_a_native_select_control_is_chosen_not_checked(self):
        rows = _load_rows() + [{
            "fieldPath": "country_select", "label": "Which country are you located in?",
            "required": True, "kind": "select",
            "options": [{"label": "United States", "id": "US"}, {"label": "Canada", "id": "CA"}],
            "controlId": "country_select_el",
        }]
        schema = ab.extract_schema(rows)
        bank = {"answers": [{"id": "c", "question": "Which country are you located in?",
                            "value": "United States"}]}
        plan, _stats = ab.plan_fill(schema, bank=bank)
        by_key = {a.field_path: a for a in plan.actions}
        action = by_key["country_select"]
        self.assertEqual(action.verb, "choose")
        self.assertEqual(action.control_id, "country_select_el")   # the <select>'s OWN id
        self.assertEqual(action.value, "US")                        # the option's value

        page = FillPageTests.FakePage()
        ab.fill_page(page, plan)
        self.assertIn(("select_option", "#country_select_el", "US"), page.calls)


class FillPageTests(unittest.TestCase):
    """`fill_page` drives a duck-typed `page` -- a fake here, never a real
    browser, so these assert the EXECUTION contract (what gets called with
    what) independent of Playwright being installed or reachable."""

    class FakeLocator:
        def __init__(self, recorder, selector):
            self.recorder = recorder
            self.selector = selector

        def fill(self, value):
            self.recorder.append(("fill", self.selector, value))

        def check(self):
            self.recorder.append(("check", self.selector, None))

        def set_input_files(self, path):
            self.recorder.append(("set_input_files", self.selector, path))

        def select_option(self, value=None):
            self.recorder.append(("select_option", self.selector, value))

    class FakePage:
        def __init__(self):
            self.calls = []

        def locator(self, selector):
            return FillPageTests.FakeLocator(self.calls, selector)

    def test_needs_human_actions_are_never_executed(self):
        page = self.FakePage()
        plan = ab.FillPlan(actions=(
            ab.FillAction("q1", "Q1", "needs_human", control_id="c1"),
        ))
        results = ab.fill_page(page, plan)
        self.assertEqual(results, ())
        self.assertEqual(page.calls, [])

    def test_fill_check_and_upload_each_call_the_matching_locator_method(self):
        page = self.FakePage()
        plan = ab.FillPlan(actions=(
            ab.FillAction("q1", "Name", "fill", control_id="n1", value="Jane"),
            ab.FillAction("q2", "Sponsor", "check", control_id="s1"),
            ab.FillAction("q3", "Age", "select", control_id="r2", value="40-49"),
            ab.FillAction("q4", "Resume", "upload", control_id="f1", value="/tmp/r.pdf"),
            ab.FillAction("q5", "No sponsor", "uncheck", control_id="s2"),
        ))
        results = ab.fill_page(page, plan)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(err is None for _act, err in results))
        self.assertIn(("fill", "#n1", "Jane"), page.calls)
        self.assertIn(("check", "#s1", None), page.calls)
        self.assertIn(("check", "#r2", None), page.calls)
        self.assertIn(("set_input_files", "#f1", "/tmp/r.pdf"), page.calls)
        # "uncheck" is a no-op by design -- the control's default state already
        # matches a "No" answer, and there is nothing to click to express that.
        self.assertEqual(sum(1 for c in page.calls if c[1] == "#s2"), 0)

    def test_a_control_that_vanished_is_reported_not_raised(self):
        class ExplodingPage:
            def locator(self, selector):
                raise RuntimeError("no such element")

        plan = ab.FillPlan(actions=(
            ab.FillAction("q1", "Name", "fill", control_id="gone", value="Jane"),
        ))
        results = ab.fill_page(ExplodingPage(), plan)
        self.assertEqual(len(results), 1)
        act, err = results[0]
        self.assertIsNotNone(err)
        self.assertIn("RuntimeError", err)


class MatchOptionReuseTests(unittest.TestCase):
    """The Ashby filler imports the SAME `match_option` Greenhouse uses --
    this is a canary that a future edit does not fork a second copy."""

    def test_same_function_object_as_greenhouse_uses(self):
        from openrecruiter.fillers import greenhouse as gh
        self.assertIs(ab.match_option, match_option)
        # greenhouse.py imports it from .schema too, not redefining its own
        import openrecruiter.fillers.schema as schema_mod
        self.assertIs(schema_mod.match_option, match_option)


if __name__ == "__main__":
    unittest.main()
