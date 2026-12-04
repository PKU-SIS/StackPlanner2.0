"""Uploaded presentation design is generic; only its local navigation script runs."""

from test_collusion_html_reports_v21 import sample_html

from app.experiments.collusion_audit import html_report


def test_uploaded_layout_and_interaction_reference_are_generic():
    text = html_report.template_text()
    assert "report-nav" in text and "overview-grid" in text and "<details" in text
    assert "beforeprint" in text and "revealFragment" in text
    assert "comparison-table has-tender" in text and "comparison-table no-tender" in text
    for example in ["档案数字化服务采购项目", "DEMO-001", "抽检比例存在差异", "所阅摘录中缺少加密交付说明"]:
        assert example not in text


def test_known_offline_navigation_script_is_allowed_and_not_visible_prose():
    script = html_report.interaction_script()
    text = sample_html("<script>" + script + '</script><a href="#E01">E01</a><details><summary>来源</summary><p id="E01">真实出处</p></details>')
    assert not html_report.validate_html_report(text)
    assert "requestAnimationFrame" not in html_report.parse_reader_html(text).text


def test_other_script_and_external_code_remain_invalid():
    assert html_report.validate_html_report(sample_html("<script>alert(1)</script>"))
    assert html_report.validate_html_report(sample_html('<script src="https://example.invalid/a.js"></script>'))
    assert html_report.validate_html_report(sample_html('<script>fetch("https://example.invalid")</script>'))


def test_template_script_whitespace_does_not_trigger_a_false_rejection():
    script = html_report.interaction_script().replace("const ", "const   ").replace(" = ", "  =  ")
    assert not html_report.validate_html_report(sample_html("<script>" + script + "</script>"))
