import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit.project_parties import current_party_facts, parse_role_pages


def doc():
    return {"id": "t", "role": "tender", "round": "1", "lot": "1", "expected_sha256": "hash"}


def test_direct_role_fields_keep_names_aliases_and_literal_provenance():
    pages = [{"page": 1, "text": "采购人名称：甲市公共服务中心（甲市示例医院）\n采购代理机构：乙市采购代理有限公司\n联系人：张某"}]
    before = copy.deepcopy(pages)
    rows = parse_role_pages(doc(), pages)
    assert [(r["role"], r["name"]) for r in rows] == [("buyer", "甲市公共服务中心"), ("procurement_agent", "乙市采购代理有限公司")]
    assert "甲市示例医院" in rows[0]["aliases"] and rows[0]["physical_pages"] == [1]
    assert all(r["risk_verdict"] is None and r["source_quote"] for r in rows) and pages == before


def test_split_information_headings_bind_only_their_name_field():
    rows = parse_role_pages(doc(), [{"page": 2, "text": "1.采购人信息\n名 称：甲区卫生服务中心\n地 址：甲市新街\n2.采购代理机构信息\n名称：乙区招标有限公司"}])
    assert [(r["role"], r["name"]) for r in rows] == [("buyer", "甲区卫生服务中心"), ("procurement_agent", "乙区招标有限公司")]
    assert "采购人信息" in rows[0]["source_quote"]


def test_unlabelled_clients_placeholders_and_instructional_text_are_not_role_facts():
    assert parse_role_pages(doc(), [{"page": 3, "text": "甲市公共服务中心出现在历史合同说明中\n采购人：单位名称\n采购人：XX医院\n采购人：应当由中心负责\n名称：乙市医院"}]) == []


def test_missing_tender_does_not_infer_buyer_from_bidder_or_project(tmp_path):
    manifest = {"project_name": "甲市医院项目", "documents": [{"id": "b", "role": "bid", "path": "not-read.pdf", "bidder": "乙市服务有限公司"}]}
    facts = current_party_facts(tmp_path, manifest)
    assert not facts["buyer_field_found"] and facts["observations"] == []
    assert facts["bidders"][0]["name"] == "乙市服务有限公司"


def test_current_role_loader_rejects_path_escape(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="escaped"):
        current_party_facts(tmp_path, {"documents": [{"id": "t", "role": "tender", "path": "../outside.pdf"}]})


def test_actual_profile_gates_and_caches_party_inputs(scoped_profile, monkeypatch):
    from app.experiments.collusion_audit import project_parties
    from deerflow.sp.subagents import SPSubagentTask

    p = scoped_profile
    card = {"observations": [{"role": "buyer", "name": "甲市公共服务中心", "physical_pages": [1], "source_quote": "采购人：甲市公共服务中心"}], "risk_verdict": None, "buyer_field_found": True}
    loader = Mock(return_value=card)
    monkeypatch.setattr(project_parties, "current_party_facts", loader)
    p.general_quality = False
    assert "甲市公共服务中心" not in p.user_input()
    loader.assert_not_called()
    p.general_quality = True
    p.adapters.general_quality = True
    assert "甲市公共服务中心" in p.user_input()
    assert "甲市公共服务中心" in p.user_input()
    assert loader.call_count == 1
    t = SPSubagentTask("a", "researcher", "核对当前原文", "reason")
    t.context_refs["audit_task_context"] = {"domain_guidance": "完整规则"}
    p.prepare_reader_report(t)
    assert t.context_refs["current_project_parties"] == card


def test_party_facts_reach_control_requests_even_before_calculation():
    from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware

    class Request(SimpleNamespace):
        def override(self, **kw):
            return Request(**{**self.__dict__, **kw})

    card = {"observations": [{"role": "buyer", "name": "甲市公共服务中心"}], "risk_verdict": None}
    a = SimpleNamespace(fact_indexes={}, general_quality=True, current_party_facts=card)
    out = CurrentCodeFactsMiddleware(a).project(Request(messages=[]))
    assert "甲市公共服务中心" in json.dumps([m.content for m in out.messages], ensure_ascii=False)


def test_current_roles_are_in_the_actual_final_delegation_reminder():
    from langchain_core.messages import HumanMessage

    from app.experiments.collusion_audit.delegation_transport import DelegationTransport

    class Request(SimpleNamespace):
        def override(self, **kw):
            return Request(**{**self.__dict__, **kw})

    task = SimpleNamespace(action_id="a", task="核对原文", expected_output="原生观察", subagent_type="researcher", context_refs={"current_project_parties": {"observations": [{"role": "buyer", "name": "甲市公共服务中心"}], "bidders": []}})
    out = DelegationTransport(task, enabled=True).project(Request(messages=[HumanMessage(content="真实原文")]))
    assert "本项目采购人：甲市公共服务中心" in out.messages[-1].content
    assert "具体句法插入或义务错位仍可独立核查" in out.messages[-1].content
    assert "Central自主决定" in out.messages[-1].content
