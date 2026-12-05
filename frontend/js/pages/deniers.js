/* 缫丝茧检台 · 纤度检定（sr03：按批主边联查读目标，缺边不亮绿） */
(function () {
  const api = "/api/deniers";
  const title = "纤度检定";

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

  function renderTargetTable(el, rows) {
    if (!el) return;
    if (!rows || !rows.length) {
      el.innerHTML = '<p class="muted">该批读不到纤度目标边（索绪缺边或尚未登记）——门闩红灯，不得转纤度。</p>';
      return;
    }
    const keys = ["id", "denier_no", "brush_no", "cook_no", "denier", "status", "note"];
    el.innerHTML = '<table class="target-table"><thead><tr>'
      + keys.map((k) => `<th>${k}</th>`).join("") + "</tr></thead><tbody>"
      + rows.map((r) => "<tr>" + keys.map((k) => `<td>${esc(r[k] == null ? "" : r[k])}</td>`).join("") + "</tr>").join("")
      + "</tbody></table>";
  }

  async function lookupTarget() {
    const cook = (document.getElementById("target-cook").value || "").trim();
    const out = document.getElementById("target-out");
    const lightBox = document.getElementById("target-light");
    if (!cook) { SR.flash("请输入煮茧批号 cook_no", true); return; }
    try {
      const [targets, h] = await Promise.all([
        SR.get(api + "/by-cook?cook_no=" + encodeURIComponent(cook)),
        SR.get("/api/gate/handoff?ref=" + encodeURIComponent(cook)),
      ]);
      renderTargetTable(out, targets.items || []);
      if (lightBox) {
        lightBox.innerHTML = lightHtml(h)
          + (h.main ? ` <span class="muted">索绪主行 ${esc(h.main.brush_no)} · ${esc(h.main.status || "")}</span>` : "")
          + (h.edge ? ` <span class="chip ok">目标边 ${esc(h.edge.denier_no)} / ${esc(h.edge.status || "")}</span>` : "");
      }
    } catch (ex) {
      SR.flash(ex, true);
    }
  }

  async function refresh() {
    const rows = await SR.get(api);
    SR.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "brush_no", "cook_no", "note"]);
    const sum = await SR.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  function renderHandoffBox(h) {
    const el = document.getElementById("handoff-box");
    if (!el || !h) return;
    el.innerHTML = lightHtml(h)
      + (h.main ? ` <span class="muted">主行 ${esc(h.main.brush_no)}</span>` : "")
      + (h.edge ? ` <span class="chip ok">目标边 ${esc(h.edge.denier_no)}</span>` : "")
      + (h.reasons && h.reasons.length
        ? `<div class="muted" style="margin-top:6px">${h.reasons.map(esc).join("；")}</div>` : "");
  }

  function bind() {
    SR.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => SR.flash(e, true));
    document.getElementById("btn-target").onclick = () => lookupTarget().catch((e) => SR.flash(e, true));
    document.getElementById("target-cook").addEventListener("keydown", (e) => {
      if (e.key === "Enter") lookupTarget().catch((err) => SR.flash(err, true));
    });
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.denier !== undefined && body.denier !== "") body.denier = Number(body.denier);
        await SR.post(api, body);
        SR.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { SR.flash(ex, true); }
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
