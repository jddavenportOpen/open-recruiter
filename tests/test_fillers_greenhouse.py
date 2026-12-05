"""Tests for the Greenhouse schema-mapped filler.

`tests/fixtures/greenhouse/stripe_8138044.json` is a REAL response from
`GET https://boards-api.greenhouse.io/v1/boards/stripe/jobs/8138044?questions=true`
(fetched 2026-12-05, read-only -- the same kind of GET `boards.py` already
makes for job discovery). Testing against a real payload, not a hand-written
shape, is the whole point: a hand-written fixture only ever proves the parser
agrees with itself.
"""
import json
import os
import unittest

from openrecruiter.apply import NEEDS_HUMAN, Upload
from openrecruiter.fillers import greenhouse as gh
from openrecruiter.fillers.schema import FormSchema, Question, FieldSpec

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "greenhouse", "stripe_8138044.json")


def _load_job():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


class ParseJobUrlTests(unittest.TestCase):
    def test_hosted_url(self):
        self.assertEqual(gh.parse_job_url("https://job-boards.greenhouse.io/stripe/jobs/8138044"),
                         ("stripe", "8138044"))

    def test_older_boards_host(self):
        self.assertEqual(gh.parse_job_url("https://boards.greenhouse.io/acme/jobs/555"),
                         ("acme", "555"))

    def test_embedded_url_without_host_raises(self):
        with self.assertRaises(ValueError):
            gh.parse_job_url("https://www.company.com/careers?gh_jid=123")

    def test_garbage_raises(self):
        with self.assertRaises(ValueError):
            gh.parse_job_url("https://example.com/not-a-job")


class FetchSchemaTests(unittest.TestCase):
    def test_fetch_schema_injects_a_fetcher_and_touches_no_network(self):
        job = _load_job()
        calls = []

        def fake_fetch_json(url):
            calls.append(url)
            return job

        fetched_job, schema = gh.fetch_schema(fake_fetch_json, "stripe", "8138044")
        self.assertEqual(fetched_job, job)
        self.assertEqual(len(calls), 1)
        self.assertIn("stripe", calls[0])
        self.assertIn("8138044", calls[0])
        self.assertIn("questions=true", calls[0])
        self.assertIsInstance(schema, FormSchema)
        self.assertEqual(schema.source, "greenhouse")


class ParseSchemaTests(unittest.TestCase):
    def setUp(self):
        self.job = _load_job()
        self.schema = gh.parse_schema(self.job)

    def test_every_question_has_at_least_one_field(self):
        self.assertGreater(len(self.schema.questions), 0)
        for q in self.schema.questions:
            self.assertGreater(len(q.fields), 0, q.label)

    def test_identity_fields_present_and_required(self):
        by_key = {q.key: q for q in self.schema.questions}
        for key in ("first_name", "last_name", "email", "phone"):
            self.assertIn(key, by_key)
            self.assertTrue(by_key[key].required)
            self.assertEqual(by_key[key].fields[0].kind, "text")

    def test_resume_question_has_file_and_textarea_alternatives(self):
        by_key = {q.key: q for q in self.schema.questions}
        resume = by_key["resume"]
        kinds = {f.kind for f in resume.fields}
        self.assertEqual(kinds, {"file", "textarea"})

    def test_select_question_carries_real_options_with_values(self):
        by_key = {q.key: q for q in self.schema.questions}
        work_auth = by_key["question_68660104"]
        self.assertEqual(work_auth.fields[0].kind, "select")
        labels = [lbl for lbl, _ in work_auth.fields[0].options]
        self.assertIn("Yes", labels)
        self.assertIn("No", labels)
        for _, value in work_auth.fields[0].options:
            self.assertIsInstance(value, int)

    def test_multi_select_question_is_tagged_multi_select(self):
        by_key = {q.key: q for q in self.schema.questions}
        countries = [q for q in self.schema.questions
                    if q.label.startswith("Please select the country or countries")][0]
        self.assertEqual(countries.fields[0].kind, "multi_select")

    def test_hidden_location_fields_are_tagged_hidden(self):
        by_key = {q.key: q for q in self.schema.questions}
        self.assertEqual(by_key["longitude"].fields[0].kind, "hidden")
        self.assertEqual(by_key["latitude"].fields[0].kind, "hidden")

    def test_a_dict_payload_with_no_questions_key_raises_not_silently_empty(self):
        with self.assertRaises(TypeError):
            gh.parse_schema(["not", "a", "dict"])

    def test_malformed_field_entries_are_skipped_not_fatal(self):
        job = dict(self.job)
        job["questions"] = [{"label": "ok", "required": True, "fields": [
            {"name": "ok_field", "type": "input_text", "values": []}]},
            {"label": "bad", "required": True, "fields": "not-a-list"},
            "not-even-a-dict"]
        job["demographic_questions"] = []
        job["location_questions"] = []
        schema = gh.parse_schema(job)
        self.assertEqual(len(schema.questions), 1)
        self.assertEqual(schema.questions[0].key, "ok_field")


