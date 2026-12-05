# -*- coding: utf-8 -*-
"""sr03 · 乙灯口径（reel_gate / deniers_svc 联读不得假绿）。

失败测乙钉死：``reel_gate`` 的齐套灯必须以 **brushing_desk 主行 ⋈ denier_test 目标边**
的真实联查为准。只有缺边主行（偷过账影子态）、或只有孤儿边行，都**不得**亮
「可转纤度」绿灯；纤度页按批读取目标也必须走主边联查。

注意：本仓择定**甲路径**（同事务双写、缺边整笔回滚），不启用乙路径影子账册；
但读侧门闩同样不得把任何「缺边影子」当成齐套。
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture
def sr03_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SILKREEL_DATA", str(data_dir))
    monkeypatch.setenv("LAB_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend"))
    import db
    db.DATA = data_dir
    db.DB_PATH = data_dir / "silkreel.sqlite3"
    from db import ensure_db
    ensure_db()
    from auth import ensure_users
    ensure_users()
    return {"data_dir": data_dir}


def _cook(connect, now_iso, cook_no: str, status: str = "已完成") -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO cook_batch(cook_no,intake_no,pot_c,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (cook_no, "INTA-B-" + cook_no[-6:], 91.0, status, "乙灯现场批次", "fixture", now_iso(), now_iso()),
        )
        conn.commit()


def _main_only(connect, now_iso, cook_no: str, brush_no: str, status: str = "正式") -> None:
    """直接落一条缺边主行——复现「索绪缺边偷过账」后的影子态。"""
    with connect() as conn:
        conn.execute(
            "INSERT INTO brushing_desk(brush_no,cook_no,ends_n,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (brush_no, cook_no, 3000, status, "缺边影子：只落主行", "偷过账", now_iso(), now_iso()),
        )
        conn.commit()


def _edge_only(connect, now_iso, brush_no: str, denier_no: str) -> None:
    """直接落一条无主行对应的孤儿目标边（影子边）。"""
    with connect() as conn:
        conn.execute(
            "INSERT INTO denier_test(denier_no,brush_no,denier,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (denier_no, brush_no, 22.0, "待测", "孤儿影子边", "fixture", now_iso(), now_iso()),
        )
        conn.commit()


def test_b1_gate_light_red_for_main_without_edge(sr03_env):
    """缺边主行：齐套灯必须红，不得判「可转纤度」。"""
    from db import connect, now_iso
    from services import reel_gate

    cook_no = "COOK-GATE1-" + uuid.uuid4().hex[:8]
    brush_no = "BRUS-GATE1-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)
    _main_only(connect, now_iso, cook_no, brush_no)

    h = reel_gate.handoff(cook_no)
    assert h["ref"] == cook_no
    assert h["light"] == "red", h
    assert h["can_turn_denier"] is False
    assert h["main"] is not None and h["main"]["brush_no"] == brush_no
    assert h["edge"] is None
    assert any("边" in r for r in h["reasons"])

    snap = reel_gate.snapshot(cook_no)
    hand = snap["readiness"]["handoff"]
    assert hand["light"] == "red" and hand["can_turn_denier"] is False
    edge_checks = [c for c in snap["readiness"]["checks"] if c.get("key") == "brushing_denier_edge"]
    assert edge_checks and edge_checks[0]["ok"] is False


def test_b2_orphan_shadow_edge_alone_does_not_light_green(sr03_env):
    """只有孤儿边/影子边（无正式主行）同样不得绿灯；对账必须列出缺口与孤儿。"""
    from db import connect, now_iso
    from services import reel_gate

    cook_no = "COOK-GATE2-" + uuid.uuid4().hex[:8]
    orphan_brush = "BRUS-ORPHAN-" + uuid.uuid4().hex[:8]
    missing_brush = "BRUS-MISS-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)
    _main_only(connect, now_iso, cook_no, missing_brush)
    _edge_only(connect, now_iso, orphan_brush, "DENI-ORPHAN-" + uuid.uuid4().hex[:6])

    h_cook = reel_gate.handoff(cook_no)
    assert h_cook["light"] == "red" and h_cook["can_turn_denier"] is False

    h_orphan = reel_gate.handoff(orphan_brush)
    assert h_orphan["light"] == "red"
    assert h_orphan["main"] is None and h_orphan["edge"] is not None

    audit = reel_gate.edge_audit()
    gap_brushes = {p["brush_no"] for p in audit["pairs"] if not p["edge_complete"]}
    assert missing_brush in gap_brushes
    orphan_brushes = {d["brush_no"] for d in audit["orphan_edges"]}
    assert orphan_brush in orphan_brushes
    assert audit["gap_count"] >= 1 and audit["orphan_count"] >= 1


def test_b3_atomic_registration_makes_gate_green_and_denier_reads_target(sr03_env):
    """正面：甲路径双写成功后，齐套灯转绿，纤度页按批读得到目标边。"""
    from db import connect, now_iso
    from services import brushings_svc, deniers_svc, reel_gate

    cook_no = "COOK-GATE3-" + uuid.uuid4().hex[:8]
    brush_no = "BRUS-GATE3-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)

    brushings_svc.create_item(
        {"brush_no": brush_no, "cook_no": cook_no, "ends_n": 2680, "status": "正式"},
        "湖州夜班·索绪工乙",
    )

    h = reel_gate.handoff(cook_no)
    assert h["light"] == "green", h
    assert h["can_turn_denier"] is True
    assert h["edge"] is not None and h["edge"]["brush_no"] == brush_no

    targets = deniers_svc.targets_for_cook(cook_no)
    assert len(targets) == 1
    assert targets[0]["brush_no"] == brush_no
    assert any(r["brush_no"] == brush_no for r in deniers_svc.list_items())


def test_b4_http_gate_snapshot_keeps_red_for_missing_edge_shadow(sr03_env):
    """HTTP 读侧：/api/gate/snapshot 对缺边影子批次必须回红灯，不得假绿。"""
    from http_core import handle
    from db import connect, now_iso

    cook_no = "COOK-HTTPB-" + uuid.uuid4().hex[:8]
    brush_no = "BRUS-HTTPB-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)
    _main_only(connect, now_iso, cook_no, brush_no)

    st, _b, _ct, set_c, _d, _r = handle(
        "POST", "/api/login", {"username": "dispatcher", "password": "silkreel"}, {}, {},
    )
    assert st == 200
    cookies = {set_c[0]: set_c[1]}

    st, b, _ct, _sc, _dc, _rd = handle(
        "GET", "/api/gate/snapshot?ref=" + cook_no, None, cookies, {},
    )
    assert st == 200, b
    data = json.loads(b)
    assert data["readiness"]["handoff"]["light"] == "red"
    assert data["readiness"]["handoff"]["can_turn_denier"] is False

    st, b, _ct, _sc, _dc, _rd = handle(
        "GET", "/api/deniers/by-cook?cook_no=" + cook_no, None, cookies, {},
    )
    assert st == 200, b
    assert json.loads(b)["items"] == []
