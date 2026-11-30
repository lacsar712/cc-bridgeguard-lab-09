"""目标链铸造凭证 — 正式证须先封存见证；风险高旗禁止正式铸造。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import RISK_MINT_GATE, RISK_MINT_MUTEX, record_contention
from policies import (
    MINT_RISK_THRESHOLD,
    count_official_mints,
    mint_write_port_version,
    open_high_risk_flag,
    require_attestation_sealed,
    risk_flag_version,
)

router = APIRouter(prefix="/api/xchain/mint-vouchers", tags=["mint-vouchers"])


class MintBody(BaseModel):
    voucher_code: str = Field(min_length=2, max_length=40)
    intent_id: int
    attestation_id: int
    dst_chain_id: int
    minted_amount: str = "0"
    note: str = ""


@router.get("")
def list_vouchers(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT m.*, i.intent_code FROM mint_vouchers m "
                "JOIN lock_intents i ON i.id=m.intent_id ORDER BY m.id DESC"
            ).fetchall()
        )


@router.get("/{voucher_id}")
def get_voucher(voucher_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM mint_vouchers WHERE id=?", (voucher_id,)).fetchone()
        if not row:
            raise HTTPException(404, "凭证不存在")
        return row_to_dict(row)


@router.post("/official")
def mint_official(body: MintBody, user=Depends(require_roles("operator", "admin"))):
    with connect() as conn:
        # 风控铸拦临界区：旗标版本号与铸造写口同窗联检（同检不同表）。
        acquired = RISK_MINT_GATE.acquire(blocking=False)
        if not acquired:
            record_contention(conn, RISK_MINT_MUTEX, user["username"], "风险铸造互斥争用")
            conn.commit()
            audit(conn, user["username"], "mint.race_defeat", body.voucher_code, RISK_MINT_MUTEX)
            conn.commit()
            raise HTTPException(409, "风险铸造互斥占用中：败阵会话不记成功")
        try:
            flag_version = risk_flag_version(conn, body.intent_id)
            port_version = mint_write_port_version(conn, body.intent_id)
            flag = open_high_risk_flag(conn, body.intent_id)
            if flag:
                # 甲路径：高旗在手 → 正式铸造整笔回滚，正式区禁止落笔。
                audit(
                    conn,
                    user["username"],
                    "mint.blocked",
                    body.voucher_code,
                    f"threshold={MINT_RISK_THRESHOLD} flag={flag['flag_code']} "
                    f"flag_version={flag_version} write_port=official port_version={port_version}",
                )
                conn.commit()
                raise HTTPException(
                    409,
                    f"风险旗标拉高（{flag['flag_code']}，阈值 {MINT_RISK_THRESHOLD}）"
                    "禁止正式铸造；正式区零增",
                )

            before = count_official_mints(conn)
            att = require_attestation_sealed(conn, body.attestation_id)
            if att["intent_id"] != body.intent_id:
                raise HTTPException(409, "见证与锁定意图不匹配")
            if conn.execute("SELECT id FROM mint_vouchers WHERE voucher_code=?", (body.voucher_code,)).fetchone():
                raise HTTPException(409, "凭证号重复")
            intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (body.intent_id,)).fetchone()
            if not intent or intent["status"] not in ("locked", "minting"):
                raise HTTPException(409, "锁定意图状态不允许铸造")
            cur = conn.execute(
                "INSERT INTO mint_vouchers(voucher_code,intent_id,attestation_id,voucher_kind,status,dst_chain_id,"
                "minted_amount,minted_at,minted_by,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    body.voucher_code,
                    body.intent_id,
                    body.attestation_id,
                    "official",
                    "active",
                    body.dst_chain_id,
                    body.minted_amount or intent["amount_wei"],
                    time.time(),
                    user["username"],
                    body.note,
                ),
            )
            vid = cur.lastrowid
            after = count_official_mints(conn)
            if after != before + 1:
                conn.rollback()
                raise HTTPException(500, "正式凭证计数异常")
            # 乐观锁：写口落笔后复检旗标版本号，旗标若在窗口内被升降则整笔回滚。
            if risk_flag_version(conn, body.intent_id) != flag_version:
                conn.rollback()
                audit(
                    conn,
                    user["username"],
                    "mint.blocked",
                    body.voucher_code,
                    f"threshold={MINT_RISK_THRESHOLD} flag_version_skew "
                    f"expected={flag_version} write_port=official port_version={port_version}",
                )
                conn.commit()
                raise HTTPException(409, "旗标版本号在铸造窗口内变更，正式铸造整笔回滚")
            conn.execute("UPDATE lock_intents SET status='minting' WHERE id=?", (body.intent_id,))
            audit(
                conn,
                user["username"],
                "mint.official",
                body.voucher_code,
                f"flag_version={flag_version} write_port=official port_version={port_version}",
            )
            record_change(conn, "mint_vouchers", vid, "voucher_kind", "", "official", user["username"])
            conn.commit()
            return get_voucher(vid, user)
        finally:
            if acquired:
                RISK_MINT_GATE.release()


@router.post("/shadow")
def mint_shadow(body: MintBody, user=Depends(require_roles("operator", "admin"))):
    """乙路径预留：高风险只许影子铸造意图草案，不落正式区。"""
    with connect() as conn:
        if conn.execute("SELECT id FROM mint_vouchers WHERE voucher_code=?", (body.voucher_code,)).fetchone():
            raise HTTPException(409, "凭证号重复")
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (body.intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "锁定意图不存在")
        cur = conn.execute(
            "INSERT INTO mint_vouchers(voucher_code,intent_id,attestation_id,voucher_kind,status,dst_chain_id,"
            "minted_amount,minted_at,minted_by,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                body.voucher_code,
                body.intent_id,
                body.attestation_id,
                "shadow",
                "draft",
                body.dst_chain_id,
                body.minted_amount,
                time.time(),
                user["username"],
                body.note,
            ),
        )
        conn.commit()
        return get_voucher(cur.lastrowid, user)


@router.post("/shadow/{voucher_id}/promote")
def promote_shadow(voucher_id: int, body: MintBody, user=Depends(require_roles("operator", "admin"))):
    """乙路径：降旗后以新版本号覆盖写入，影子草案升正为正式凭证。"""
    with connect() as conn:
        acquired = RISK_MINT_GATE.acquire(blocking=False)
        if not acquired:
            record_contention(conn, RISK_MINT_MUTEX, user["username"], "风险铸造互斥争用")
            conn.commit()
            audit(conn, user["username"], "mint.race_defeat", body.voucher_code, RISK_MINT_MUTEX)
            conn.commit()
            raise HTTPException(409, "风险铸造互斥占用中：败阵会话不记成功")
        try:
            row = conn.execute(
                "SELECT * FROM mint_vouchers WHERE id=? AND voucher_kind='shadow' AND status='draft'",
                (voucher_id,),
            ).fetchone()
            if not row:
                raise HTTPException(409, "无可升正的影子铸造草案")
            flag = open_high_risk_flag(conn, row["intent_id"])
            if flag:
                # 旗标未降不可升正，禁止先铸后补。
                audit(
                    conn,
                    user["username"],
                    "mint.promote_blocked",
                    body.voucher_code,
                    f"threshold={MINT_RISK_THRESHOLD} flag={flag['flag_code']} "
                    f"flag_version={risk_flag_version(conn, row['intent_id'])} "
                    f"write_port=official port_version={mint_write_port_version(conn, row['intent_id'])}",
                )
                conn.commit()
                raise HTTPException(409, "风险旗标未降，影子草案禁止升正")
            att = require_attestation_sealed(conn, row["attestation_id"])
            if att["intent_id"] != row["intent_id"]:
                raise HTTPException(409, "见证与锁定意图不匹配")
            # 新版本号：升正写口另起正式凭证（不走 INSERT 落笔）。
            flag_version = risk_flag_version(conn, row["intent_id"])
            port_version = mint_write_port_version(conn, row["intent_id"])
            cur = conn.execute(
                "INSERT INTO mint_vouchers(voucher_code,intent_id,attestation_id,voucher_kind,status,dst_chain_id,"
                "minted_amount,minted_at,minted_by,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    body.voucher_code,
                    row["intent_id"],
                    row["attestation_id"],
                    "official",
                    "active",
                    row["dst_chain_id"],
                    row["minted_amount"],
                    time.time(),
                    user["username"],
                    body.note or "影子升正",
                ),
            )
            video = cur.lastrowid
            # 乐观锁：升正前复检旗标版本号，未降旗中途改版则整笔回滚。
            if risk_flag_version(conn, row["intent_id"]) != flag_version:
                conn.rollback()
                audit(
                    conn,
                    user["username"],
                    "mint.promote_blocked",
                    body.voucher_code,
                    f"threshold={MINT_RISK_THRESHOLD} flag_version_skew "
                    f"expected={flag_version} write_port=official port_version={port_version}",
                )
                conn.commit()
                raise HTTPException(409, "旗标版本号在升正窗口内变更，整笔回滚")
            conn.execute("UPDATE mint_vouchers SET status='voided' WHERE id=?", (voucher_id,))
            conn.execute("UPDATE lock_intents SET status='minting' WHERE id=?", (row["intent_id"],))
            audit(
                conn,
                user["username"],
                "mint.promote",
                body.voucher_code,
                f"from_shadow={voucher_id} flag_version={flag_version} "
                f"write_port=official port_version={port_version}",
            )
            record_change(conn, "mint_vouchers", video, "voucher_kind", "shadow", "official", user["username"])
            conn.commit()
            return get_voucher(video, user)
        finally:
            if acquired:
                RISK_MINT_GATE.release()
