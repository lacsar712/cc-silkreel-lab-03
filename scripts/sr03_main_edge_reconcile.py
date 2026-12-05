#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""主边影子对账 · 跨表双写联查（sr03 甲路径验收）。

对 SQLite 库执行 ``brushing_desk``（索绪主行）LEFT JOIN ``denier_test``
（纤度目标边）的跨表联查，并反向查无主行的孤儿边：

- 每个正式索绪主行必须恰好联到 >=1 条目标边（同 brush_no，且边带 cook_no 更佳）；
- 不允许存在无主行的孤儿边（影子边）；
- 输出对账表与 JSON 摘要；有缺口/孤儿时退出码 1。

默认库路径取 ``$SILKREEL_DATA/silkreel.sqlite3``，也可用 ``--db`` 显式指定。
以只读 URI 方式打开，绝不修改现场库。

示例：
    python scripts/sr03_main_edge_reconcile.py
    python scripts/sr03_main_edge_reconcile.py --db /tmp/sr03-e2e-data/silkreel.sqlite3 --json
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path


def find_db(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    data = Path(os.environ.get("SILKREEL_DATA") or "/data")
    return data / "silkreel.sqlite3"


def main() -> int:
    ap = argparse.ArgumentParser(description="主边影子对账 · 跨表双写联查")
    ap.add_argument("--db", default=None, help="silkreel.sqlite3 路径；默认 $SILKREEL_DATA")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-rows", type=int, default=200)
    args = ap.parse_args()

    db = find_db(args.db)
    if not db.is_file():
        print(f"[FATAL] 数据库不存在: {db}", file=sys.stderr)
        return 2

    uri = f"file:{db.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        has_cook_col = {r["name"] for r in conn.execute("PRAGMA table_info(denier_test)")}.__contains__("cook_no")
        cook_select = ", d.cook_no AS edge_cook_no" if has_cook_col else ", NULL AS edge_cook_no"
        pairs = [dict(r) for r in conn.execute(
            "SELECT b.id AS main_id, b.brush_no AS brush_no, b.cook_no AS cook_no, "
            "b.status AS main_status, b.actor AS actor, "
            "d.id AS edge_id, d.denier_no AS denier_no, d.denier AS denier, "
            f"d.status AS edge_status{cook_select} "
            "FROM brushing_desk b LEFT JOIN denier_test d ON d.brush_no = b.brush_no "
            "ORDER BY b.id, d.id LIMIT ?",
            (args.max_rows,),
        ).fetchall()]
        orphans = [dict(r) for r in conn.execute(
            "SELECT d.id AS edge_id, d.denier_no, d.brush_no, d.cook_no, d.status, d.actor "
            "FROM denier_test d LEFT JOIN brushing_desk b ON b.brush_no = d.brush_no "
            "WHERE b.id IS NULL ORDER BY d.id LIMIT ?",
            (args.max_rows,),
        ).fetchall()]
        dup_cook_mains = [dict(r) for r in conn.execute(
            "SELECT cook_no, COUNT(*) AS n FROM brushing_desk "
            "WHERE cook_no IS NOT NULL AND cook_no <> '' GROUP BY cook_no HAVING n > 1"
        ).fetchall()]
    finally:
        conn.close()

    gaps = [p for p in pairs if p["edge_id"] is None]
    report = {
        "db": str(db),
        "main_rows_listed": len(pairs),
        "complete_pairs": len(pairs) - len(gaps),
        "missing_edge_mains": gaps,
        "orphan_edges": orphans,
        "duplicate_cook_mains": dup_cook_mains,
        "ok": not gaps and not orphans and not dup_cook_mains,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=" * 88)
        print(f"主边影子对账 · 跨表双写联查  db={db}")
        print("-" * 88)
        print(f"{'main_id':>7} {'cook_no':<22} {'brush_no':<22} {'main':<6} {'edge_id':>7} {'denier_no':<20} {'edge':<6}")
        for p in pairs:
            print(f"{p['main_id']:>7} {str(p['cook_no'])[:22]:<22} {str(p['brush_no'])[:22]:<22} "
                  f"{str(p['main_status'])[:6]:<6} {str(p['edge_id'] or '-'):>7} "
                  f"{str(p['denier_no'] or '-')[:20]:<20} {str(p['edge_status'] or '缺边')[:6]:<6}")
        print("-" * 88)
        print(f"成对齐全: {report['complete_pairs']} | 缺边主行: {len(gaps)} | 孤儿边: {len(orphans)} | 同批双主: {len(dup_cook_mains)}")
        if gaps:
            print("缺边主行（甲路径下不应出现）:")
            for g in gaps:
                print(f"  - main_id={g['main_id']} cook={g['cook_no']} brush={g['brush_no']}")
        if orphans:
            print("孤儿影子边（无正式主行，不得当齐套）:")
            for o in orphans:
                print(f"  - edge_id={o['edge_id']} denier={o['denier_no']} brush={o['brush_no']}")
        if dup_cook_mains:
            print("同 cook_no 双主行（争用门闩失效）:")
            for d in dup_cook_mains:
                print(f"  - cook={d['cook_no']} rows={d['n']}")
        print("=" * 88)
        print("对账判定:", "RECONCILED —— 主边双写联查全部一致" if report["ok"]
              else "RECONCILE_RED —— 存在缺边/孤儿/双主，禁止判齐套")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