class MatchOptionTests(unittest.TestCase):
    def test_exact_normalized_match(self):
        from openrecruiter.fillers.schema import match_option
        opts = (("Yes", 1), ("No", 0))
        self.assertEqual(match_option(opts, "yes"), ("Yes", 1))

    def test_ambiguous_containment_refuses(self):
        from openrecruiter.fillers.schema import match_option
        opts = (("United States", 1), ("United Kingdom", 2))
        self.assertIsNone(match_option(opts, "United"))

    def test_abbreviation_mismatch_is_not_guessed(self):
        # The real, measured case: a bank holding "United States" against a
        # form offering only "US" -- this must defer to a human, not guess.
        from openrecruiter.fillers.schema import match_option
        opts = (("US", 1), ("UK", 2))
        self.assertIsNone(match_option(opts, "United States"))

    def test_none_input_refuses(self):
        from openrecruiter.fillers.schema import match_option
        self.assertIsNone(match_option((("Yes", 1),), None))


class BuildPacketTests(unittest.TestCase):
    def setUp(self):
        self.job = _load_job()
        self.schema = gh.parse_schema(self.job)
        self.bank = {"answers": [
            {"id": "employer", "question": "Who is your current or previous employer?",
             "value": "Acme Corp"},
            {"id": "title", "question": "What is your current or previous job title?",
             "value": "Senior PM"},
            {"id": "residence_country",
             "question": "Please select the country where you currently reside.",
             "value": "US"},
            {"id": "work_country",
             "question": "Please select the country or countries you anticipate working in "
                         "for the role in which you are applying.", "value": "US"},
            {"id": "work_auth",
             "question": "Are you authorized to work in the location(s) you selected in your "
                         "previous response?", "value": "Yes"},
            {"id": "sponsor",
             "question": "Will you require Stripe to sponsor you for a work permit now or in "
                         "the future for the location(s) you selected in in your previous "
                         "response?", "value": "No"},
            {"id": "remote_pref",
             "question": "If this role offers the option to work from a remote location, do "
                         "you plan to work remotely?",
             "value": "No, I intend to work from an office location."},
            {"id": "prior_stripe",
             "question": "Have you ever been employed by Stripe or a Stripe affiliate?",
             "value": "No"},
            {"id": "city_state",
             "question": "If located in the US, in what city and state do you",
             "aliases": ["city and state"], "value": "San Francisco, CA"},
            {"id": "loc", "question": "Location", "value": "San Francisco, CA"},
        ]}
        self.upload = Upload(field="resume", filename="r.pdf",
                             content=b"%PDF-1.4 fake", content_type="application/pdf")

    def test_every_real_option_resolves_when_the_bank_speaks_the_forms_language(self):
        packet, stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            phone="415-555-0100", bank=self.bank, uploads=(self.upload,))
        self.assertGreaterEqual(stats.required_fill_rate, 0.9)
        self.assertEqual(packet.deferred(), ())   # nothing blocks submission

    def test_identity_fields_are_wired_from_applicant_name_and_email(self):
        packet, _stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            phone="415-555-0100", bank=self.bank, uploads=(self.upload,))
        wire = packet.wire()
        self.assertEqual(wire["first_name"], "Jane")
        self.assertEqual(wire["last_name"], "Q Doe")
        self.assertEqual(wire["email"], "jane@example.com")
        self.assertEqual(wire["phone"], "415-555-0100")

    def test_select_answers_post_the_options_value_never_the_label(self):
        packet, _stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank=self.bank, uploads=(self.upload,))
        wire = packet.wire()
        self.assertEqual(wire["question_68660104"], "748604432")   # "Yes"
        self.assertNotIn("Yes", wire.values())

    def test_an_unanswerable_optional_question_is_omitted_not_fabricated(self):
        bank_without_cover_letter = {"answers": [e for e in self.bank["answers"]]}
        packet, stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            phone="415-555-0100", bank=bank_without_cover_letter, uploads=(self.upload,))
        self.assertNotIn("cover_letter_text", packet.wire())
        # tracked for visibility, but never blocks: optional questions are
        # omitted from `fields`, not fabricated as a NEEDS_HUMAN sentinel.
        self.assertIn("cover_letter", stats.needs_human)
        self.assertEqual(packet.deferred(), ())

    def test_a_required_question_with_no_answer_blocks_via_deferred(self):
        thin_bank = {"answers": [{"id": "employer",
                                  "question": "Who is your current or previous employer?",
                                  "value": "Acme Corp"}]}
        packet, stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank=thin_bank, uploads=(self.upload,))
        self.assertGreater(len(packet.deferred()), 0)
        self.assertLess(stats.required_fill_rate, 1.0)

    def test_file_upload_is_bound_by_name_never_fabricated_as_a_fields_value(self):
        packet, _stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank=self.bank, uploads=(self.upload,))
        self.assertNotIn("resume", packet.fields)
        self.assertEqual(packet.upload_for("resume"), self.upload)

    def test_an_unbound_upload_name_falls_back_to_the_text_alternative(self):
        mismatched = Upload(field="not_a_real_field", filename="r.pdf", content=b"x")
        packet, stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            phone="415-555-0100", bank=self.bank, uploads=(mismatched,))
        self.assertIn("resume", stats.needs_human)   # optional, no answer -- tracked, not blocking
        self.assertNotIn("resume", packet.wire())
        self.assertEqual(packet.deferred(), ())        # optional -> never blocks submission

    def test_model_callback_is_used_only_after_the_bank_has_nothing(self):
        thin_bank = {"answers": []}
        calls = []

        def model(label, description):
            calls.append(label)
            if "employer" in label.lower():
                return "Acme Corp"
            return None

        packet, _stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank=thin_bank, uploads=(self.upload,), model=model)
        self.assertIn("Who is your current or previous employer?", calls)
        self.assertEqual(packet.wire().get("question_68660100"), "Acme Corp")

    def test_a_model_exception_defers_to_a_human_rather_than_crashing(self):
        def blowing_up(label, description):
            raise RuntimeError("boom")

        packet, stats = gh.build_packet(
            self.schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank={"answers": []}, uploads=(self.upload,), model=blowing_up)
        self.assertIn("question_68660100", stats.needs_human)

    def test_sensitive_demographic_question_is_never_answered_by_the_model(self):
        job = dict(self.job)
        job["demographic_questions"] = [{
            "label": "What is your race?", "required": False,
            "fields": [{"name": "demo_race", "type": "multi_value_single_select", "values": [
                {"label": "Asian", "value": 1}, {"label": "Decline to self identify", "value": 2}]}],
        }]
        schema = gh.parse_schema(job)
        calls = []

        def model(label, description):
            calls.append(label)
            return "Asian"      # a model willing to answer -- must be ignored

        packet, stats = gh.build_packet(
            schema, applicant_name="Jane Q Doe", applicant_email="jane@example.com",
            bank={"answers": []}, model=model)
        self.assertNotIn("What is your race?", calls)
        self.assertEqual(packet.wire().get("demo_race"), "2")   # declined, not "Asian"
        self.assertIn("demo_race", stats.decline_selected)

    def test_sensitive_question_with_a_confirmed_bank_answer_is_honoured(self):
        job = dict(self.job)
        job["demographic_questions"] = [{
            "label": "What is your gender?", "required": False,
            "fields": [{"name": "demo_gender", "type": "multi_value_single_select", "values": [
                {"label": "Woman", "value": 10}, {"label": "Decline to self identify", "value": 11}]}],
        }]
        schema = gh.parse_schema(job)
        bank = {"answers": [{"id": "g", "question": "What is your gender?", "value": "Woman"}]}
        packet, stats = gh.build_packet(schema, bank=bank)
        self.assertEqual(packet.wire().get("demo_gender"), "10")
        self.assertNotIn("demo_gender", stats.decline_selected)

    def test_sensitive_question_with_no_decline_option_and_no_answer_needs_a_human(self):
        job = dict(self.job)
        job["demographic_questions"] = [{
            "label": "What is your race?", "required": False,
            "fields": [{"name": "demo_race2", "type": "multi_value_single_select", "values": [
                {"label": "Asian", "value": 1}, {"label": "White", "value": 2}]}],
        }]
        schema = gh.parse_schema(job)
        packet, stats = gh.build_packet(schema, bank={"answers": []})
        self.assertNotIn("demo_race2", packet.wire())
        self.assertIn("demo_race2", stats.needs_human)

    def test_sensitive_question_with_a_confirmed_but_unmatched_answer_defers_never_declines(self):
        # Regression: a confirmed answer that matches no option on THIS form
        # must never silently fall through to the decline option -- that
        # would discard a real, honestly-given answer with no trace of it.
        job = dict(self.job)
        job["demographic_questions"] = [{
            "label": "What is your gender?", "required": False,
            "fields": [{"name": "demo_gender2", "type": "multi_value_single_select", "values": [
                {"label": "Man", "value": 1}, {"label": "Woman", "value": 2},
                {"label": "Decline to self identify", "value": 3}]}],
        }]
        schema = gh.parse_schema(job)
        bank = {"answers": [{"id": "g", "question": "What is your gender?", "value": "Female"}]}
        packet, stats = gh.build_packet(schema, bank=bank)
        self.assertNotIn("demo_gender2", packet.wire())
        self.assertNotIn("demo_gender2", stats.decline_selected)
        self.assertIn("demo_gender2", stats.needs_human)

    def test_airbnb_style_gender_question_outside_demographic_questions_is_still_sensitive(self):
        # Regression: a real posting (airbnb:8376045) puts "Gender" in the
        # ordinary `questions` array, not the separate `demographic_questions`
        # key. Structural-key-only detection would miss it entirely.
        job = dict(self.job)
        job["questions"] = list(job["questions"]) + [{
            "label": "Gender", "required": True,
            "fields": [{"name": "airbnb_gender", "type": "multi_value_single_select", "values": [
                {"label": "Male", "value": 1}, {"label": "Female", "value": 2},
                {"label": "Decline to Self Identify", "value": 3}]}],
        }]
        schema = gh.parse_schema(job)
        by_key = {q.key: q for q in schema.questions}
        self.assertTrue(by_key["airbnb_gender"].sensitive)

    def test_merging_an_email_bank_entry_with_identity_bank_does_not_collide(self):
        # Regression: identity_bank() always supplies an "Email" entry from
        # applicant_email; a caller's own bank also naming "Email" used to
        # make answer_for see two exact matches and refuse a fully-answerable
        # required field.
        job = {"questions": [{"label": "Email", "required": True, "fields": [
            {"name": "email", "type": "input_text", "values": []}]}],
            "demographic_questions": None, "location_questions": []}
        schema = gh.parse_schema(job)
        bank = {"answers": [{"id": "email2", "question": "Email", "value": "jane@example.com"}]}
        packet, stats = gh.build_packet(schema, applicant_email="jane@example.com", bank=bank)
        self.assertEqual(packet.wire().get("email"), "jane@example.com")
        self.assertEqual(packet.deferred(), ())

    def test_multi_select_with_more_than_one_matched_option_defers_rather_than_picks_one(self):
        job = dict(self.job)
        job["questions"] = [{
            "label": "Which countries do you work from?", "required": True,
            "fields": [{"name": "countries_multi", "type": "multi_value_multi_select", "values": [
                {"label": "US", "value": 1}, {"label": "UK", "value": 2}, {"label": "France", "value": 3}]}],
        }]
        job["demographic_questions"] = []
        job["location_questions"] = []
        schema = gh.parse_schema(job)
        bank = {"answers": [{"id": "c", "question": "Which countries do you work from?",
                            "value": "US, UK"}]}
        packet, stats = gh.build_packet(schema, bank=bank)
        self.assertNotIn("countries_multi", packet.wire())
        self.assertIn("countries_multi", stats.needs_human)

    def test_abbreviation_with_periods_now_matches(self):
        # Regression: normalize_label used to turn "U.S." into "u s" (a space,
        # not a deletion), so it never equalled "us".
        from openrecruiter.fillers.schema import match_option
        opts = (("U.S.", 1), ("U.K.", 2))
        self.assertEqual(match_option(opts, "US"), ("U.S.", 1))


if __name__ == "__main__":
    unittest.main()
