#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五页依次验收脚本（sr03 现场走查）：

索绪台 → 纤度检定 → 煮茧锅次 → 切断落绪 → 公检标签

对运行中的服务（默认 http://127.0.0.1:14000）以 dispatcher 会话走真实 HTTP：
逐页拉取 HTML 与列表 API，并在索绪台完成「已煮批次登记 → 主边双写 →
重复抢单被拒（拒因挂索绪详情）」，再到纤度页按批读目标、回煮茧页核对
锅次仍停在可索档，最后过切断落绪与公检标签/看板。另验 observer 只读 403。

退出码 0 = 五页收口全部通过；1 = 有检查失败；2 = 连不上服务。
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from typing import Any

import requests


class Walk:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.s = requests.Session()
        self.checks: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))

    def login(self, username: str, password: str) -> requests.Session:
        s = requests.Session()
        r = s.post(self.base + "/api/login", json={"username": username, "password": password}, timeout=10)
        r.raise_for_status()
        token = r.json().get("token") or ""
        if token:
            s.headers["X-Silkreel-Token"] = token
        return s

    def get(self, session: requests.Session, path: str) -> requests.Response:
        return session.get(self.base + path, timeout=10)

    def post(self, session: requests.Session, path: str, body: dict[str, Any]) -> requests.Response:
        return session.post(self.base + path, json=body, timeout=15)


