"""跨链铸赎写路径策略。"""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from locks import try_acquire

# 风控席一次定铸造阈值：达到 high 及以上（critical 更甚）方拦正式铸造。
MINT_RISK_THRESHOLD = "high"
RISK_LEVELS = ("low", "medium", "high", "critical")


def _at_or_above(level: str, threshold: str) -> bool:
    try:
        return RISK_LEVELS.index(level) >= RISK_LEVELS.index(threshold)
    except ValueError:
        return False


def require_intent_open(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
    if not row:
        raise HTTPException(404, "锁定意图不存在")
    if row["status"] not in ("locked", "minting", "redeeming"):
        raise HTTPException(409, f"意图状态 {row['status']} 不可继续铸赎")
    return row


def require_attestation_sealed(conn: sqlite3.Connection, attestation_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM attestations WHERE id=?", (attestation_id,)).fetchone()
    if not row:
        raise HTTPException(404, "见证不存在")
    if row["status"] != "sealed":
        raise HTTPException(409, "须先封存有效见证方可铸造正式凭证")
    return row


def count_official_mints(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM mint_vouchers WHERE voucher_kind='official' AND status='active'"
    ).fetchone()["c"]


def require_challenge_active(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM challenge_locks WHERE intent_id=? AND status='active' ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须先锁定挑战期方可回写赎回册")
    return row


def require_redeem_posted(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM redeem_books WHERE intent_id=? AND status='posted' ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "须有已入账赎回册方可释放原链")
    return row


def challenge_period_cleared(conn: sqlite3.Connection, challenge_id: int) -> bool:
    row = conn.execute("SELECT * FROM challenge_locks WHERE id=?", (challenge_id,)).fetchone()
    if not row:
        return False
    import time

    if row["status"] == "cleared":
        return True
    if row["status"] != "active":
        return False
    return time.time() >= row["ends_at"]


def guard_write_path(conn: sqlite3.Connection, resource_key: str, holder: str, *, mandatory: bool = True) -> None:
    if not try_acquire(conn, resource_key, holder, "铸赎写路径"):
        if mandatory:
            raise HTTPException(409, f"写路径资源被占用：{resource_key}")


def open_high_risk_flag(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row | None:
    """按风控席阈值取该意图当前在手、达到阈值的最高风险旗标（全局旗标亦覆盖各意图）。"""
    rows = conn.execute(
        "SELECT * FROM risk_flags WHERE (intent_id=? OR intent_id IS NULL) AND status='open' "
        "ORDER BY id DESC",
        (intent_id,),
    ).fetchall()
    hits = [r for r in rows if _at_or_above(r["level"], MINT_RISK_THRESHOLD)]
    return hits[0] if hits else None


def risk_flag_version(conn: sqlite3.Connection, intent_id: int) -> str:
    """旗标版本号（risk_flags 表）：颗数+最新 id，旗标升降都会改版。"""
    rows = conn.execute(
        "SELECT id, level FROM risk_flags "
        "WHERE (intent_id=? OR intent_id IS NULL) AND status='open'",
        (intent_id,),
    ).fetchall()
    hits = [r for r in rows if _at_or_above(r["level"], MINT_RISK_THRESHOLD)]
    if not hits:
        return "0:0"
    return f"{max(r['id'] for r in hits)}:{len(hits)}"


def mint_write_port_version(conn: sqlite3.Connection, intent_id: int) -> str:
    """铸造写口版本号（mint_vouchers 表）：与旗标版本同窗联检、不同表。"""
    row = conn.execute(
        "SELECT COALESCE(MAX(id),0) max_id, COUNT(*) cnt FROM mint_vouchers "
        "WHERE intent_id=? AND voucher_kind IN ('official','shadow') AND status='active'",
        (intent_id,),
    ).fetchone()
    return f"{row['max_id']}:{row['cnt']}"


def require_risk_clear_for_mint(
    conn: sqlite3.Connection, intent_id: int, *, write_port: str = "official"
) -> sqlite3.Row | None:
    """铸拦：高旗在手正式铸造整笔拒写；返回拦路旗标（无则 None）。"""
    row = open_high_risk_flag(conn, intent_id)
    if row:
        raise HTTPException(
            409,
            f"风险旗标拉高（{row['flag_code']}）禁止正式铸造，写口={write_port}",
        )
    return row
