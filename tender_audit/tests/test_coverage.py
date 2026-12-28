"""Tender-only checks, with synthetic data independent of individual tenders."""

import json
from dataclasses import replace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from deerflow.sp.actions.handlers.delegate import _has_no_data_report_constraint
from deerflow.sp.subagents import SPSubagentTask
from tender_audit.profile import _AuditPolicy, RequestMiddleware
from test_profile import profile, Request
from test_second_stage import typed


def test_rule_judgment_is_not_a_user_data_constraint(tmp_path):
    p = profile(tmp_path)
    t = SPSubagentTask(
        action_id="r",
        subagent_type="reporter",
        task="保留证据。评分标准未细化到可衡量的指标，需复核。",
        description="交付",
    )
    assert _has_no_data_report_constraint(t)
    _AuditPolicy(p).configure_task(t, None)
    assert not _has_no_data_report_constraint(t)
    assert "未细化" in str(t.context_refs)
    t.task = "用户未提供实际数据，禁止补造"
    _AuditPolicy(p).configure_task(t, None)
    assert _has_no_data_report_constraint(t)


def test_recovered_body_shared_only_when_identical(tmp_path):
    p = profile(tmp_path)
    chunk = dict(id="one", content="不可省略原文" * 100, document_id="A")
    p.ledger.add([chunk, dict(id="two", content="其余证据")], query="a")
    mid = RequestMiddleware(p, "researcher", "r")
    for doc, expected in [("A", 1), ("B", 2)]:
        msg = ToolMessage(
            name="local_search_tool",
            tool_call_id="q",
            content=json.dumps(
                dict(dataset_id="bound", chunks=[dict(chunk, document_id=doc)]),
                ensure_ascii=False,
            ),
        )
        text = "".join(m.content for m in mid.project(Request([msg])).messages)
        assert text.count(chunk["content"]) == expected
        assert "其余证据" in text and "one" in text


@pytest.mark.parametrize("n,expected", [(2, "partial"), (4, "complete")])
def test_external_facts_do_not_force_duplicate_searches(tmp_path, n, expected):
    p = profile(tmp_path)
    p.ledger.add([dict(id="abc", content="标书证据")], query="q")
    g = p.control.begin_generation("r")
    for i in range(n):
        p.control.reserve(g, str(i))
        p.control.complete(g, {"raw_hits": 1, "new_sources": 1})
    assert typed(p, "尚需对照外部市场供给情况判断限制性").completion_status == expected
    assert typed(p, "还需要补查市场供给章节的原文").completion_status == "partial"
    assert typed(p, "尚缺招标文件的其他条款无法确定").completion_status == "partial"


def test_large_table_and_risk_locations(tmp_path):
    from tender_audit.coverage import locate

    rows = [["序号", "名称", "技术要求", "单位"]] + [
        [str(i), "仪器" + str(i), "1、温度≥10℃；2、频率≥100Hz", "台"]
        for i in range(1, 151)
    ]
    rows[75][2] = "1、功能：1)开始；2)暂停；4)结束；2、开关；2、点动；3、待机"
    rows[-1][2:] = ["输入功率≥1300；电压≥220V", "套"]
    html = (
        "<table>"
        + "".join(
            "<tr>" + "".join("<td>" + c + "</td>" for c in row) + "</tr>"
            for row in rows
        )
        + "</table>"
    )
    text, stats = locate("采购需求表述清晰", [dict(id="abc", content=html)])
    assert stats["numbered_rows"] == 150 and len(text) <= 3200
    assert all(s in text for s in ["abc", "75", "跳号", "重复", "150", "功率", "计量"])
    assert "频率" not in text
    assert not locate("保证金退还", [dict(id="abc", content=html)])[0]


def test_cross_reference_comparison_and_omissions(tmp_path):
    p = profile(tmp_path)
    p.case = replace(p.case, rule_names=("评分指标与需求对应、交付",))
    p.ledger.add(
        [
            dict(
                id="a1", content="按采购需求附表五、附表六评分。供货地点：建设区域内。"
            ),
            dict(id="a2", content="附表五资格审查表。交付地点：东区。"),
            dict(id="a3", content="x" * 97000 + "附表六：隐藏信息"),
        ],
        query="a",
    )
    for role in ["researcher", "reporter"]:
        messages = (
            RequestMiddleware(p, role, role)
            .project(Request([HumanMessage(content="执行")]))
            .messages
        )
        text = next(m.content for m in messages if m.name == "audit_locators")
        assert all(
            s in text
            for s in ["建设区域内", "东区", "资格审查表", "附表六", "a1", "a2"]
        )
        assert "隐藏信息" not in text and "不存在" not in text


