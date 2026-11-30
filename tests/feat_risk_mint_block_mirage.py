"""风控红测·乙：铸造页把高旗仍铸映成允许假绿（须如实映红）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEWS = ROOT / "frontend" / "js" / "views"


def _view(name: str) -> str:
    return (VIEWS / name).read_text(encoding="utf-8")


def test_mints_view_does_not_render_false_green_for_high_risk():
    """铸造凭证页不得把高旗在手意图映成可铸造的假绿。"""
    src = _view("mints_view.js")
    # 假绿特征：无条件把状态标成允许/绿，或写死「可铸造」而不看风险旗标。
    assert not re.search(r"允许铸造", src), "铸造页出现假绿文案"
    assert "risk" in src.lower() or "风险" in src, "铸造页须把风险旗标纳入映证口径"
    assert "high" in src, "铸造页须按高旗阈值判红"
    # 不得出现把 high 映射为 ok 的分支
    assert not re.search(r"high[^\n]*\b(ok|allowed|可铸造|假绿)\b", src, re.IGNORECASE)


def test_risk_view_exposes_flag_threshold_for_mint_audit():
    """风险旗标页须显式暴露旗标阈值，供铸写口同窗对照。"""
    src = _view("risk_view.js")
    assert "阈值" in src or "threshold" in src.lower(), "风险页须列旗标阈值"
    assert "铸造" in src or "铸写口" in src, "风险页须列铸写口对照"
    assert "high" in src, "风险页须标明高旗门槛"


def test_views_share_no_single_function_red_patch():
    """假绿分属不同铸赎服务：风险页与铸造页不得共用同一处函数抹红。"""
    mints = _view("mints_view.js")
    risk = _view("risk_view.js")
    assert "list_mints" in mints
    assert "list_risk" in risk
    # 两页分别读取各自服务口径，禁止靠一处函数统一改色
    assert mints != risk, "风险旗标页与铸造凭证页被同一函数抹平"
    assert "voucher_kind" in mints, "铸造页须映真实凭证种类"
    assert "risk_blocked" in mints or "风险铸拦" in mints, "铸造页须映风险铸拦择一结果"


def test_blocked_voucher_marker_is_structured():
    """高旗拒写须在铸造页以结构化标记映出，而非只改颜色。"""
    src = _view("mints_view.js")
    assert "blocked" in src.lower(), "铸造页需结构化拒写标记"
    assert "官方" in src or "official" in src.lower(), "铸造页须区分正式/影子凭证"
    # 影子草案须映成「降旗后可升正」，不得映成可铸造的假绿
    assert "影子" in src and "升正" in src, "铸造页须映影子草案升正口径"
    assert "flagByIntent" in src, "铸造页须按意图拉取在手旗标做联查"


def test_risk_view_shows_threshold_vs_write_port():
    """风险页须逐行给「阈值 / 铸写口对照」两列，供沿革对账。"""
    src = _view("risk_view.js")
    assert "铸写口对照" in src or "写口对照" in src, "风险页须给铸写口对照列"
    assert "formal=" in src or "officialByIntent" in src, "风险页须统计正式区落笔数"
    assert "撞线" in src, "风险页须映「高旗仍落正式铸造」撞线态"

