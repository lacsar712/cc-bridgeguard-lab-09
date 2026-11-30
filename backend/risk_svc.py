"""高风险意图旗标 — 旗标阈值册，与铸造写口同窗联检。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, record_change, row_to_dict, rows_to_list
from locks import RISK_MINT_GATE, RISK_MINT_MUTEX, record_contention
from policies import MINT_RISK_THRESHOLD

router = APIRouter(prefix="/api/xchain/risk", tags=["risk"])


class FlagBody(BaseModel):
    flag_code: str = Field(min_length=2, max_length=32)
    intent_id: int | None = None
    level: str = "medium"
    reason: str


@router.get("/flags")
def list_flags(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(conn.execute("SELECT * FROM risk_flags ORDER BY id DESC").fetchall())


@router.get("/threshold")
def get_threshold(user=Depends(current_user)):
    """风控席一次定铸造阈值：对外暴露，供铸写口同窗对照。"""
    return {"mint_threshold": MINT_RISK_THRESHOLD, "blocks_at_levels": ["high", "critical"]}


def _enter_flag_window(conn, user, target: str):
    """旗标升降亦在「风险铸造互斥」临界区内，禁先铸后降旗。"""
    acquired = RISK_MINT_GATE.acquire(blocking=False)
    if not acquired:
        record_contention(conn, RISK_MINT_MUTEX, user["username"], "风控旗标窗口争用")
        conn.commit()
        audit(conn, user["username"], "risk.race_defeat", target, RISK_MINT_MUTEX)
        conn.commit()
        raise HTTPException(409, "风险铸造互斥占用中：风控旗标窗口败阵")
    return acquired


@router.post("/flags")
def raise_flag(body: FlagBody, user=Depends(require_roles("admin"))):
    with connect() as conn:
        if conn.execute("SELECT id FROM risk_flags WHERE flag_code=?", (body.flag_code,)).fetchone():
            raise HTTPException(409, "旗标重复")
        acquired = _enter_flag_window(conn, user, body.flag_code)
        try:
            cur = conn.execute(
                "INSERT INTO risk_flags(flag_code,intent_id,level,reason,status,created_at,cleared_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (body.flag_code, body.intent_id, body.level, body.reason, "open", time.time(), None),
            )
            fid = cur.lastrowid
            # 沿革双写的旗标侧：旗标升降入 change_history，与铸造写口对账。
            record_change(conn, "risk_flags", fid, "status", "", "open", user["username"])
            audit(
                conn,
                user["username"],
                "risk.raise",
                body.flag_code,
                f"threshold={MINT_RISK_THRESHOLD} level={body.level} intent={body.intent_id}",
            )
            conn.commit()
            return row_to_dict(conn.execute("SELECT * FROM risk_flags WHERE id=?", (fid,)).fetchone())
        finally:
            if acquired:
                RISK_MINT_GATE.release()


@router.post("/flags/{flag_id}/clear")
def clear_flag(flag_id: int, user=Depends(require_roles("admin"))):
    """降旗：高风险降旗后，影子铸造草案方可按新版本号升正。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM risk_flags WHERE id=?", (flag_id,)).fetchone()
        if not row:
            raise HTTPException(404, "旗标不存在")
        if row["status"] != "open":
            raise HTTPException(409, "旗标已非在手状态")
        acquired = _enter_flag_window(conn, user, row["flag_code"])
        try:
            conn.execute(
                "UPDATE risk_flags SET status='cleared', cleared_at=? WHERE id=?", (time.time(), flag_id)
            )
            record_change(
                conn, "risk_flags", flag_id, "status", "open", "cleared", user["username"]
            )
            audit(
                conn,
                user["username"],
                "risk.clear",
                row["flag_code"],
                f"threshold={MINT_RISK_THRESHOLD} level={row['level']} intent={row['intent_id']}",
            )
            conn.commit()
            return row_to_dict(conn.execute("SELECT * FROM risk_flags WHERE id=?", (flag_id,)).fetchone())
        finally:
            if acquired:
                RISK_MINT_GATE.release()
