/* 缫丝茧检台 · 索绪台（sr03：甲路径同事务主边双写 / 齐套灯 / 拒因挂详情） */
(function () {
  const api = "/api/brushings";
  const title = "索绪台";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function lightHtml(h) {
    if (!h) return '<span class="light red">灯未知</span>';
    const cls = h.light === "green" ? "green" : "red";
    const txt = h.light === "green" ? "齐套·可转纤度" : "缺边·阻断转纤度";
    const why = (h.reasons && h.reasons.length) ? h.reasons.join("；") : "";
    return `<span class="light ${cls}" title="${esc(why)}">${txt}</span>`;
  }

  async function refresh() {
    const rows = await SR.get(api);
    SR.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "status", "cook_no", "brush_no", "note"]);
    const sum = await SR.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await Promise.all([loadCooks(), loadRejections()]);
  }

  async function loadCooks() {
    const box = document.getElementById("cook-register-box");
    if (!box) return;
    const [cookData, brushData] = await Promise.all([
      SR.get("/api/cooks?limit=200"),
      SR.get(api + "?limit=500"),
    ]);
    const cooks = cookData.items || [];
    const brushes = brushData.items || [];
    const byCook = new Map();
    brushes.forEach((b) => { if (b.cook_no && !byCook.has(b.cook_no)) byCook.set(b.cook_no, b); });
    if (!cooks.length) {
      box.innerHTML = '<p class="muted">暂无煮茧锅次，请先在「煮茧锅次」页登记已煮批次。</p>';
      return;
    }
    box.innerHTML = cooks.slice(0, 50).map((c) => {
      const done = byCook.get(c.cook_no);
      const cooked = /完成|正式|已封/.test(String(c.status || ""));
      return `<div class="cook-row" data-cook="${esc(c.cook_no)}">
        <span class="cook-no">${esc(c.cook_no)}
          <span class="chip ${cooked ? "ok" : "warn"}">${esc(c.status || "")}</span></span>
        <label style="flex-direction:row;align-items:center;gap:4px">ends
          <input type="number" data-ends value="3000" min="1" style="width:90px"${done ? " disabled" : ""} /></label>
        <span class="handoff-slot" data-cook="${esc(c.cook_no)}">${
          done ? '<span class="muted">已登记 ' + esc(done.brush_no) + "</span>" : '<span class="muted">未登记</span>'
        }</span>
        ${done
          ? `<button type="button" disabled>已登记</button>`
          : `<button type="button" class="btn-register">登记索绪</button>`}
      </div>`;
    }).join("");

    box.querySelectorAll(".cook-row").forEach((row) => {
      const btn = row.querySelector(".btn-register");
      if (btn) btn.onclick = () => registerFromCook(row, row.dataset.cook, btn);
    });

    // 逐行补主边齐套灯（只认真联查；缺边影子亮红灯）。
    box.querySelectorAll(".handoff-slot").forEach((slot) => {
      const cookNo = slot.dataset.cook;
      SR.get("/api/gate/handoff?ref=" + encodeURIComponent(cookNo))
        .then((h) => {
          slot.innerHTML = lightHtml(h) + (h.main ? ` <span class="muted">${esc(h.main.brush_no)}</span>` : "");
        })
        .catch(() => { slot.innerHTML = '<span class="light red">灯不可用</span>'; });
    });
  }

  async function registerFromCook(row, cookNo, btn) {
    const endsEl = row.querySelector("[data-ends]");
    const ends = Number(endsEl && endsEl.value ? endsEl.value : 3000);
    const brushNo = "BRUS-WEB-" + Date.now().toString(36).toUpperCase() + "-"
      + Math.random().toString(36).slice(2, 6).toUpperCase();
    btn.disabled = true;
    btn.textContent = "登记中…";
    try {
      const data = await SR.post(api, {
        brush_no: brushNo,
        cook_no: cookNo,
        ends_n: ends,
        status: "正式",
        note: "索绪台对已煮批次一键登记（甲路径：同事务主行+目标边）",
      });
      const mainNo = (data.item && data.item.brush_no) || brushNo;
      const edgeNo = (data.edge && data.edge.denier_no) || "";
      SR.flash(`索绪登记成功：正式主行 ${mainNo}${edgeNo ? " 与目标边 " + edgeNo : ""} 已同事务写出`, false);
      await refresh();
    } catch (ex) {
      SR.flash("索绪登记被拒（整笔回滚，正式索绪零增）：" + (ex.message || ex), true);
      btn.disabled = false;
      btn.textContent = "登记索绪";
      await loadRejections();
    }
  }

  async function loadRejections() {
    const box = document.getElementById("reject-box");
    if (!box) return;
    try {
      const data = await SR.get(api + "/rejections?limit=10");
      const items = data.items || [];
      if (!items.length) {
        box.innerHTML = '<li class="muted">暂无拒单（缺边回滚 / 同批抢单失败会在此挂因）</li>';
        return;
      }
      box.innerHTML = items.map((r) => `<li><span class="rj-meta">${esc(r.created_at || "")} · ${esc(r.actor || "")} · ${esc(r.cook_no || "")}</span>${esc(r.reason || r.detail || "")}</li>`).join("");
    } catch (e) {
      box.innerHTML = '<li class="muted">拒单簿加载失败：' + esc(e.message || e) + "</li>";
    }
  }

  function renderHandoffBox(h) {
    const el = document.getElementById("handoff-box");
    if (!el || !h) return;
    el.innerHTML = lightHtml(h)
      + (h.main ? ` <span class="muted">主行 ${esc(h.main.brush_no)} · ${esc(h.main.status || "")}</span>` : "")
      + (h.edge ? ` <span class="chip ok">目标边 ${esc(h.edge.denier_no)} / ${esc(h.edge.status || "")}</span>` : "")
      + (h.reasons && h.reasons.length
        ? `<div class="muted" style="margin-top:6px">${h.reasons.map(esc).join("；")}</div>` : "");
  }

  function bind() {
    SR.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => SR.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.ends_n !== undefined && body.ends_n !== "") body.ends_n = Number(body.ends_n);
        await SR.post(api, body);
        SR.flash(title + "已写入（主行+目标边同事务）", false);
        e.target.reset();
        await refresh();
      } catch (ex) {
        SR.flash(ex, true);
        await loadRejections();
      }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await SR.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        SR.renderReadiness(document.getElementById("readiness-box"), out.readiness);
        renderHandoffBox(out.readiness && out.readiness.handoff);
      } catch (ex) { SR.flash(ex, true); }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try { await SR.boot(title); await refresh(); }
      catch (e) { SR.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
