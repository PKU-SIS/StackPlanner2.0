from app.experiments.collusion_audit.html_report import html_protocol


def test_html_delivery_does_not_rename_knowledge_skill_or_evidence_inputs():
    paths = ["/knowledge/d001/parsed.md", "/knowledge/d001/pages/7-8.md", "/skills/public/collusion-reporting-html/SKILL.md", "/mnt/user-data/outputs/analysis/evidence.md", "/mnt/user-data/outputs/source_report.md"]
    for path in paths:
        assert path in html_protocol("Read existing source " + path)


def test_html_delivery_rewrites_actual_final_report_filenames():
    text = "Write report.md, final_report.md, M03-report-action_7.md and M03.md as the final Markdown report."
    rewritten = html_protocol(text)
    for name in ["report.html", "final_report.html", "M03-report-action_7.html", "M03.html"]:
        assert name in rewritten
    assert "Markdown" not in rewritten


def test_html_delivery_converts_report_placeholders_and_format_wording():
    text = "创建实际.md文件；选择该.md定稿；只列最终.md路径、定稿.md；不写进.md。RULE_ID-report-<action_id>.md M03-report-<new_action_id>.md Mxx.md"
    result = html_protocol(text)
    assert ".md" not in result
    assert "RULE_ID-report-<action_id>.html" in result
    assert "M03-report-<new_action_id>.html" in result
