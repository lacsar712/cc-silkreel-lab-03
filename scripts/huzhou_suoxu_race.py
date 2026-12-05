#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""湖州现场 · 索绪缺边并发双请求脚本（双会话抢同一 cook_batch）。

演练场景（sr03 收口甲路径）
----------------------------
1. 用 dispatcher 账号建立**两个独立会话**（两次登录、两个会话令牌/ Cookie）；
2. 经煮茧锅次写口准备一个「已完成（可索）」的已煮批次；
3. 两个会话在 Barrier 处同时向 ``POST /api/brushings`` 发起登记，
   各自使用不同 brush_no、同一 cook_no；
4. 收口校验：恰好一路 200、一路 400（拒因含同批已登记）；该批
   brushing_desk 主行恰 1、denier_test 目标边恰 1；``/api/gate/handoff``
   齐套灯 green；煮茧锅次详情仍停在「已完成/可索」；拒因进索绪拒单簿。

退出码：0 = 收口成立（一路成功一路拒）；1 = 出现双主行/假绿等失控；2 = 脚本/环境错误。

示例：
    python scripts/huzhou_suoxu_race.py --base-url http://127.0.0.1:14000
    python scripts/huzhou_suoxu_race.py --base-url http://127.0.0.1:14002 --cook-no COOK-HZ-NIGHT-01
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import uuid
from typing import Any

import requests


def login(base: str, username: str, password: str, tag: str) -> requests.Session:
    s = requests.Session()
    r = s.post(
        base + "/api/login",
        json={"username": username, "password": password},
        timeout=10,
    )
    r.raise_for_status()
    data = r.json()
    token = data.get("token") or ""
    if token:
        s.headers["X-Silkreel-Token"] = token
    print(f"[{tag}] 登录成功 user={data.get('user', {}).get('username')} role={data.get('user', {}).get('role')} token={token[:8]}…")
    return s


def setup_cook(session: requests.Session, base: str, cook_no: str) -> None:
    payload = {
        "cook_no": cook_no,
        "intake_no": "INTA-HZ-NIGHT",
        "pot_c": 94.6,
        "status": "已完成",
        "note": "湖州夜班·已煮批次（登记前停在可索）",
        "actor": "湖州夜班·煮茧工",
    }
    r = session.post(base + "/api/cooks", json=payload, timeout=10)
    if r.status_code == 200:
        print(f"[setup] 已建/确认已煮批次 {cook_no}（status=已完成）")
    else:
        # 可能批次已存在于持久库；不阻断，后续以联查为准。
        print(f"[setup] 建批次返回 {r.status_code}: {r.text[:200]}（继续复用既有批次）")