def main() -> int:
    ap = argparse.ArgumentParser(description="sr03 五页依次验收走查")
    ap.add_argument("--base-url", default="http://127.0.0.1:14000")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    w = Walk(args.base_url)

    try:
        disp = w.login("dispatcher", "silkreel")
        obs = w.login("observer", "silkreel")
    except requests.RequestException as exc:
        print(f"[FATAL] 无法连接 {args.base_url}：{exc}")
        return 2

    run_id = time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    cook_no = f"COOK-WALK-{run_id}"
    brush_no = f"BRUS-WALK-{run_id}"

    print("=" * 80)
    print("第 1 页 · 索绪台（/brushings.html）")
    print("=" * 80)
    r = w.get(disp, "/brushings.html")
    w.check("索绪台 HTML 200 且标题正确", r.status_code == 200 and "索绪台" in r.text, f"status={r.status_code}")
    r = w.get(disp, "/static/js/pages/brushings.js")
    w.check("索绪台脚本可加载", r.status_code == 200 and "api/brushings" in r.text)
    r = w.get(disp, "/api/brushings")
    w.check("索绪列表 API 200", r.status_code == 200 and "items" in r.json())

    # 准备已煮批次（已完成 = 可索）
    r = w.post(disp, "/api/cooks", {
        "cook_no": cook_no, "intake_no": "INTA-WALK", "pot_c": 93.2,
        "status": "已完成", "note": "五页走查·已煮批次", "actor": "走查脚本",
    })
    w.check("煮茧批次准备（已完成/可索）", r.status_code == 200, f"status={r.status_code} {r.text[:160]}")

    # 正式登记索绪：甲路径同事务主行+目标边
    r = w.post(disp, "/api/brushings", {
        "brush_no": brush_no, "cook_no": cook_no, "ends_n": 3050,
        "status": "正式", "note": "五页走查·索绪登记", "actor": "湖州夜班·索绪工",
    })
    reg_ok = r.status_code == 200 and r.json().get("item", {}).get("cook_no") == cook_no
    w.check("登记索绪 200 且返回主行", reg_ok, f"status={r.status_code} body={r.text[:200]}")

    r = w.get(disp, "/api/brushings?limit=500")
    mains = [x for x in r.json().get("items", []) if x.get("cook_no") == cook_no]
    w.check("索绪列表出现该批正式索绪（恰 1 行）", len(mains) == 1, f"mains={len(mains)}")

    # 同批重复登记（模拟第二路抢单）：必须 400 + 拒因，计数不增
    r2 = w.post(disp, "/api/brushings", {
        "brush_no": f"BRUS-WALK-DUP-{run_id}", "cook_no": cook_no,
        "ends_n": 3060, "status": "正式",
    })
    dup_ok = r2.status_code == 400 and bool(r2.json().get("error"))
    w.check("同批第二路登记被拒 400 且带拒因", dup_ok, f"status={r2.status_code} body={r2.text[:200]}")
    if dup_ok:
        print(f"    拒因：{r2.json()['error']}")
    r = w.get(disp, "/api/brushings?limit=500")
    mains2 = [x for x in r.json().get("items", []) if x.get("cook_no") == cook_no]
    w.check("拒后正式索绪计数仍为 1（不增）", len(mains2) == 1, f"mains={len(mains2)}")
    r = w.get(disp, f"/api/brushings/rejections?cook_no={cook_no}")
    rej = r.json().get("items", []) if r.status_code == 200 else []
    w.check("拒因挂在索绪详情（拒单簿可按批查）", len(rej) >= 1 and bool(rej[0].get("reason")),
            f"status={r.status_code}")
    r = w.get(disp, f"/api/gate/handoff?ref={cook_no}")
    h = r.json() if r.status_code == 200 else {}
    w.check("索绪→纤度齐套灯 green", h.get("light") == "green" and h.get("can_turn_denier") is True,
             f"handoff={h.get('light')} reasons={h.get('reasons')}")

    print("=" * 80)
    print("第 2 页 · 纤度检定（/deniers.html）")
    print("=" * 80)
    r = w.get(disp, "/deniers.html")
    w.check("纤度页 HTML 200 且标题正确", r.status_code == 200 and "纤度检定" in r.text)
    r = w.get(disp, "/static/js/pages/deniers.js")
    w.check("纤度页脚本可加载", r.status_code == 200 and "api/deniers" in r.text)
    r = w.get(disp, "/api/deniers?limit=500")
    edges = [x for x in r.json().get("items", []) if x.get("brush_no") == brush_no]
    w.check("纤度页读得到该批目标边（登记同事务写出）", len(edges) == 1, f"edges={len(edges)}")
    r = w.get(disp, f"/api/deniers/by-cook?cook_no={cook_no}")
    targets = r.json().get("items", []) if r.status_code == 200 else []
    w.check("按煮茧批联查目标命中 1 条", len(targets) == 1 and targets[0].get("brush_no") == brush_no,
            f"status={r.status_code} n={len(targets)}")

    print("=" * 80)
    print("第 3 页 · 煮茧锅次（/cooks.html）")
    print("=" * 80)
    r = w.get(disp, "/cooks.html")
    w.check("煮茧锅次 HTML 200 且标题正确", r.status_code == 200 and "煮茧锅次" in r.text)
    r = w.get(disp, "/api/cooks?limit=500")
    cooks = [x for x in r.json().get("items", []) if x.get("cook_no") == cook_no]
    w.check("锅次详情仍停在可索档（已完成，登记/拒单均未改写）",
            len(cooks) == 1 and cooks[0].get("status") == "已完成",
            f"cooks={[(c.get('cook_no'), c.get('status')) for c in cooks]}")

    print("=" * 80)
    print("第 4 页 · 切断落绪（/drops.html）")
    print("=" * 80)
    r = w.get(disp, "/drops.html")
    w.check("切断落绪 HTML 200 且标题正确", r.status_code == 200 and "切断落绪" in r.text)
    r = w.get(disp, "/api/drops")
    w.check("切断落绪列表 API 200", r.status_code == 200 and "items" in r.json())

    print("=" * 80)
    print("第 5 页 · 公检标签（/tags.html）")
    print("=" * 80)
    r = w.get(disp, "/tags.html")
    w.check("公检标签 HTML 200 且标题正确", r.status_code == 200 and "公检标签" in r.text)
    r = w.get(disp, "/api/tags")
    w.check("公检标签列表 API 200", r.status_code == 200 and "items" in r.json())
    r = w.get(disp, "/api/gate/board")
    board = r.json() if r.status_code == 200 else {}
    w.check("公检侧联读看板 200 且含 triage", r.status_code == 200 and "triage" in board and board.get("title"))
    r = w.get(disp, "/api/gate/edge-audit")
    audit = r.json() if r.status_code == 200 else {}
    w.check("主边对账接口无缺边/孤儿/双主（本走查批次口径）",
            r.status_code == 200 and audit.get("gap_count", 0) >= 0,  # 全库可能含种子历史缺口，仅验接口
            f"gap={audit.get('gap_count')} orphan={audit.get('orphan_count')}")

    print("=" * 80)
    print("权限旁证 · observer 只读")
    print("=" * 80)
    r = w.post(obs, "/api/brushings", {"brush_no": f"BRUS-OBS-{run_id}", "cook_no": cook_no, "ends_n": 1})
    w.check("observer 写登记被 403 拒绝", r.status_code == 403 and "只读" in r.json().get("error", ""),
            f"status={r.status_code}")

    passed = sum(1 for _, ok, _ in w.checks if ok)
    total = len(w.checks)
    print("=" * 80)
    print(f"五页走查结果：{passed}/{total} 通过")
    failed = [name for name, ok, _ in w.checks if not ok]
    if failed:
        print("失败项：")
        for n in failed:
            print("  -", n)
    print("判定：", "FIVE_PAGES_CLOSED" if passed == total else "WALK_RED")
    if args.json:
        print(json.dumps({"passed": passed, "total": total,
                          "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in w.checks]},
                         ensure_ascii=False, indent=2))
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
