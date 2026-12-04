from app.experiments.collusion_audit.numeric_integrity import calculation_feedback


def panel():
    return {"quote_calculations": [{"pairwise": [{"bidder_a": "甲", "bidder_b": "乙", "gap_yuan": "776800.00", "gap_percent_of_mean": "0.652273"}], "budget_comparisons": []}]}


def test_unambiguous_total_gap_feedback_preserves_html():
    text = "<html><body>两家总价相差7,768,000元。</body></html>"
    assert calculation_feedback(text, panel())
    assert "7,768,000" in text
    assert not calculation_feedback(text.replace("7,768,000", "776,800"), panel())


def test_annual_or_unit_gap_is_not_total_gap():
    assert not calculation_feedback("<p>年单价差14,760元。</p>", panel())
    assert not calculation_feedback("<p>电话7768000，未核报价差。</p>", panel())


def test_ambiguous_groups_are_not_guessed():
    p = panel()
    p["quote_calculations"].append(p["quote_calculations"][0])
    assert not calculation_feedback("<p>两家总价差7,768,000元。</p>", p)


def test_budget_money_and_ratio_bind_to_unique_bidder():
    p = panel()
    p["quote_calculations"][0]["budget_comparisons"] = [
        {"bidder": "甲市松柏物业有限公司", "quote_yuan": "9661680.00", "budget_yuan": "9720000.00", "difference_yuan": "58320.00", "gap_percent": "0.600000", "budget_ratio_percent": "99.400000"}
    ]
    assert calculation_feedback("<p>松柏报价9661680元，距预算48320元。</p>", p)
    assert not calculation_feedback("<p>松柏报价9661680元，距预算58320元，占预算99.40%。</p>", p)
    assert calculation_feedback("<p>松柏报价9661680元，占预算99.61%。</p>", p)
