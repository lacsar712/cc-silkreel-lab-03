#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""夹具「索绪缺边偷过账」复现/验收脚本（湖州夜班 · sr03 收口甲路径）。

用途
----
1. 修复前（见红）：对一个「已煮、停在可索」的 cook_batch 调索绪登记公开写口
   ``brushings_svc.create_item``，然后跨表联查 ``brushing_desk`` 主行与
   ``denier_test`` 目标边。若出现 **主行 +1、目标边 0**，即成功复现
   「索绪缺边偷过账」假绿缺陷，脚本以退出码 2 挂红。
2. 修复后（转绿）：同一脚本应观察到主行与目标边同事务双写（各 1 行、
   brush_no 相连、按 cook_no 联查命中），退出码 0。

用法
----
    python scripts/repro_suoxu_missing_edge.py                # 独立临时库
    python scripts/repro_suoxu_missing_edge.py --data /data   # 指定库目录
    python scripts/repro_suoxu_missing_edge.py --json

注意：本脚本只使用任务现场既有的服务公开写口与 db 联查，不调用任何修复后
才新增的函数，因此在「未修复」代码上也能真实复现红态。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    ap = argparse.ArgumentParser(description="索绪缺边偷过账 · 复现/验收")
    ap.add_argument("--data", default=None, help="SILKREEL_DATA 目录；默认新建临时目录")
    ap.add_argument("--cook-no", default="COOK-HZ-EDGE-" + uuid.uuid4().hex[:8])
    ap.add_argument("--brush-no", default="BRUS-HZ-EDGE-" + uuid.uuid4().hex[:8])
    ap.add_argument("--json", action="store_true", help="只输出 JSON 报告")
    args = ap.parse_args()

    data_dir = args.data or tempfile.mkdtemp(prefix="sr03-sneak-edge-")
    os.environ["SILKREEL_DATA"] = data_dir
    os.environ.setdefault(
        "LAB_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend")
    )

    from db import connect, ensure_db, now_iso  # noqa: E402
    from seed import seed_data  # noqa: E402
    from services import brushings_svc  # noqa: E402

    ensure_db()
    seed_data()

    with connect() as conn:
        conn.execute(
            "INSERT INTO cook_batch(cook_no,intake_no,pot_c,status,note,actor,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                args.cook_no,
                "INTA-HZ-EDGE",
                92.5,
                "已完成",
                "湖州夜班：已煮批次，详情应停在可索",
                "repro-fixture",
                now_iso(),
                now_iso(),
            ),
        )
        conn.commit()

    call_error: str | None = None
    item: dict | None = None
    try:
        item = brushings_svc.create_item(
            {
                "brush_no": args.brush_no,
                "cook_no": args.cook_no,
                "ends_n": 3180,
                "status": "正式",
                "note": "夹具名：索绪缺边偷过账",
            },
            "湖州夜班·索绪工",
        )
    except Exception as exc:  # 修复后缺边故障会整笔回滚并抛拒因
        call_error = f"{type(exc).__name__}: {exc}"

    with connect() as conn:
        main_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, brush_no, cook_no, status, actor FROM brushing_desk "
                "WHERE cook_no=? ORDER BY id",
                (args.cook_no,),
            ).fetchall()
        ]
        edge_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, denier_no, brush_no, denier, status, actor FROM denier_test "
                "WHERE brush_no=? ORDER BY id",
                (args.brush_no,),
            ).fetchall()
        ]
        join_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT b.cook_no AS cook_no, b.brush_no AS brush_no, "
                "d.id AS edge_id, d.denier_no, d.status AS edge_status "
                "FROM brushing_desk b LEFT JOIN denier_test d ON d.brush_no = b.brush_no "
                "WHERE b.cook_no=?",
                (args.cook_no,),
            ).fetchall()
        ]
        cook = conn.execute(
            "SELECT cook_no, status, note FROM cook_batch WHERE cook_no=?", (args.cook_no,)
        ).fetchone()
        cook_row = dict(cook) if cook else None

    main_n = len(main_rows)
    edge_n = len(edge_rows)
    joined_complete = sum(1 for r in join_rows if r["edge_id"] is not None)

    if main_n == 1 and edge_n == 0:
        verdict = "RED_REPRODUCED"  # 索绪缺边偷过账：主行已增、目标边空
        exit_code = 2
        conclusion = "复现挂红：只写出索绪主行而目标边空、正式主行却已增（索绪缺边偷过账）"
    elif main_n == 1 and edge_n >= 1 and joined_complete == 1:
        verdict = "GREEN_CLOSED"  # 甲路径同事务双写收口
        exit_code = 0
        conclusion = "收口成立：brushing_desk 主行与 denier_test 目标边同事务双写、联查齐全"
    elif main_n == 0 and call_error:
        verdict = "ROLLED_BACK"  # 缺边被拦，整笔回滚
        exit_code = 0
        conclusion = "缺边被拦：整笔回滚，正式索绪零增；拒因已返回"
    else:
        verdict = "UNEXPECTED"
        exit_code = 3
        conclusion = "未预期状态，需人工核查"

    report = {
        "fixture": "索绪缺边偷过账",
        "path_caliber": "A-atomic-same-transaction",
        "data_dir": data_dir,
        "cook_no": args.cook_no,
        "brush_no": args.brush_no,
        "call_ok": call_error is None,
        "call_error": call_error,
        "main_row_count": main_n,
        "edge_row_count": edge_n,
        "joined_complete_pairs": joined_complete,
        "cook_detail": cook_row,
        "main_rows": main_rows,
        "edge_rows": edge_rows,
        "join": join_rows,
        "verdict": verdict,
        "conclusion": conclusion,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=" * 72)
        print("夹具：索绪缺边偷过账  | 口径：甲路径（同事务主行+目标边，缺边整笔回滚）")
        print("-" * 72)
        print(f"数据目录      : {data_dir}")
        print(f"已煮批次      : {args.cook_no}  锅次状态={cook_row['status'] if cook_row else '?'}")
        print(f"登记 brush_no : {args.brush_no}")
        print(f"写口调用      : {'成功返回' if call_error is None else '抛错 ' + call_error}")
        print(f"正式主行      : {main_n} 行 {main_rows}")
        print(f"目标边表      : {edge_n} 行 {[(e['denier_no'], e['status']) for e in edge_rows]}")
        print(f"主边联查成对  : {joined_complete} 对")
        print("-" * 72)
        print(f"判定          : {verdict} —— {conclusion}")
        print("=" * 72)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
