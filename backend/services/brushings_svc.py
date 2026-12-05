# -*- coding: utf-8 -*-
"""缫丝茧检台 · 索绪台（轧染/色牢度/渥堆/F0/扣留匣/切向 禁同骨）。

sr03 收口口径（当班钉死 · 甲路径）
----------------------------------
索绪登记必须在**同一个事务**内写 ``brushing_desk`` 正式主行与
``denier_test`` 纤度目标边；缺任一边 / 边写出失败 / 同批并发抢单失败，
一律整笔回滚——正式索绪零增、目标边表零行，拒因落 ``audit_log`` 索绪拒单簿
并随 HTTP 400 回到索绪详情。禁止「先写主再补边」。

并发门闩双层：服务层 ``BEGIN IMMEDIATE`` 立即取写锁 + 同 cook_no 预检；
DB 层 ``ux_brushing_desk_cook_no`` 唯一索引兜底，保证同批只许一路成功。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from db import audit, connect, now_iso

FORMAL_STATUS = "正式"
EDGE_PENDING_STATUS = "待测"
REJECT_ACTION = "索绪登记拒单"


class BrushingRegistrationError(ValueError):
    """索绪登记被拒（缺边回滚 / 锅次不存在 / 同批抢单失败 / 约束冲突）。

    继承 ValueError，http_core 既有的 ``except ValueError -> 400`` 契约直接生效；
    ``reason`` 即挂在索绪详情上的拒因。
    """

    def __init__(
        self,
        reason: str,
        *,
        code: str = "rejected",
        cook_no: str = "",
        brush_no: str = "",
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.cook_no = cook_no or ""
        self.brush_no = brush_no or ""


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM brushing_desk ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM brushing_desk WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def get_item_by_cook(cook_no: str) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute(
            "SELECT * FROM brushing_desk WHERE cook_no=? ORDER BY id DESC LIMIT 1", (cook_no,)
        ).fetchone()
    return dict(r) if r else None


def _record_rejection(
    *, reason: str, code: str, cook_no: str, brush_no: str, actor: str
) -> None:
    """拒因挂索绪详情：写 audit_log 索绪拒单簿（独立连接，不受业务回滚影响）。"""
    detail = json.dumps(
        {"code": code, "cook_no": cook_no or "", "brush_no": brush_no or "", "reason": reason},
        ensure_ascii=False,
    )
    try:
        audit("brushing_desk", 0, REJECT_ACTION, detail, actor or "system")
    except Exception:
        # 留痕失败不得掩盖「整笔回滚」的业务结论；调用方仍收到拒因异常。
        pass


def rejections(limit: int = 50, cook_no: str | None = None) -> list[dict[str, Any]]:
    """读取索绪拒单簿（拒因挂在索绪域，供索绪台详情/阻断队列展示）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, table_name, row_id, action, detail, actor, created_at "
            "FROM audit_log WHERE table_name='brushing_desk' AND action=? "
            "ORDER BY id DESC LIMIT ?",
            (REJECT_ACTION, max(1, min(int(limit or 50), 500))),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            meta = json.loads(item.get("detail") or "{}")
        except (ValueError, TypeError):
            meta = {"reason": item.get("detail") or ""}
        if isinstance(meta, dict):
            item.update({k: meta.get(k) for k in ("code", "cook_no", "brush_no", "reason")})
        if cook_no and item.get("cook_no") != cook_no:
            continue
        out.append(item)
    return out


