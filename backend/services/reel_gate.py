# -*- coding: utf-8 -*-
"""联读门闩 · 缫丝茧检台。

sr03 收口：齐套灯不再以「某张表里有行」为准，而是以
``brushing_desk`` 索绪主行 ⋈ ``denier_test`` 纤度目标边 的真实联查为准。
缺边主行（索绪缺边偷过账影子态）或孤儿/影子边一律红灯，不得判「可转纤度」。
"""
from __future__ import annotations
from typing import Any

from db import connect


def edge_pairs(conn) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """主边跨表联查：返回 (主行 LEFT JOIN 边 的成对列表, 无主行的孤儿边列表)。"""
    pair_rows = conn.execute(
        "SELECT b.id AS b_id, b.brush_no AS brush_no, b.cook_no AS cook_no, "
        "b.ends_n AS ends_n, b.status AS b_status, b.note AS b_note, "
        "b.actor AS b_actor, b.created_at AS b_created_at, "
        "d.id AS edge_id, d.denier_no AS denier_no, d.denier AS denier, "
        "d.status AS edge_status, d.cook_no AS edge_cook_no, d.note AS edge_note "
        "FROM brushing_desk b "
        "LEFT JOIN denier_test d ON d.brush_no = b.brush_no "
        "ORDER BY b.id, d.id"
    ).fetchall()
    pairs: list[dict[str, Any]] = []
    for r in pair_rows:
        p = dict(r)
        p["edge_complete"] = p.get("edge_id") is not None
        pairs.append(p)
    orphan_rows = conn.execute(
        "SELECT d.* FROM denier_test d "
        "LEFT JOIN brushing_desk b ON b.brush_no = d.brush_no "
        "WHERE b.id IS NULL ORDER BY d.id"
    ).fetchall()
    orphan_edges = [dict(r) for r in orphan_rows]
    return pairs, orphan_edges


def edge_audit() -> dict[str, Any]:
    """主边影子对账 · 跨表双写联查：列出缺边主行与孤儿边。"""
    with connect() as conn:
        pairs, orphan_edges = edge_pairs(conn)
    gap_mains = [p for p in pairs if not p["edge_complete"]]
    return {
        "title": "索绪主行 ⋈ 纤度目标边 对账",
        "main_count": len(pairs),
        "complete_count": len(pairs) - len(gap_mains),
        "gap_count": len(gap_mains),
        "orphan_count": len(orphan_edges),
        "ok": not gap_mains and not orphan_edges,
        "pairs": pairs,
        "gap_mains": gap_mains,
        "orphan_edges": orphan_edges,
    }


