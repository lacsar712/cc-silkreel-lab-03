# -*- coding: utf-8 -*-
"""sr03 · 争用收口：两名索绪工抢同一 cook_batch，只许一路成功。

失败测争用钉死：旧写口无事务、无锁、cook_no 无唯一约束，两个线程/双会话
并发登记会产出**双主行**（brushing_desk 同 cook_no 两行）且目标边错乱。

收口要求：
- DB 层 ``brushing_desk.cook_no`` 有唯一索引（硬门闩）；
- 服务层 ``BEGIN IMMEDIATE`` + 同事务双写 + 抢单预检/IntegrityError 转拒因；
- 两个并发请求恰好一个 200、一个 400（拒因说明同批已登记）；
- 该批最终正式主行恰好 1 行、目标边恰好 1 行。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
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


def _cook(connect, now_iso, cook_no: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO cook_batch(cook_no,intake_no,pot_c,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (cook_no, "INTA-C-" + cook_no[-6:], 95.0, "已完成", "湖州并发抢登记批次", "fixture", now_iso(), now_iso()),
        )
        conn.commit()


def _counts_for_cook(connect, cook_no: str) -> dict:
    with connect() as conn:
        mains = conn.execute(
            "SELECT id, brush_no, actor FROM brushing_desk WHERE cook_no=? ORDER BY id", (cook_no,)
        ).fetchall()
        edges = conn.execute(
            "SELECT COUNT(*) AS c FROM denier_test d "
            "JOIN brushing_desk b ON b.brush_no = d.brush_no WHERE b.cook_no=?",
            (cook_no,),
        ).fetchone()["c"]
        cook_status = conn.execute(
            "SELECT status AS s FROM cook_batch WHERE cook_no=?", (cook_no,)
        ).fetchone()["s"]
    return {"main_rows": [dict(r) for r in mains], "edge_count": edges, "cook_status": cook_status}


def test_c1_two_workers_threads_same_cook_only_one_wins(sr03_env):
    """线程级双工抢登记：barrier 同时发起，最终单主行单边。"""
    from db import connect, now_iso
    from services import brushings_svc

    cook_no = "COOK-RACE-T-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)

    outcomes: list[tuple[str, str, str]] = []
    barrier = threading.Barrier(2)

    def worker(name: str, brush_no: str) -> None:
        barrier.wait()
        try:
            item = brushings_svc.create_item(
                {
                    "brush_no": brush_no,
                    "cook_no": cook_no,
                    "ends_n": 2880 + (1 if name.endswith("甲") else 2),
                    "status": "正式",
                    "note": "湖州双工抢登记",
                },
                name,
            )
            outcomes.append(("ok", name, str(item.get("id"))))
        except Exception as e:  # 拒单路径
            outcomes.append(("reject", name, str(e)))

    t1 = threading.Thread(target=worker, args=("湖州索绪工甲", "BRUS-RACE-A-" + uuid.uuid4().hex[:8]))
    t2 = threading.Thread(target=worker, args=("湖州索绪工乙", "BRUS-RACE-B-" + uuid.uuid4().hex[:8]))
    t1.start(); t2.start()
    t1.join(timeout=30); t2.join(timeout=30)
    assert not t1.is_alive() and not t2.is_alive()

    assert len(outcomes) == 2, outcomes
    oks = [o for o in outcomes if o[0] == "ok"]
    rejects = [o for o in outcomes if o[0] == "reject"]
    assert len(oks) == 1, f"同批并发必须只许一路成功，实际 outcomes={outcomes}"
    assert len(rejects) == 1, outcomes
    reason = rejects[0][2]
    assert any(k in reason for k in ("同批", "已存在", "重复", "一路成功", "占用")), reason

    final = _counts_for_cook(connect, cook_no)
    assert len(final["main_rows"]) == 1, final
    assert final["edge_count"] == 1, final
    assert final["cook_status"] == "已完成"  # 锅次详情仍停在可索档


def test_c2_http_dual_sessions_race_one_200_one_400(sr03_env):
    """HTTP 双会话（两次登录、两个会话令牌）并发抢登记。"""
    from http_core import handle
    from db import connect, now_iso

    cook_no = "COOK-RACE-H-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)

    def login() -> dict:
        st, _b, _ct, set_c, _d, _r = handle(
            "POST", "/api/login", {"username": "dispatcher", "password": "silkreel"}, {}, {},
        )
        assert st == 200 and set_c is not None
        return {set_c[0]: set_c[1]}

    cookies_a = login()
    cookies_b = login()
    assert cookies_a != cookies_b  # 双会话、双令牌

    results: list[tuple[str, int, dict]] = []
    barrier = threading.Barrier(2)

    def post(cookies: dict, brush_no: str, who: str) -> None:
        barrier.wait()
        st, b, _ct, _sc, _dc, _rd = handle(
            "POST", "/api/brushings",
            {"brush_no": brush_no, "cook_no": cook_no, "ends_n": 2760, "status": "正式"},
            cookies, {},
        )
        results.append((who, st, json.loads(b or b"{}")))

    ta = threading.Thread(target=post, args=(cookies_a, "BRUS-RACE-HA-" + uuid.uuid4().hex[:8], "会话甲"))
    tb = threading.Thread(target=post, args=(cookies_b, "BRUS-RACE-HB-" + uuid.uuid4().hex[:8], "会话乙"))
    ta.start(); tb.start(); ta.join(30); tb.join(30)

    assert len(results) == 2
    statuses = sorted(r[1] for r in results)
    assert statuses == [200, 400], results
    rejected = [r for r in results if r[1] == 400]
    assert rejected and rejected[0][2].get("error")
    assert any(k in rejected[0][2]["error"] for k in ("同批", "已存在", "重复", "一路成功", "占用"))

    final = _counts_for_cook(connect, cook_no)
    assert len(final["main_rows"]) == 1, final
    assert final["edge_count"] == 1, final

    # 拒因可在索绪拒单簿按批联查
    st, b, _ct, _sc, _dc, _rd = handle(
        "GET", "/api/brushings/rejections?cook_no=" + cook_no, None, cookies_a, {},
    )
    assert st == 200
    items = json.loads(b)["items"]
    assert len(items) >= 1 and items[0]["cook_no"] == cook_no


def test_c3_unique_index_is_hard_guard_against_double_main(sr03_env):
    """DB 硬门闩：同一 cook_no 第二条正式主行必须被唯一索引拒绝（旧库无索引时此测先红）。"""
    from db import connect, now_iso

    cook_no = "COOK-UQ-" + uuid.uuid4().hex[:8]
    _cook(connect, now_iso, cook_no)
    with connect() as conn:
        conn.execute(
            "INSERT INTO brushing_desk(brush_no,cook_no,ends_n,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("BRUS-UQ-1-" + uuid.uuid4().hex[:6], cook_no, 1, "正式", "首路", "t", now_iso(), now_iso()),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO brushing_desk(brush_no,cook_no,ends_n,status,note,actor,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("BRUS-UQ-2-" + uuid.uuid4().hex[:6], cook_no, 2, "正式", "抢路双主行", "t", now_iso(), now_iso()),
            )
            conn.commit()
        conn.rollback()
