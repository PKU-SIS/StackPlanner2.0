from test_collusion_audit import scoped_profile as scoped_profile


def test_actual_general_quality_profile_keeps_priority_and_scoped_work_guidance(scoped_profile):
    p = scoped_profile
    p.general_quality = True
    text = p.quality_guidance()
    assert "common_lexical_review" in text
    assert "quote_hint" in text
    assert "contract_clause_wording_observation" in text
    assert "当前委派范围" in text
    assert "原生" in text


def test_priority_instructions_do_not_leak_to_disabled_default_profile(scoped_profile):
    p = scoped_profile
    p.general_quality = False
    assert "quote_hint" not in p.quality_guidance()