def handoff(ref: str = "") -> dict[str, Any]:
    """索绪→纤度交接齐套灯。

    ref 可传 cook_no（煮茧批次）或 brush_no（索绪号）。
    绿灯条件：存在正式索绪主行 **且** 存在同 brush_no 的目标边，且边非失败档。
    """
    ref = str(ref or "").strip()
    reasons: list[str] = []
    main: dict[str, Any] | None = None
    edge: dict[str, Any] | None = None
    cook: dict[str, Any] | None = None

    with connect() as conn:
        if ref:
            brow = conn.execute(
                "SELECT * FROM brushing_desk WHERE cook_no=? OR brush_no=? "
                "ORDER BY id DESC LIMIT 1",
                (ref, ref),
            ).fetchone()
            if brow is not None:
                main = dict(brow)
                erow = conn.execute(
                    "SELECT * FROM denier_test WHERE brush_no=? ORDER BY id DESC LIMIT 1",
                    (main["brush_no"],),
                ).fetchone()
                edge = dict(erow) if erow is not None else None
            crow = conn.execute("SELECT * FROM cook_batch WHERE cook_no=?", (ref,)).fetchone()
            if crow is not None:
                cook = dict(crow)
            if main is None:
                erow = conn.execute(
                    "SELECT * FROM denier_test WHERE brush_no=? OR cook_no=? "
                    "ORDER BY id DESC LIMIT 1",
                    (ref, ref),
                ).fetchone()
                if erow is not None:
                    edge = dict(erow)

    if not ref:
        reasons.append("未提供批次/索绪引用，无法判定具体交接灯")
    if main is None and edge is None:
        reasons.append(f"引用 {ref} 未匹配到正式索绪主行或纤度目标边（锅次仍停在可索）")
    if main is not None and edge is None:
        reasons.append(
            f"索绪主行 {main.get('brush_no')}（批次 {main.get('cook_no')}）"
            "缺少 denier_test 目标边：缺边影子不得转纤度"
        )
    if main is None and edge is not None:
        reasons.append(
            f"纤度边 {edge.get('denier_no')} 无对应索绪正式主行：孤儿/影子边不得当齐套"
        )
    if main is not None and edge is not None and str(edge.get("status") or "") == "失败":
        reasons.append("纤度目标边为失败档，不得转纤度检定")

    light = "green" if (main is not None and edge is not None and not reasons) else "red"
    return {
        "ref": ref,
        "title": "索绪→纤度 主边齐套灯",
        "light": light,
        "ok": light == "green",
        "can_turn_denier": light == "green",
        "reasons": reasons,
        "main": main,
        "edge": edge,
        "cook": cook,
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "cocoons": conn.execute("SELECT * FROM cocoon_intake ORDER BY id DESC LIMIT 8").fetchall(),
        "cooks": conn.execute("SELECT * FROM cook_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "brushings": conn.execute("SELECT * FROM brushing_desk ORDER BY id DESC LIMIT 8").fetchall(),
        "deniers": conn.execute("SELECT * FROM denier_test ORDER BY id DESC LIMIT 8").fetchall(),
        "drops": conn.execute("SELECT * FROM drop_end ORDER BY id DESC LIMIT 8").fetchall(),
        "splices": conn.execute("SELECT * FROM splice_desk ORDER BY id DESC LIMIT 8").fetchall(),
        "reels": conn.execute("SELECT * FROM small_reel ORDER BY id DESC LIMIT 8").fetchall(),
        "tags": conn.execute("SELECT * FROM qc_tag ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })

    # 钉死的主边门闩：齐套灯只认真联查，缺边/孤儿一律红灯。
    h = handoff(ref)
    checks.append({
        "title": "索绪→纤度目标边",
        "key": "brushing_denier_edge",
        "ok": h["light"] == "green",
        "detail": (
            "主行与目标边同事务联查齐全，可转纤度检定"
            if h["light"] == "green"
            else "缺边/影子态阻断：" + "；".join(h["reasons"])
        )[:160] + (f" · 引用={ref}" if ref else ""),
    })

    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "readiness": {
            "summary_zh": "联读齐套概览（索绪主行⋈纤度目标边门闩已钉：缺边整笔回滚、红灯不放行）",
            "checks": checks,
            "handoff": h,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c.get("key") or c["title"], "text": c["detail"]})
    audit = edge_audit()
    for g in audit["gap_mains"][:20]:
        items.append({
            "kind": "索绪缺边",
            "ref": g.get("cook_no") or g.get("brush_no"),
            "text": f"索绪主行 {g.get('brush_no')} 缺 denier_test 目标边，不得转纤度（甲路径下该态只可能来自历史脏库/绕过写口）",
        })
    for o in audit["orphan_edges"][:20]:
        items.append({
            "kind": "孤儿边",
            "ref": o.get("brush_no") or o.get("denier_no"),
            "text": f"纤度边 {o.get('denier_no')} 无正式索绪主行，不得当齐套",
        })
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '缫丝茧检台', "triage": t, "chain": '鲜茧点收 → 煮茧锅次 → 索绪台 → 纤度检定 → 切断落绪 → 捻接台 → 小籰成绞 → 公检标签', "rules": rules_bundle()}