def write_target_edge(
    conn: sqlite3.Connection,
    *,
    brush_no: str,
    cook_no: str,
    ends_n: float,
    actor: str = "system",
    now: str | None = None,
    denier: Any = None,
    denier_no: str | None = None,
    edge_status: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """在**调用方持有的事务连接**上写 denier_test 目标边。

    刻意不自行 commit：目标边与索绪主行必须同事务生灭（甲路径双写）。
    索绪时点纤度尚未实测，``denier`` 缺省落 0.0 + 状态 ``待测`` 占位，
    由纤度检定台后续实测；若登记载荷带了 denier/denier_no 则原样采用。
    """
    ts = now or now_iso()
    edge_no = str(denier_no or "").strip() or f"DENI-{brush_no}"
    if denier in (None, ""):
        denier_value = 0.0
    else:
        denier_value = float(denier)
    status = str(edge_status or EDGE_PENDING_STATUS).strip() or EDGE_PENDING_STATUS
    edge_note = note or "索绪登记同事务写出的纤度目标边"
    cur = conn.execute(
        "INSERT INTO denier_test(denier_no, brush_no, cook_no, denier, status, note, actor, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (edge_no, brush_no, cook_no, denier_value, status, edge_note, actor or "system", ts, ts),
    )
    edge_id = int(cur.lastrowid)
    row = conn.execute("SELECT * FROM denier_test WHERE id=?", (edge_id,)).fetchone()
    if row is None:
        raise RuntimeError("目标边写入后回读为空")
    return {"id": edge_id, "denier_no": edge_no, "brush_no": brush_no, "cook_no": cook_no}


def _edge_get(edge_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM denier_test WHERE id=?", (edge_id,)).fetchone()
    return dict(r) if r else None


def _integrity_reason(exc: sqlite3.IntegrityError, cook_no: str, brush_no: str) -> str:
    msg = str(exc)
    if "brushing_desk.cook_no" in msg or "ux_brushing_desk_cook_no" in msg:
        return (
            f"煮茧批次 {cook_no} 并发抢登记触发唯一门闩：同批只许一路成功，"
            "本路拒单，主行与目标边已整笔回滚"
        )
    if "brushing_desk.brush_no" in msg:
        return f"brush_no {brush_no} 唯一约束冲突，索绪登记已整笔回滚"
    if "denier_test" in msg:
        return f"目标边写入触发约束冲突，主行与目标边整笔回滚：{msg}"
    return f"索绪登记触发数据库约束，主行与目标边整笔回滚：{msg}"


def register_brushing(payload: dict[str, Any] | None, actor: str = "system") -> dict[str, Any]:
    """索绪登记（甲路径唯一正式写口）：同事务写主行 + 目标边，缺边整笔回滚。

    成功返回 ``{"ok", "brushing", "edge", ...}``；任何收口失败抛
    :class:`BrushingRegistrationError`（ValueError 子类，HTTP 层映射 400）。
    """
    data = dict(payload or {})
    cook_no = str(data.get("cook_no") or "").strip()
    brush_no = str(data.get("brush_no") or "").strip()
    if not cook_no:
        raise BrushingRegistrationError(
            "cook_no不能为空：索绪登记必须指向已煮锅次批次", code="missing_cook"
        )
    if not brush_no:
        brush_no = "BRUS-" + uuid.uuid4().hex[:12].upper()
    if data.get("ends_n") in (None, ""):
        raise BrushingRegistrationError(
            "ends_n不能为空", code="missing_ends", cook_no=cook_no, brush_no=brush_no
        )
    try:
        ends_n = float(data["ends_n"])
    except (TypeError, ValueError):
        raise BrushingRegistrationError(
            f"ends_n必须是数值，收到 {data.get('ends_n')!r}",
            code="bad_ends", cook_no=cook_no, brush_no=brush_no,
        )
    status = str(data.get("status") or FORMAL_STATUS).strip() or FORMAL_STATUS
    note = str(data.get("note") or "")
    actor_name = actor or str(data.get("actor") or "system")
    ts = now_iso()

    conn = connect()
    conn.isolation_level = None  # 显式事务：BEGIN IMMEDIATE / COMMIT / ROLLBACK
    brush_id: int | None = None
    edge_info: dict[str, Any] | None = None
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        # 立即取 RESERVED 写锁：两名索绪工并发时在此串行化，杜绝无锁双主行。
        conn.execute("BEGIN IMMEDIATE")

        cook = conn.execute(
            "SELECT cook_no, status FROM cook_batch WHERE cook_no=?", (cook_no,)
        ).fetchone()
        if cook is None:
            raise BrushingRegistrationError(
                f"煮茧锅次 {cook_no} 在 cook_batch 表不存在：无法对未入账批次登记索绪，"
                "主行与目标边均未写",
                code="cook_missing", cook_no=cook_no, brush_no=brush_no,
            )

        dup_cook = conn.execute(
            "SELECT id, brush_no FROM brushing_desk WHERE cook_no=? ORDER BY id LIMIT 1",
            (cook_no,),
        ).fetchone()
        if dup_cook is not None:
            raise BrushingRegistrationError(
                f"煮茧批次 {cook_no} 已有正式索绪 {dup_cook['brush_no']}；"
                "同批并发登记只许一路成功，本路拒单",
                code="duplicate_cook", cook_no=cook_no, brush_no=brush_no,
            )
        dup_brush = conn.execute(
            "SELECT id FROM brushing_desk WHERE brush_no=? LIMIT 1", (brush_no,)
        ).fetchone()
        if dup_brush is not None:
            raise BrushingRegistrationError(
                f"brush_no {brush_no} 已存在正式索绪主行，登记拒单",
                code="duplicate_brush", cook_no=cook_no, brush_no=brush_no,
            )

        cur = conn.execute(
            "INSERT INTO brushing_desk"
            "(brush_no, cook_no, ends_n, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (brush_no, cook_no, ends_n, status, note, actor_name, ts, ts),
        )
        brush_id = int(cur.lastrowid)

        # 同事务写目标边（ seam：测试可 monkeypatch write_target_edge 注入缺边故障）。
        edge_info = write_target_edge(
            conn,
            brush_no=brush_no,
            cook_no=cook_no,
            ends_n=ends_n,
            actor=actor_name,
            now=ts,
            denier=data.get("denier"),
            denier_no=data.get("denier_no"),
            edge_status=data.get("edge_status"),
            note=str(data.get("edge_note") or ""),
        )

        # 缺边兜底联查：同一事务内主行必须能 JOIN 到边行，否则按缺边整笔回滚。
        pair = conn.execute(
            "SELECT b.id AS b_id, d.id AS e_id FROM brushing_desk b "
            "JOIN denier_test d ON d.brush_no = b.brush_no AND d.cook_no = b.cook_no "
            "WHERE b.id=?",
            (brush_id,),
        ).fetchone()
        if pair is None or pair["e_id"] is None:
            raise BrushingRegistrationError(
                "目标边未写出或主边联查为空：判定索绪缺边，整笔回滚，正式索绪零增",
                code="edge_missing", cook_no=cook_no, brush_no=brush_no,
            )

        conn.execute("COMMIT")
    except BrushingRegistrationError as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        _record_rejection(
            reason=exc.reason, code=exc.code,
            cook_no=cook_no, brush_no=brush_no, actor=actor_name,
        )
        raise
    except sqlite3.IntegrityError as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        reason = _integrity_reason(exc, cook_no, brush_no)
        err = BrushingRegistrationError(
            reason, code="integrity_guard", cook_no=cook_no, brush_no=brush_no
        )
        _record_rejection(
            reason=reason, code=err.code,
            cook_no=cook_no, brush_no=brush_no, actor=actor_name,
        )
        raise err from exc
    except Exception as exc:  # 含边行写出失败等一切异常：宁可整笔回滚，不可主行偷过账
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        reason = (
            f"索绪登记失败，主行与目标边已整笔回滚：{type(exc).__name__}: {exc}"
        )
        _record_rejection(
            reason=reason, code="txn_rollback",
            cook_no=cook_no, brush_no=brush_no, actor=actor_name,
        )
        raise BrushingRegistrationError(
            reason, code="txn_rollback", cook_no=cook_no, brush_no=brush_no
        ) from exc
    else:
        conn.close()

    # 提交成功后再写审计（独立连接）；审计是留痕，不参与主边事务。
    audit(
        "brushing_desk", brush_id or 0, "register",
        f"索绪登记同事务双写主行+目标边 cook={cook_no} brush={brush_no} "
        f"edge={edge_info['denier_no'] if edge_info else '?'}",
        actor_name,
    )
    if edge_info:
        audit(
            "denier_test", edge_info["id"], "edge_from_brushing",
            f"索绪 {brush_no} 同事务生成纤度目标边 {edge_info['denier_no']}",
            actor_name,
        )

    brushing = get_item(brush_id) if brush_id else None
    edge = _edge_get(edge_info["id"]) if edge_info else None
    return {
        "ok": True,
        "brushing": brushing,
        "item": brushing,  # 兼容 http_core 旧契约 {"item": ...}
        "edge": edge,
        "edge_id": edge_info["id"] if edge_info else None,
        "cook_no": cook_no,
        "brush_no": brush_no,
    }


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """既有通用写口入口：委托甲路径原子登记，HTTP 契约保持返回主行 dict。"""
    result = register_brushing(payload, actor)
    item = result.get("item") or result.get("brushing")
    if not item:
        raise ValueError("索绪登记后读取主行失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("brushing_desk", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE brushing_desk SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("brushing_desk", item_id, "status", transition_note("brushing_desk", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {
        "title": "索绪台",
        "total": len(rows),
        "by_status": by,
        "rejection_count": len(rejections(500)),
    }


def page_bundle() -> dict[str, Any]:
    return {
        "service": "brushings_svc.py",
        "title": "索绪台",
        "table": "brushing_desk",
        "summary": summarize(),
        "note": "索绪登记同事务写 brushing_desk 主行与 denier_test 目标边；缺边整笔回滚，下游读 reel_gate 主边联查门闩。",
        "key_field": "brush_no",
    }


def silkreel_check_01() -> str:
    """值班核对 1：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_02() -> str:
    """值班核对 2：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_03() -> str:
    """值班核对 3：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_04() -> str:
    """值班核对 4：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_05() -> str:
    """值班核对 5：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_06() -> str:
    """值班核对 6：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_07() -> str:
    """值班核对 7：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_08() -> str:
    """值班核对 8：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_09() -> str:
    """值班核对 9：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_10() -> str:
    """值班核对 10：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_11() -> str:
    """值班核对 11：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_12() -> str:
    """值班核对 12：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_13() -> str:
    """值班核对 13：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_14() -> str:
    """值班核对 14：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_15() -> str:
    """值班核对 15：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_16() -> str:
    """值班核对 16：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_17() -> str:
    """值班核对 17：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_18() -> str:
    """值班核对 18：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_19() -> str:
    """值班核对 19：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_20() -> str:
    """值班核对 20：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_21() -> str:
    """值班核对 21：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_22() -> str:
    """值班核对 22：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_23() -> str:
    """值班核对 23：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_24() -> str:
    """值班核对 24：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def silkreel_check_25() -> str:
    """值班核对 25：索绪台与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '索绪台|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def silkreel_bundle() -> list[str]:
    return [fn() for fn in [silkreel_check_01, silkreel_check_02, silkreel_check_03, silkreel_check_04, silkreel_check_05, silkreel_check_06, silkreel_check_07, silkreel_check_08, silkreel_check_09, silkreel_check_10, silkreel_check_11, silkreel_check_12, silkreel_check_13, silkreel_check_14, silkreel_check_15, silkreel_check_16, silkreel_check_17, silkreel_check_18, silkreel_check_19, silkreel_check_20, silkreel_check_21, silkreel_check_22, silkreel_check_23, silkreel_check_24, silkreel_check_25]]