def test_missing_number_must_be_missing_in_raw_cell():
    from tender_audit.coverage import locate

    raw = "<table><tr><td>1、外壳PP2、长度50mm3、存储RAID10、RAID50、支持USB*1、接口</td></tr></table>"
    index, _ = locate("采购需求清晰", [dict(id="src", content=raw)])
    assert "跳号" not in index and "重复编号" not in index


def test_contrasts_keep_both_sources_and_units():
    from tender_audit.coverage import locate

    rows = [
        dict(
            id="aaa",
            content="交货地点：全市各校，买方指定。付款方式：收到款项后8日内支付。交付期限：二包30个日历天。",
        ),
        dict(
            id="bbb",
            content="地点和方式：某校西校区。付款方式：合同签订后 个工作日内支付。交付期限：10个日历天。",
        ),
    ]
    text, _ = locate("货物交付与支付", rows)
    assert "范围对照" in text and "期限对照" in text and "计时口径" in text
    assert all(
        w in text
        for w in ["aaa", "bbb", "30个日历天", "10个日历天", "全市各校", "某校西校区"]
    )
    assert "范围对照" not in locate("货物交付", rows[:1])[0]


def test_parameter_stack_and_inapplicable_noise():
    from tender_audit.coverage import locate

    row = dict(
        id="X",
        content="<table><tr><td>▲2.设备须满足要求。信噪比60dB，同时支持两项算法，延迟不超过5ms。</td></tr></table>",
    )
    assert "信噪比" in locate("需求市场适配", [row])[0]
    assert "信噪比" not in locate("采购需求交货期限", [row])[0]


def test_locator_may_not_displace_evidence(tmp_path):
    p = profile(tmp_path)
    p.case = replace(p.case, rule_names=("采购需求交付",))
    raw = "交货地点：全市各校，买方指定。地点和方式：某校西校区。"
    p.ledger.add([dict(id="loc", content=raw)], query="a")
    req = Request([])
    mid = RequestMiddleware(p, "reporter", "r")
    full = mid.project(req)
    assert any(m.name == "audit_locators" for m in full.messages)
    last = json.loads(
        (tmp_path / "trace" / "request_projections.jsonl").read_text().splitlines()[-1]
    )
    p.context_window = (
        last["input_token_estimate"] + p.output_reserve + p.safety_margin - 1
    )
    lean = mid.project(req)
    assert not any(m.name == "audit_locators" for m in lean.messages)
    assert any(raw in m.content for m in lean.messages)


def test_compound_rule_outline_and_reference_scope():
    from tender_audit.coverage import priorities

    brief = "统一要求：(1) 需求表达清晰。说明\n(2) 适配性与竞争。\n统一判法：按各自条件。\n【全文遍历摘出的原句】(3) 伪规则"
    msg = priorities(brief, "")
    assert "需求表达清晰" in msg and "适配性与竞争" in msg and "伪规则" not in msg
    assert priorities("只查第一项", "") == ""
    refs = "引用 a 依据技术要求附表四、附表五中一般参数评分\n引用 b 附表四采购清单\n引用 c 附表五资格审查表"
    msg = priorities("核对评分与需求", refs)
    assert "附表四" in msg and "附表五" in msg and "同号" in msg and "不存在" not in msg
    assert priorities("", "引用 a 见附表四\n引用 b 见附表五") == ""


def test_soft_budget_stops_only_after_a_reuse_only_round(tmp_path):
    p = profile(tmp_path)
    c = p.control
    for _ in range(2):
        g = c.begin_generation("r")
        for i in range(4):
            assert c.reserve(g, str(i)) is None
            c.complete(g, {"new_sources": 5, "raw_hits": 5})
    assert not c.guidance()["close_after_followup"]
    g = c.begin_generation("r")
    assert c.reserve(g, "0")["status"] == "gap_followup_used"
    assert c.guidance()["close_after_followup"]
    c.record_search("test", False)
    assert not c.guidance()["close_after_followup"]