def main() -> int:
    ap = argparse.ArgumentParser(description="湖州索绪缺边并发双请求 · 双会话抢登记")
    ap.add_argument("--base-url", default="http://127.0.0.1:14000")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="silkreel")
    ap.add_argument("--cook-no", default="COOK-HZ-RACE-" + time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6])
    ap.add_argument("--workers", type=int, default=2, choices=[2])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    report: dict[str, Any] = {"script": "huzhou_suoxu_race", "fixture": "湖州索绪缺边并发双请求",
                              "base_url": base, "cook_no": args.cook_no}
    try:
        sess_a = login(base, args.username, args.password, "会话甲·索绪工甲")
        sess_b = login(base, args.username, args.password, "会话乙·索绪工乙")
        setup_cook(sess_a, base, args.cook_no)
    except requests.RequestException as exc:
        print(f"[FATAL] 无法连接 {base}：{exc}\n请先启动后端（如 SILKREEL_PORT=14000 python backend/main.py）。")
        return 2

    brush_a = "BRUS-HZ-A-" + uuid.uuid4().hex[:10].upper()
    brush_b = "BRUS-HZ-B-" + uuid.uuid4().hex[:10].upper()
    results: list[dict[str, Any]] = []
    barrier = threading.Barrier(args.workers)
    lock = threading.Lock()

    def race(session: requests.Session, brush_no: str, tag: str, ends: float) -> None:
        barrier.wait()  # 两路同时发请求
        t0 = time.monotonic()
        try:
            r = session.post(
                base + "/api/brushings",
                json={"brush_no": brush_no, "cook_no": args.cook_no,
                      "ends_n": ends, "status": "正式",
                      "note": f"湖州夜班双会话抢登记-{tag}"},
                timeout=15,
            )
            try:
                body = r.json()
            except ValueError:
                body = {"raw": r.text[:300]}
            rec = {"tag": tag, "brush_no": brush_no, "status": r.status_code,
                   "error": body.get("error"), "item_id": (body.get("item") or {}).get("id"),
                   "elapsed_ms": round((time.monotonic() - t0) * 1000, 1)}
        except requests.RequestException as exc:
            rec = {"tag": tag, "brush_no": brush_no, "status": 0, "error": repr(exc),
                   "elapsed_ms": round((time.monotonic() - t0) * 1000, 1)}
        with lock:
            results.append(rec)
        print(f"[race] {tag} brush={brush_no} -> HTTP {rec['status']} "
              f"{('拒因: ' + rec['error']) if rec.get('error') else ('主行 id=' + str(rec.get('item_id')))} "
              f"({rec['elapsed_ms']}ms)")

    threads = [
        threading.Thread(target=race, args=(sess_a, brush_a, "会话甲", 3180.0)),
        threading.Thread(target=race, args=(sess_b, brush_b, "会话乙", 3220.0)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # ---- 事后联查（以会话甲只读口径）----
    def get_json(path: str) -> Any:
        r = sess_a.get(base + path, timeout=10)
        r.raise_for_status()
        return r.json()

    brushings = [x for x in get_json("/api/brushings?limit=500").get("items", [])
                 if x.get("cook_no") == args.cook_no]
    deniers = get_json("/api/deniers?limit=500").get("items", [])
    linked_edges = [d for d in deniers if d.get("brush_no") in {b["brush_no"] for b in brushings}
                    or d.get("cook_no") == args.cook_no]
    handoff = get_json("/api/gate/handoff?ref=" + requests.utils.quote(args.cook_no))
    rejects = get_json("/api/brushings/rejections?cook_no=" + requests.utils.quote(args.cook_no)).get("items", [])
    cooks = [c for c in get_json("/api/cooks?limit=500").get("items", []) if c.get("cook_no") == args.cook_no]
    cook_status = cooks[0]["status"] if cooks else None

    statuses = sorted(r["status"] for r in results)
    ok_n = sum(1 for r in results if r["status"] == 200)
    reject_n = sum(1 for r in results if r["status"] == 400 and r.get("error"))
    checks = {
        "两路结果恰为 200+400": statuses == [200, 400],
        "恰好一路成功": ok_n == 1,
        "恰好一路带拒因拒绝": reject_n == 1,
        "该批正式索绪主行恰 1": len(brushings) == 1,
        "该批目标边恰 1": len(linked_edges) == 1,
        "齐套灯 green 可转纤度": handoff.get("light") == "green" and handoff.get("can_turn_denier") is True,
        "拒因已挂索绪拒单簿": len(rejects) >= 1 and bool(rejects[0].get("reason")),
        "煮茧锅次详情仍停在可索(已完成)": cook_status == "已完成",
    }
    report.update({"results": results, "brushings": brushings, "linked_edges": linked_edges,
                   "handoff": handoff, "rejections": rejects, "cook_status": cook_status,
                   "checks": checks, "passed": all(checks.values())})

    print("-" * 72)
    print(f"批次 {args.cook_no} 事后联查：主行={len(brushings)} 目标边={len(linked_edges)} "
          f"灯={handoff.get('light')} 锅次状态={cook_status} 拒单={len(rejects)}")
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    if handoff.get("reasons"):
        print("  门闩理由:", "；".join(handoff["reasons"]))
    print("-" * 72)
    print("判定：", "CONCURRENCY_CLOSED —— 同批并发只许一路成功，主边双写齐全"
          if report["passed"] else "RACE_RED —— 争用收口未成立（可能双主行/假绿）")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
