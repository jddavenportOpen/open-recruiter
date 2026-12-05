"""The flag is the whole contract: off by default, and `None` means
"fall back to the agent loop" for every caller shape this adapter accepts."""
import json
import os
import unittest

from openrecruiter.fillers import railgun_adapter as radapter


class FlagGateTests(unittest.TestCase):
    def setUp(self):
        self._prior = os.environ.pop(radapter.CODE_FILLER_ENABLED_VAR, None)

    def tearDown(self):
        if self._prior is None:
            os.environ.pop(radapter.CODE_FILLER_ENABLED_VAR, None)
        else:
            os.environ[radapter.CODE_FILLER_ENABLED_VAR] = self._prior

    def test_flag_unset_means_disabled(self):
        self.assertFalse(radapter.code_filler_enabled())

    def test_flag_must_be_the_literal_string_1(self):
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "true"
        self.assertFalse(radapter.code_filler_enabled())
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "1"
        self.assertTrue(radapter.code_filler_enabled())

    def test_disabled_returns_none_even_with_everything_else_valid(self):
        job = {"questions": [], "demographic_questions": None, "location_questions": []}
        result = radapter.try_code_fill(
            ats="greenhouse", fetch_json=lambda url: job, token="acme", job_id="1")
        self.assertIsNone(result)

    def test_enabled_but_unsupported_ats_returns_none_not_raise(self):
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "1"
        self.assertIsNone(radapter.try_code_fill(ats="lever"))

    def test_enabled_greenhouse_with_missing_args_returns_none(self):
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "1"
        self.assertIsNone(radapter.try_code_fill(ats="greenhouse"))

    def test_enabled_greenhouse_with_real_args_returns_a_packet(self):
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "1"
        job = {"questions": [{"label": "First Name", "required": True, "fields": [
            {"name": "first_name", "type": "input_text", "values": []}]}],
            "demographic_questions": None, "location_questions": []}
        result = radapter.try_code_fill(
            ats="greenhouse", fetch_json=lambda url: job, token="acme", job_id="1",
            applicant_name="Jane Doe")
        self.assertEqual(result.ats, "greenhouse")
        self.assertEqual(result.packet.wire().get("first_name"), "Jane")

    def test_enabled_ashby_with_missing_args_returns_none(self):
        os.environ[radapter.CODE_FILLER_ENABLED_VAR] = "1"
        self.assertIsNone(radapter.try_code_fill(ats="ashby"))


if __name__ == "__main__":
    unittest.main()