def test_ambiguous_package_continuation_preserves_scope():
    from tender_audit.coverage import locate

    a = {
        "id": "s1",
        "content": "采购包4（基础设备）<table><tr><td>商务部分</td><td>培训(6.0分)</td></tr><tr><td>年限(2分)</td></tr><tr><td>报价得分(30分)</td></tr></table>",
    }
    b = {
        "id": "s2",
        "content": "<table><tr><td>分值构成</td><td>商务部分8.0分技术部分62分</td></tr></table>",
    }
    for rows in [[a, b], [b, a]]:
        text, _ = locate("歧视待遇", rows)
        assert all(k in text for k in ["续表", "s1", "s2", "6+2", "8分", "包件"])
        assert "归属确定" not in text
    assert "续表" not in locate("歧视待遇", [b])[0]
    assert "续表" not in locate("付款时间", [a, b])[0]


def test_numbering_punctuation_is_not_missing_content():
    from tender_audit.coverage import locate

    text, _ = locate(
        "表述清晰规范准确",
        [
            dict(
                id="id",
                content="<table><tr><td>1、底板；2.尺寸；3、测试</td></tr></table>",
            )
        ],
    )
    assert "跳号" not in text


@pytest.mark.parametrize(
    "gap,expected",
    [
        ("参数在chunk abc第12页截断于「设备额定」，需核对续页", "complete"),
        ("参数在chunk bad第12页截断于「设备额定」，另见abc", "partial"),
        ("参数在chunk abc中被截断，需核对信息", "partial"),
        ("表内参数在「设备额定」处截断，需核对原件，来源abc", "complete"),
        ("表内参数在「设备额定」处截断，需核对原件，来源xyz", "partial"),
        ("表内参数在「设备功率」处截断，需核对原件，来源abc", "partial"),
        ("模型输出在「设备额定」处截断，需复核，来源abc", "partial"),
        ("参数在「设备额定」处截断，工具响应也截断，来源abc", "partial"),
        ("参数在「设备额定」处截断，尚需补查原文，来源abc", "partial"),
    ],
)
def test_confirm_source_boundary_not_model_failure(tmp_path, gap, expected):
    p = profile(tmp_path)
    p.ledger.add(
        [
            dict(
                id="abc",
                content="<table><tr><td>设备功率达标</td><td>设备额定</td></tr></table>",
            )
        ],
        query="q",
    )
    for _ in range(2):
        g = p.control.begin_generation("r")
        p.control.reserve(g, "设备")
        p.control.complete(g, {"raw_hits": 1, "new_sources": 0})
    assert typed(p, gap).completion_status == expected


def test_clarity_checks_include_relative_values_without_binding_scope():
    from tender_audit.coverage import locate

    chunk = dict(
        id="relative",
        content="<table><tr><td>面积相比原柜大2倍，响应率超过95%,达到100%。</td></tr></table>",
    )
    text, _ = locate("表述清晰准确", [chunk])
    assert "数值边界" in text and "基准" in text
    assert not locate("资格证书有效期", [chunk])[0]


def test_visible_numeric_comparison_before_report(tmp_path):
    p = profile(tmp_path)
    p.case = replace(p.case, rule_names=("需求表述清晰准确",))
    raw = "<tr><td>容量比标准柜大2倍。识别率超过97%,达到100%。</td></tr>"
    p.ledger.add([dict(id="alpha", content=raw)], query="q")
    mid = RequestMiddleware(p, "reporter", "r")
    full = mid.project(Request([]))
    msg = full.messages[-2]
    assert msg.name == "audit_locators"
    assert "reference 开头" in msg.content
    assert "97%" in msg.content and "基准值" in msg.content
    assert full.messages[-1].name == "audit_report_check"
    assert "reference 开头" not in full.messages[-1].content
    p.case = replace(p.case, rule_names=("品牌限制",))
    other = RequestMiddleware(p, "reporter", "other").project(Request([]))
    assert all("reference 开头" not in m.content for m in other.messages)
