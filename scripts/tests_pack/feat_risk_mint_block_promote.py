"""风控红测·乙补：影子草案（高风险）→降旗→新版本升正；未降禁升正。"""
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
    dbmod.DB_PATH = ROOT / "data" / "test_feat_risk_mint_block_promote.db"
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


def make_sealed_intent(client, h):
    tag = _tag()
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": f"INT-RMP-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "1000000000000000000",
            "depositor": "0xpromote",
        },
    ).json()
    assert client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h).status_code == 200
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-RMP-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xpromote",
        },
    ).json()
    assert client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h).status_code == 200
    return intent, wit


def raise_flag(client, admin_h, intent_id, level="high"):
    r = client.post(
        "/api/xchain/risk/flags",
        headers=admin_h,
        json={
            "flag_code": f"RSK-RMP-{_tag()}",
            "intent_id": intent_id,
            "level": level,
            "reason": "升正路径",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def count_official_by_intent(client, h, intent_id):
    return sum(
        1
        for x in client.get("/api/xchain/mint-vouchers", headers=h).json()
        if x.get("intent_id") == intent_id
        and x.get("voucher_kind") == "official"
        and x.get("status") == "active"
    )


def test_shadow_always_draft_and_never_formal(client):
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_sealed_intent(client, h)
    raise_flag(client, admin_h, intent["id"], level="high")
    tf = client.get("/api/xchain/risk/threshold", headers=h).json()
    assert tf["mint_threshold"] == "high"

    r = client.post(
        "/api/xchain/mint-vouchers/shadow",
        headers=h,
        json={
            "voucher_code": f"MVT-RMP-D-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["voucher_kind"] == "shadow"
    assert r.json()["status"] == "draft", "影只许草案，禁先铸"
    assert count_official_by_intent(client, h, intent["id"]) == 0


def test_shadow_cannot_promote_while_high_flag(client):
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_sealed_intent(client, h)
    flag = raise_flag(client, admin_h, intent["id"], level="high")
    shadow = client.post(
        "/api/xchain/mint-vouchers/shadow",
        headers=h,
        json={
            "voucher_code": f"MVT-RMP-B-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    r = client.post(
        f"/api/xchain/mint-vouchers/shadow/{shadow['id']}/promote",
        headers=h,
        json={
            "voucher_code": f"MVT-RMP-P0-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 409, r.text
    assert count_official_by_intent(client, h, intent["id"]) == 0
    audits = client.get("/api/audit", headers=admin_h, params={"action": "mint"}).json()
    assert any(
        a["action"] == "mint.promote_blocked" and flag["flag_code"] in a["detail"] for a in audits
    ), "未降旗升正须落拦路留痕"


def test_clear_flag_then_promote_succeeds(client):
    h = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_sealed_intent(client, h)
    flag = raise_flag(client, admin_h, intent["id"], level="high")
    shadow = client.post(
        "/api/xchain/mint-vouchers/shadow",
        headers=h,
        json={
            "voucher_code": f"MVT-RMP-S-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    cleared = client.post(f"/api/xchain/risk/flags/{flag['id']}/clear", headers=admin_h)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status"] == "cleared"

    r = client.post(
        f"/api/xchain/mint-vouchers/shadow/{shadow['id']}/promote",
        headers=h,
        json={
            "voucher_code": f"MVT-RMP-P1-{_tag()}",
            "intent_id": intent["id"],
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["voucher_kind"] == "official"
    assert r.json()["status"] == "active"
    assert count_official_by_intent(client, h, intent["id"]) == 1
    # 老影子草案置 voided，正式区不得双落。
    old = client.get(f"/api/xchain/mint-vouchers/{shadow['id']}", headers=h).json()
    assert old["status"] == "voided"
    # 沿革双写：旗标侧与铸写口侧均入 change_history，供对账。
    hist = client.get("/api/history/timeline", headers=h).json()["changes"]
    assert any(c["entity_type"] == "risk_flags" for c in hist), "旗标升降须入沿革"
    assert any(
        c["entity_type"] == "mint_vouchers"
        and c["new_value"] == "official"
        and c["entity_id"] == r.json()["id"]
        for c in hist
    ), "升正须入沿革对账"
