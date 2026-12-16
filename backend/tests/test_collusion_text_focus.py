import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    path = root / "vendor/bid_audit_tools"
    if path.is_dir():
        monkeypatch.syspath_prepend(str(path))


def matches(ctx):
    from bid_audit.text_focus import matches as run

    return run(ctx)


def shared(ctx):
    from bid_audit.text_focus import shared as run

    return run(ctx)


def fixture(tmp_path, bids, ref=""):
    from bid_audit.core import Context

    docs = []
    for i, text in enumerate([ref] + bids):
        p = tmp_path / f"{i}.txt"
        p.write_text(text)
        docs.append(
            dict(
                id=f"d{i}",
                bidder=f"企业{i}有限公司" if i else "",
                role="bid" if i else "tender",
                path=p.name,
            )
        )
    m = tmp_path / "manifest.json"
    m.write_text(json.dumps(dict(documents=docs, schema_version="1.0", project_id="test")))
    return Context(m, tmp_path / "cache")


def test_common(tmp_path):
    line = "投标人必须在中标之后按时提交完整验收文件并配合项目主管部门审核。"
    c = fixture(tmp_path, [line] * 3, line)
    assert not matches(c)["groups"]


def test_short(tmp_path):
    line = "工作人员到岗前必必须须核验凭证。"
    c = fixture(tmp_path, [line] * 3)
    r = matches(c)["groups"]
    assert any(len({e["document_id"] for e in g["evidence"]}) == 3 for g in r)


def test_shared_removal(tmp_path):
    line = "制造商应当在投标时承诺提供整机保修期至少十二个月并负责后续跟踪服务。"
    c = fixture(tmp_path, [line.replace("至少", "")] * 2, line)
    assert any("至少" in str(g.get("reference")) for g in matches(c)["groups"])


def test_only_one_bidder(tmp_path):
    line = "验收验收复核有明显的同位重复，如实记录。"
    c = fixture(tmp_path, [line] * 2)
    c.docs[-1]["bidder"] = c.docs[-2]["bidder"]
    assert not matches(c)["groups"]


def test_round(tmp_path):
    c = fixture(tmp_path, ["投标人将及时报告原材料原材料存在的全部缺陷。"] * 2)
    c.docs[-1]["lot"] = "2"
    assert not matches(c)["groups"]


def test_page_cut(tmp_path):
    c = fixture(
        tmp_path,
        [
            "按双方规定执行，完成交接后由管理人员全程负责后续运转，下一条全部完成。",
            "人员需要在完成交接后由管理人员全程负责后续运转，平台页脚xxxxxxxxxxxAAAAAAAAAAAAAAAAAAAAAA。",
        ],
    )
    assert any("全程负责后续运转" in str(g) for g in matches(c)["groups"])


def test_changed_name(tmp_path):
    c = fixture(
        tmp_path,
        ["我方承诺交由企业2有限公司负责日常经营管理。", "采用自主投标方式严格管理。"],
    )
    assert any(g.get("matched_alias") == "企业2有限公司" for g in matches(c)["groups"])


def test_mark(tmp_path):
    c = fixture(
        tmp_path,
        ["我方承诺工程签订后须提交完整材料（供应商提供）。）。"] * 2,
        "我方承诺工程签订后须提交完整材料（供应商提供）。",
    )
    assert not any("我方承诺" in str(g) for g in matches(c)["groups"])


def test_different_purpose(tmp_path):
    line = "我方保证按时完整提交所有原始证明文件，承担相应责任。"
    c = fixture(tmp_path, ["资格声明。" + line] * 2, "我方愿参与投标。" + line)
    assert matches(c)["stats"]["retained_context_conflict"] > 0


def test_inherited_ordinary_clause_removed(tmp_path):
    line = "我方保证按时完整提交所有原始证明文件，承担相应责任。"
    c = fixture(tmp_path, ["资格声明。" + line] * 2, "资格声明。" + line)
    assert not matches(c)["groups"]


def test_cache_integrity(tmp_path):
    c = fixture(tmp_path, ["请现场核对核对项目承担人的相关隶属情况并给出说明。"] * 2)
    a, hit = shared(c)
    assert not hit and a["groups"]
    b, hit = shared(c)
    assert hit and b == a
    next(c.cache.glob("*.focus-text")).write_bytes(b"broken")
    assert not shared(c)[1]


def test_no_loss_in_prefilter():
    import random
    from difflib import SequenceMatcher

    from bid_audit.delimiters import _possible

    rng = random.Random(15)
    for _ in range(1400):
        a = "".join(rng.choices("文字实施材料（样例）", k=rng.randint(3, 75)))
        b = "".join(ch if rng.random() > 0.15 else rng.choice("附录）") for ch in a)
        for t in (0.85, 0.92):
            if SequenceMatcher(None, a, b, autojunk=False).ratio() >= t:
                assert _possible(a, b, t)


def test_focus_default_off(monkeypatch):
    from bid_audit.text_focus import enabled

    monkeypatch.delenv("COLLUSION_TEXT_FOCUS", raising=False)
    assert not enabled()
    monkeypatch.setenv("COLLUSION_TEXT_FOCUS", "1")
    assert enabled()


def test_addressed_reader(tmp_path):
    from app.experiments.collusion_audit.focus_delivery import lookup, navigation

    row = {
        "priority": 100,
        "family": "主体",
        "examples": [{"focus": ["实施经理"], "evidence_refs": ["E1", "E2"]}],
    }
    ev = [
        dict(
            evidence_id="E" + str(i),
            document_id="D" + str(i),
            physical_pages=[i * 2],
            quote="负责现场的实施经理",
        )
        for i in (1, 2)
    ]
    (tmp_path / "result.json").write_text(
        json.dumps(
            dict(
                run_id="r",
                metrics={"engine": "text_focus_v1"},
                collections={"findings": {"file": "findings.jsonl", "count": 1}},
            )
        )
    )
    (tmp_path / "findings.jsonl").write_text(json.dumps(row) + "\n")
    (tmp_path / "evidence.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev))
    nav = navigation([row], ev, "/test", "M02")
    assert nav["review_focus"]["主体"][0].startswith("0.0 ")
    assert lookup(tmp_path, "r", "findings", 0, 0)["evidence"] == ev
    for bad in [-1, 1]:
        with pytest.raises(ValueError):
            lookup(tmp_path, "r", "findings", 0, bad)
    with pytest.raises(ValueError):
        lookup(tmp_path, "other", "findings", 0, 0)


def test_same_literal_anomaly_crosses_bid(tmp_path):
    ref = "在投标响应截止当天，以查询结果为准，失效后应提供相关证明。"
    q = "在评审当日，以查询结果为准，失效后应提供相关证明。"
    c = fixture(tmp_path, [q] * 3, ref)
    assert any("评审" in str(g) and len({e["bidder"] for e in g["evidence"]}) >= 3 for g in matches(c)["groups"])


def test_guidance_uses_real_navigation(monkeypatch):
    from types import SimpleNamespace

    from app.experiments.collusion_audit.profile import CollusionProfile

    monkeypatch.setenv("COLLUSION_TEXT_FOCUS", "1")
    for r in ["M01", "M02", "M07"]:
        text = CollusionProfile.quality_guidance(SimpleNamespace(rule_id=r, general_quality=True, report_format="html"))
        assert "review_focus" in text and "example_offset" in text and "当前委派范围" in text
        assert "m01_navigation" not in text and "general_quality_review" not in text
        assert "历史合同" in text
