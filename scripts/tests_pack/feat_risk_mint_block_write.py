"""风控红测·甲：风险旗标拉高后仍落正式铸造（须整笔拒写回滚）。"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

import db as dbmod  # noqa: E402
from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    dbmod.DB_PATH = ROOT / "data" / "test_feat_risk_mint_block_write.db"
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def login(client, user="operator", password="mint123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _tag():
    return str(int(time.time() * 1000))


def make_mintable_intent(client, h):
    tag = _tag()
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-RMK-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "1000000000000000000",
            "depositor": "0xrisk",
        },
    ).json()
    assert client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h).status_code == 200
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-RMK-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xsealed",
        },
    ).json()
    assert client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h).status_code == 200
    return intent, wit


def raise_high_flag(client, admin_h, intent_id, level="high"):
    tag = _tag()
    r = client.post(
        "/api/xchain/risk/flags",
        headers=admin_h,
        json={
            "flag_code": f"RSK-RMK-{tag}",
            "intent_id": intent_id,
            "level": level,
            "reason": "风险旗标拉高",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def count_official(client, h):
    return sum(
        1
        for x in client.get("/api/xchain/mint-vouchers", headers=h).json()
        if x.get("voucher_kind") == "official" and x.get("status") == "active"
    )


def test_high_flag_blocks_official_mint(client):
    """失败测甲：风险高旗在手，正式铸造必须整笔拒写且正式凭证零增。"""
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h)
    flag = raise_high_flag(client, admin_h, intent["id"], level="high")

    n0 = count_official(client, h)
    r = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-RMK-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 409, r.text
    assert flag["level"] == "high"
    assert count_official(client, h) == n0, "高旗仍落正式铸造，正式区须零增"

    intent_after = client.get(f"/api/xchain/lock-intents/{intent['id']}", headers=h).json()
    assert intent_after["status"] == "locked", "整笔回滚后锁定意图不得推进到 minting"


def test_high_flag_refusal_audited_with_threshold_and_write_port(client):
    """拒写须留旗标阈值与铸写口对照，供沿革对账。"""
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h)
    raise_high_flag(client, admin_h, intent["id"], level="high")
    r = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-RMK-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 409, r.text
    audit_rows = client.get("/api/audit", headers=admin_h, params={"action": "mint"}).json()
    refusal = [a for a in audit_rows if a["action"] == "mint.blocked"]
    assert refusal, "高旗拒写须落审计留痕"
    detail = refusal[0]["detail"]
    assert "high" in detail, "拒写留痕须含旗标阈值"
    assert "official" in detail, "拒写留痕须含铸写口对照"


def test_low_flag_does_not_block_official_mint(client):
    """低风险旗标不拦正式铸造（阈值只由风控席定）。"""
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h)
    raise_high_flag(client, admin_h, intent["id"], level="low")
    r = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-RMK-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["voucher_kind"] == "official"


def test_critical_flag_also_blocks(client):
    """阈值以上（critical 更甚于 high）同样禁正式铸造。"""
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h)
    raise_high_flag(client, admin_h, intent["id"], level="critical")
    n0 = count_official(client, h)
    r = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-RMK-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 409, r.text
    assert count_official(client, h) == n0


def test_flag_version_skew_rolls_back_whole_write(client, monkeypatch):
    """甲路径乐观锁：写口落笔后旗标版本变号，须整笔回滚、正式区零增。"""
    import mints_svc

    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h)
    n0 = count_official(client, h)

    real = mints_svc.risk_flag_version
    calls = {"n": 0}

    def skewed_flag_version(conn, intent_id):
        if intent_id == intent["id"]:
            calls["n"] += 1
            if calls["n"] == 1:
                return real(conn, intent_id)
            return "skew:1"  # 窗口内被升降，版本号对不上
        return real(conn, intent_id)

    monkeypatch.setattr(mints_svc, "risk_flag_version", skewed_flag_version)
    r = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": f"MVT-RMK-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 409, r.text
    assert count_official(client, h) == n0, "版本号漂移后正式区须零增（整笔回滚）"
    intent_after = client.get(f"/api/xchain/lock-intents/{intent['id']}", headers=h).json()
    assert intent_after["status"] == "locked", "回滚后意图状态不得推进"

