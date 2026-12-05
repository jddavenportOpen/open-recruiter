from openrecruiter.engine.fillagent import placeholders as P


def test_placeholder_block_shows_hard_field_names_never_values():
    bank = {"phone": "555-0100", "work_authorization": "US Citizen", "note": "not a hard field"}
    block = P.placeholder_block(bank)
    assert "{phone}" in block and "555-0100" not in block
    assert "{work_authorization}" in block and "US Citizen" not in block
    assert "note" not in block   # not in HARD_FIELDS, so this function says nothing about it


def test_placeholder_block_skips_missing_or_empty_fields():
    assert P.placeholder_block({"phone": ""}) == ""
    assert P.placeholder_block({}) == ""


def test_substitute_fills_a_known_hard_field():
    text, unresolved = P.substitute("Reach me at {phone}.", {"phone": "555-0100"})
    assert text == "Reach me at 555-0100." and unresolved == set()


def test_substitute_reports_an_unknown_token_and_leaves_it_untouched():
    text, unresolved = P.substitute("My code is {made_up_token}.", {"phone": "555-0100"})
    assert "{made_up_token}" in text and unresolved == {"made_up_token"}


def test_substitute_reports_a_known_field_name_with_no_value_on_record():
    text, unresolved = P.substitute("Reach me at {phone}.", {})
    assert "{phone}" in text and unresolved == {"phone"}


def test_substitute_renders_a_boolean_hard_fact_as_yes_no():
    text, unresolved = P.substitute("Sponsorship needed: {sponsorship_needed}.", {"sponsorship_needed": False})
    assert text == "Sponsorship needed: No." and unresolved == set()
    text2, _ = P.substitute("Sponsorship needed: {sponsorship_needed}.", {"sponsorship_needed": True})
    assert text2 == "Sponsorship needed: Yes."
