# silkreel-03 证据索引（湖州夜班 · 索绪缺边收口 · 甲路径）

口径当班钉死：**甲路径**——索绪登记在**同一个 SQLite 事务**内写 `brushing_desk` 正式主行 + `denier_test` 目标边；任一边缺失/写出失败 → 整笔 ROLLBACK，两张正式表对该批零改，拒因写 `audit_log`（索绪拒单簿）并随 HTTP 400 返回。不建乙路径影子账册，不做「先写主再补边」。

## 红（先复现挂红，见红后才改代码）

| 日志 | 内容 | 结果 |
|---|---|---|
| `01-red-pytest-sr03.log` | 三个红测文件首跑（修复前） | **10 failed**：a1 主行已增/边 0（夹具「索绪缺边偷过账」断言原文）；a2 无 `BrushingRegistrationError`；a3 HTTP 200 仅回主行；b 无 `reel_gate.handoff`；c1 双工两路双 OK（主行 id=1,2）；c2 双 200；c3 无 IntegrityError；另暴露 `rules.py:21 NameError: title` |
| `02-red-repro-suoxu-missing-edge.log` | 独立复现脚本 `scripts/repro_suoxu_missing_edge.py` 走旧 `create_item` | 退出码 2 `RED_REPRODUCED`（主行=1 目标边=0） |

红测文件（任务卡指定，文件名固定）：`tests/test_sr03_edge_a.py`、`tests/test_sr03_edge_b.py`、`tests/test_sr03_edge_c.py`；中文夹具名 `索绪缺边偷过账` 在 `test_sr03_edge_a.py`。

## 绿（修复后）

| 日志 | 内容 | 结果 |
|---|---|---|
| `03-green-pytest-sr03.log` | 三个 sr03 文件首跑全绿 | **10 passed** |
| `04-green-repro-suoxu-missing-edge.log` | 同一复现脚本改后重跑 | `GREEN_CLOSED`（主行 1 / 目标边 1 / 联查成对 1），退出 0 |
| `05-full-pytest.log` | 全量 pytest（修复中期） | **12 passed** |
| `06-green-pytest-final.log` | 最终 `deniers_svc.targets_for_cook` NULLIF 兼容编辑后重跑三文件 | **10 passed in 28.24s** |
| `11-full-pytest-final.log` | 最终全量 `pytest tests/` | **12 passed in 33.64s** |

##  live HTTP / 脚本交付物（对 127.0.0.1:14000 实跑，服务器日志 `00-server.log` 无 Traceback / 无 500）

| 日志 | 脚本 | 结果 |
|---|---|---|
| `07-huzhou-race.log` | `scripts/huzhou_suoxu_race.py`（两个独立 requests 会话=两名索绪工，Barrier 同时抢同一已煮批） | **8/8 PASS，`CONCURRENCY_CLOSED`，退出 0**：两路恰 200+400；主行=1、目标边=1、灯 green、拒单簿=1、锅次仍 `已完成` |
| `08-five-page-walk.log` | `scripts/sr03_five_page_walk.py`（索绪台→纤度检定→煮茧锅次→切断落绪→公检标签 + observer 403 旁证） | **23/23 PASS，`FIVE_PAGES_CLOSED`，退出 0** |
| `09-reconcile-e2e.log` | `scripts/sr03_main_edge_reconcile.py --db /tmp/sr03-e2e-data/silkreel.sqlite3`（即上面 live 服务器库） | 退出 1 `RECONCILE_RED`：本次 sr03 两批（RACE/WALK）主边**成对齐全**、双主 0；仅余快照自带种子历史行 `COOK-03/BRUS-03`（待索主行缺边）与 `BRUS-04/DENI-04`（孤儿边）——严格对账如实挂红，正是闸灯不得假绿的演示 |
| `10a-clean-demo-setup.log` | 干净库（仅 ensure_db+ensure_users+甲路径登记 2 批 + 1 次同批拒单）建库过程 | 两批双写成功；重复批 `DUP_REJECTED` |
| `10-reconcile-clean.log` | 同一对账脚本对干净甲路径库 | 退出 0 `RECONCILED`：成对齐全 2，缺边 0 / 孤儿 0 / 双主 0 |

## 复跑命令

```bash
# 测试环境（系统 Python 受 PEP 668 限制，使用既有 venv）
PYTHONPATH=/workspace/backend /tmp/sr03venv/bin/python -m pytest \
  tests/test_sr03_edge_a.py tests/test_sr03_edge_b.py tests/test_sr03_edge_c.py -q

# 起服务器（持久数据目录，首启建库约数秒）
SILKREEL_DATA=/tmp/sr03-e2e-data SILKREEL_PORT=14000 \
  PYTHONPATH=/workspace/backend /tmp/sr03venv/bin/python /workspace/backend/main.py

# 三个交付脚本（venv 内含 requests 2.32.3）
/tmp/sr03venv/bin/python /workspace/scripts/huzhou_suoxu_race.py --base-url http://127.0.0.1:14000
/tmp/sr03venv/bin/python /workspace/scripts/sr03_five_page_walk.py --base-url http://127.0.0.1:14000
/tmp/sr03venv/bin/python /workspace/scripts/sr03_main_edge_reconcile.py --db /tmp/sr03-e2e-data/silkreel.sqlite3
/tmp/sr03venv/bin/python /workspace/scripts/repro_suoxu_missing_edge.py
```

## 四条收口 ↔ 落点

1. **正式索绪计数不增**：`brushings_svc.register_brushing` 事务内主+边，边失败/任何异常 ROLLBACK；唯一索引 `ux_brushing_desk_cook_no` + `BEGIN IMMEDIATE` 硬保同批一行（a2/a3、c1/c2/c3、race 8 检、walk 第 1 页）。
2. **拒因挂在索绪详情**：`_record_rejection` 写 `audit_log`（action=`索绪登记拒单`，JSON detail 含 reason/code/cook_no），`GET /api/brushings/rejections`，前端索绪台「索绪拒因」卡片渲染（a3、race、walk）。
3. **目标边表零行（缺边时）**：同事务 `write_target_edge` 失败即整笔回滚；`deniers_svc.targets_for_cook` 联查缺边返回空，纤度页红字「读不到目标」（a2、b4、walk 第 2 页）。
4. **同批并发只许一路成功**：`BEGIN IMMEDIATE` 写锁串行 + 预检 + 唯一索引兜底，`IntegrityError` 映射为同批拒单；线程 Barrier 与双 HTTP 会话双脚本均验证（c1/c2/c3、`07`）。

闸灯口径：`reel_gate.handoff/edge_audit` 用主 LEFT JOIN 边 + 孤儿反查，**只认真联查成对**；缺边主行与孤儿影子边一律 red、`can_turn_denier=false`（b1/b2/b4）。
