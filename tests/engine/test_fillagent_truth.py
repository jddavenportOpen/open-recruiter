from openrecruiter.engine.fillagent import truth as T


def test_quote_ok_requires_a_real_substring_of_the_sheet():
    sheet = "- Acme Corp | Product Manager | 2021-2024\nLed a team of 12 engineers."
    assert T.quote_ok("Led a team of 12 engineers.", T.claim_tokens("led a 12-person team"), sheet)


def test_quote_ok_rejects_a_quote_not_on_the_sheet():
    sheet = "- Acme Corp | Product Manager | 2021-2024"
    assert not T.quote_ok("Led a team of 50 engineers.", T.claim_tokens("led 50 engineers"), sheet)


def test_quote_ok_rejects_a_quote_missing_a_claim_token():
    sheet = "- Acme Corp | Product Manager | 2021-2024\nLed a team of 12 engineers."
    # the quote is real, but it doesn't actually contain "50"
    assert not T.quote_ok("Led a team of 12 engineers.", T.claim_tokens("led 50 engineers"), sheet)


def test_option_claims_yes_inherits_the_label():
    assert T.option_claims("Have you led a 50-person team?", "Yes") == T.claim_tokens(
        "Have you led a 50-person team?")


def test_option_claims_no_claims_nothing():
    assert T.option_claims("Have you led a 50-person team?", "No") == []


def test_supported_pick_accepts_a_backed_claim():
    sheet = "Led a team of 12 engineers at Acme."
    value, why = T.supported_pick("Have you led a team?", "Yes",
                                   [{"option": "Yes", "quote": "Led a team of 12 engineers at Acme."}], sheet)
    assert value == "Yes" and why == ""


def test_supported_pick_refuses_an_unbacked_claim():
    sheet = "Led a team of 12 engineers at Acme."
    value, why = T.supported_pick("Have you led a 50-person team?", "Yes",
                                   [{"option": "Yes", "quote": "Led a team of 12 engineers at Acme."}], sheet)
    assert value is None and "no quoted sheet line" in why


def test_supported_pick_no_claim_needs_no_quote():
    value, why = T.supported_pick("Willing to relocate?", "No", [], "anything")
    assert value == "No" and why == ""


def test_fabrication_in_free_text_flags_an_unbacked_number():
    sheet = "Led a team of 12 engineers at Acme."
    assert T.fabrication_in_free_text("I led a team of 500 engineers.", sheet) == "500"


def test_fabrication_in_free_text_clears_a_backed_claim():
    sheet = "Led a team of 12 engineers at Acme."
    assert T.fabrication_in_free_text("I led a team of 12 engineers.", sheet) is None


def test_fabrication_in_free_text_ignores_prose_with_no_claims():
    assert T.fabrication_in_free_text("I am excited about this role.", "anything") is None
