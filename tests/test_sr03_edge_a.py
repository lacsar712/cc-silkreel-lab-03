# -*- coding: utf-8 -*-
"""sr03 · 收口甲路径（同事务双写，缺边整笔回滚）。

现场夹具名：**索绪缺边偷过账**。
缺陷签名（红）：索绪台对已煮批次登记后，只落 ``brushing_desk`` 正式主行，
``denier_test`` 目标边为空，正式索绪计数却已增加，公检侧还当齐套。

甲路径钉死口径：
- 索绪登记必须在**同一个事务**内写 ``brushing_desk`` 主行 + ``denier_test`` 目标边；
- 任一边缺失/写出失败 → 整笔回滚，两张正式表对该批次**零改**；
- 拒因持久化到索绪域（audit_log 拒单）并随 HTTP 400 回到索绪详情/页面。

本文件先于修复运行时应全部挂红（复现挂红后才允许改后端）。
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
    """每个用例独立 SILKREEL_DATA；同时重置导入期绑定的 db.DB_PATH（兼容旧 db.py）。"""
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


def _seed_cooked_cook(connect, now_iso, cook_no: str, status: str = "已完成") -> None:
    """造一个「已煮、停在可索」的锅次批次。"""
    with connect() as conn:
        conn.execute(
            "INSERT INTO cook_batch(cook_no, intake_no, pot_c, status, note, actor, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (cook_no, "INTA-HZ-" + cook_no[-6:], 93.5, status,
             "湖州夜班·已煮批次（详情应停在可索）", "fixture", now_iso(), now_iso()),
        )
        conn.commit()


@pytest.fixture(name="索绪缺边偷过账")
def sneaky_missing_edge_case(sr03_env):
    """夹具「索绪缺边偷过账」：已煮批次 + 登记主/边计数助手。"""
    from db import connect, now_iso

    cook_no = "COOK-EDGE-" + uuid.uuid4().hex[:8]
    brush_no = "BRUS-EDGE-" + uuid.uuid4().hex[:8]
    _seed_cooked_cook(connect, now_iso, cook_no)

    def counts() -> dict:
        with connect() as conn:
            main_for_cook = conn.execute(
                "SELECT COUNT(*) AS c FROM brushing_desk WHERE cook_no=?", (cook_no,)
            ).fetchone()["c"]
            edge_for_brush = conn.execute(
                "SELECT COUNT(*) AS c FROM denier_test WHERE brush_no=?", (brush_no,)
            ).fetchone()["c"]
            edge_for_cook_join = conn.execute(
                "SELECT COUNT(*) AS c FROM denier_test d "
                "JOIN brushing_desk b ON b.brush_no = d.brush_no "
                "WHERE b.cook_no=?",
                (cook_no,),
            ).fetchone()["c"]
            total_main = conn.execute("SELECT COUNT(*) AS c FROM brushing_desk").fetchone()["c"]
            total_edge = conn.execute("SELECT COUNT(*) AS c FROM denier_test").fetchone()["c"]
            cook_status = conn.execute(
                "SELECT status AS s FROM cook_batch WHERE cook_no=?", (cook_no,)
            ).fetchone()["s"]
            cook_row = conn.execute(
                "SELECT * FROM cook_batch WHERE cook_no=?", (cook_no,)
            ).fetchone()
        return {
            "cook_no": cook_no,
            "brush_no": brush_no,
            "main_for_cook": main_for_cook,
            "edge_for_brush": edge_for_brush,
            "edge_for_cook_join": edge_for_cook_join,
            "total_main": total_main,
            "total_edge": total_edge,
            "cook_status": cook_status,
            "cook_updated_at": cook_row["updated_at"],
        }

    return {"cook_no": cook_no, "brush_no": brush_no, "counts": counts}


def test_a1_reproduction_sneak_post_must_write_edge_too(索绪缺边偷过账):
    """红签名复现：走既有公开写口 create_item 登记索绪，主行与目标边必须同时落地。

    修复前：create_item 只 INSERT brushing_desk 并立即 commit，
    本用例在 ``edge_for_brush == 0`` 处断言失败——正是「主行已增、目标边空」。
    """
    from services import brushings_svc

    case = 索绪缺边偷过账
    before = case["counts"]()

    item = brushings_svc.create_item(
        {
            "brush_no": case["brush_no"],
            "cook_no": case["cook_no"],
            "ends_n": 3180,
            "status": "正式",
            "note": "夹具：索绪缺边偷过账",
        },
        "湖州夜班·索绪工甲",
    )

    after = case["counts"]()
    assert item is not None and item["cook_no"] == case["cook_no"]
    # 收口 1：正式索绪计数对该批只增 1（且这笔是双写成功的正式登记）
    assert after["main_for_cook"] == before["main_for_cook"] + 1
    # 收口 3 的正面：目标边表必须有与主行同 brush_no 的边行
    assert after["edge_for_brush"] >= 1, (
        "索绪缺边偷过账复现：brushing_desk 主行已写出，denier_test 目标边却为 0 行"
    )
    assert after["edge_for_cook_join"] >= 1
    # 现场钉死：锅次详情不被登记动作改写，仍停在「已完成/可索」档
    assert after["cook_status"] == "已完成"
    assert after["cook_updated_at"] == before["cook_updated_at"]


def test_a2_edge_write_failure_rolls_back_everything_and_hangs_reject_reason(
    索绪缺边偷过账, monkeypatch
):
    """缺边故障注入：目标边写出抛错 → 主行一并回滚，拒因挂索绪域可查。"""
    from services import brushings_svc

    case = 索绪缺边偷过账
    before = case["counts"]()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("注入故障：denier_test 目标边写出失败")

    monkeypatch.setattr(brushings_svc, "write_target_edge", _boom, raising=False)

    with pytest.raises(brushings_svc.BrushingRegistrationError) as excinfo:
        brushings_svc.register_brushing(
            {
                "brush_no": case["brush_no"],
                "cook_no": case["cook_no"],
                "ends_n": 3200,
                "status": "正式",
            },
            "湖州夜班·索绪工甲",
        )
    assert "回滚" in str(excinfo.value) or "边" in str(excinfo.value)

    after = case["counts"]()
    # 收口 1+3：正式主行零增、目标边零行
    assert after["main_for_cook"] == before["main_for_cook"] == 0
    assert after["edge_for_brush"] == before["edge_for_brush"] == 0
    assert after["edge_for_cook_join"] == 0
    # 收口 2：拒因挂在索绪详情（audit_log 拒单簿可按 cook_no 查到原因）
    rejects = brushings_svc.rejections(cook_no=case["cook_no"])
    assert rejects, "缺边回滚必须留下索绪拒因"
    assert any(("边" in r.get("reason", "")) or ("回滚" in r.get("reason", "")) for r in rejects)
    assert after["cook_status"] == "已完成"


def test_a3_http_registration_failure_returns_reason_and_zero_formal_rows(sr03_env, monkeypatch):
    """HTTP 收口：POST /api/brushings 缺边失败 → 400+拒因；拒因可经索绪拒单接口读取。"""
    from http_core import handle
    from db import connect, now_iso
    from services import brushings_svc

    cook_no = "COOK-HTTP-" + uuid.uuid4().hex[:8]
    brush_no = "BRUS-HTTP-" + uuid.uuid4().hex[:8]
    _seed_cooked_cook(connect, now_iso, cook_no)

    st, _b, _ct, set_c, _del, _redir = handle(
        "POST", "/api/login",
        {"username": "dispatcher", "password": "silkreel"}, {}, {},
    )
    assert st == 200 and set_c is not None
    cookies = {set_c[0]: set_c[1]}

    def _boom(*_a, **_k):
        raise RuntimeError("注入故障：边行未写出")

    monkeypatch.setattr(brushings_svc, "write_target_edge", _boom, raising=False)

    st, b, _ct, _sc, _dc, _rd = handle(
        "POST", "/api/brushings",
        {"brush_no": brush_no, "cook_no": cook_no, "ends_n": 2999, "status": "正式"},
        cookies, {},
    )
    assert st == 400, b
    err = json.loads(b)["error"]
    assert err and ("边" in err or "回滚" in err)

    with connect() as conn:
        main_n = conn.execute(
            "SELECT COUNT(*) AS c FROM brushing_desk WHERE cook_no=?", (cook_no,)
        ).fetchone()["c"]
        edge_n = conn.execute(
            "SELECT COUNT(*) AS c FROM denier_test WHERE brush_no=?", (brush_no,)
        ).fetchone()["c"]
    assert main_n == 0 and edge_n == 0

    st, b, _ct, _sc, _dc, _rd = handle(
        "GET", "/api/brushings/rejections?cook_no=" + cook_no, None, cookies, {},
    )
    assert st == 200, b
    items = json.loads(b)["items"]
    assert items and items[0].get("cook_no") == cook_no and items[0].get("reason")
