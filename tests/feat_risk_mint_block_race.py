"""风控红测·丙：双请求抢「风险铸造互斥」无锁双成（须一成一败留争用痕）。"""
from __future__ import annotations

import os
import time
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

import db as dbmod  # noqa: E402
from app import app  # noqa: E402

RACE_KEY = "风险铸造互斥"


@pytest.fixture(scope="module")
def client():
    dbmod.DB_PATH = ROOT / "data" / "test_feat_risk_mint_block_race.db"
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
            "intent_code": f"INT-RMR-{tag}",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "1000000000000000000",
            "depositor": "0xrace",
        },
    ).json()
    assert client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h).status_code == 200
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={
            "witness_code": f"WIT-RMR-{tag}",
            "intent_id": intent["id"],
            "relayer_id": 1,
            "proof_digest": "0xrace",
        },
    ).json()
    assert client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h).status_code == 200
    return intent, wit


def test_double_request_risk_mint_mutex_single_winner(client):
    """两会话同抢风险铸造互斥：只许一成一败，败方留争用痕不记成功。"""
    h1 = login(client)
    h2 = login(client)
    intent, wit = make_mintable_intent(client, h1)

    results = {}

    def do_mint(name, h):
        r = client.post(
            "/api/xchain/mint-vouchers/official",
            headers=h,
            json={
                "voucher_code": f"MVT-RMR-{name}-{_tag()}",
                "intent_id": intent["id"],
                "attestation_id": wit["id"],
                "dst_chain_id": 2,
            },
        )
        results[name] = r

    threads = [
        threading.Thread(target=do_mint, args=("a", h1)),
        threading.Thread(target=do_mint, args=("b", h2)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    codes = sorted(r.status_code for r in results.values())
    assert codes.count(200) == 1, f"风险铸造互斥无锁双成：{codes}"
    assert 409 in codes, f"败阵会话须 409：{codes}"
    assert codes.count(200) != 2, "双成即无锁"

    # 胜方仅一条正式凭证
    official = [
        x
        for x in client.get("/api/xchain/mint-vouchers", headers=h1).json()
        if x.get("intent_id") == intent["id"]
        and x.get("voucher_kind") == "official"
        and x.get("status") == "active"
    ]
    assert len(official) == 1, f"正式区不得双落：{len(official)}"

    # 争用痕：lock_events 留「风险铸造互斥」争用失败记录
    lock_events = client.get("/api/locks", headers=h1).json()
    contention = [
        e
        for e in lock_events
        if e.get("resource_key") == RACE_KEY and e.get("action") in ("contend", "deny")
    ]
    assert contention, "败阵会话须留「风险铸造互斥」争用痕"
    audit_rows = client.get("/api/audit", headers=h1).json()
    assert any(a["action"] == "mint.race_defeat" for a in audit_rows), "争用败阵须落审计且不记成功"


def test_high_flag_mint_never_double_writes_under_race(client):
    """高旗在手时并发双请求：正式区仍须零增。"""
    h1 = login(client)
    h2 = login(client)
    admin_h = login(client, "admin", "bridge123")
    intent, wit = make_mintable_intent(client, h1)
    client.post(
        "/api/xchain/risk/flags",
        headers=admin_h,
        json={
            "flag_code": f"RSK-RMR-{_tag()}",
            "intent_id": intent["id"],
            "level": "high",
            "reason": "并发高旗",
        },
    )
    n0 = sum(
        1
        for x in client.get("/api/xchain/mint-vouchers", headers=h1).json()
        if x.get("voucher_kind") == "official" and x.get("status") == "active"
    )
    results = {}

    def do_mint(name, h):
        r = client.post(
            "/api/xchain/mint-vouchers/official",
            headers=h,
            json={
                "voucher_code": f"MVT-RMR2-{name}-{_tag()}",
                "intent_id": intent["id"],
                "attestation_id": wit["id"],
                "dst_chain_id": 2,
            },
        )
        results[name] = r

    threads = [
        threading.Thread(target=do_mint, args=("a", h1)),
        threading.Thread(target=do_mint, args=("b", h2)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(r.status_code == 409 for r in results.values()), "高旗并发不得有任何正式落笔"
    n1 = sum(
        1
        for x in client.get("/api/xchain/mint-vouchers", headers=h1).json()
        if x.get("voucher_kind") == "official" and x.get("status") == "active"
    )
    assert n1 == n0, "高旗并发后正式区须零增"
