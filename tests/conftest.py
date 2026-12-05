# -*- coding: utf-8 -*-
"""pytest 引导：把 backend/ 加入 sys.path，使测试可直接 `import db` / `from services import ...`。

任务卡要求 tests/test_sr03_edge_a|b|c.py 先红后绿；本引导对任何运行方式
（`pytest tests/...`、`PYTHONPATH=backend pytest ...`）都成立。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
