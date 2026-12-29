// @ts-nocheck
// 構成図のプレビュー (diagramPreview.ts) の Webview 側。SVG の data-host / data-site / data-site-type / data-link で行へ飛ぶ。
(function () {
  const vscode = acquireVsCodeApi();
  const diagram = document.getElementById("diagram");
  const statusEl = document.getElementById("status");
  const viewEl = document.getElementById("view");
  const layerSel = document.getElementById("layer");
  const pin = document.getElementById("pin");
  const routingSel = document.getElementById("routing");
  let current = null;

  const VIEW_JA = { device: "機器の周り", site: "拠点", concept: "構想 (拠点の型)", wide: "広域", overlay: "オーバーレイ" };

  const prev = vscode.getState();
  if (prev && prev.svg) {
    show(prev.svg, prev.focus || []);
  }

  layerSel.addEventListener("change", () => vscode.postMessage({ type: "layer", value: layerSel.value }));
  routingSel.addEventListener("change", () => vscode.postMessage({ type: "routing", value: routingSel.value }));
  pin.addEventListener("change", () => vscode.postMessage({
    type: "pin", value: pin.checked,
    view: current && current.view, device: current && current.device, site: current && current.site,
    overlay_id: current && current.overlay_id,
  }));
  document.getElementById("refresh").addEventListener("click", () => vscode.postMessage({ type: "refresh" }));

  window.addEventListener("message", (ev) => {
    const m = ev.data;
    if (m.type === "loading") {
      statusEl.textContent = "更新中…";
    } else if (m.type === "status") {
      statusEl.textContent = m.message || "";
    } else if (m.type === "error") {
      statusEl.textContent = m.message || "";
      statusEl.className = "error";
    } else if (m.type === "preview") {
      apply(m);
    }
  });

  function apply(m) {
    const d = m.data;
    statusEl.className = "";
    pin.checked = !!m.pinned;
    routingSel.value = m.routing || "";
    setLayers(d.layers || [], m.layerChosen);
    const what = [VIEW_JA[d.view] || d.view || "", d.device || d.site || (d.overlay_id || "").replace(/^overlay:/, "")].filter(Boolean).join(": ");
    viewEl.textContent = what + (d.layer ? ` ・ レイヤー ${d.layer}` : "");
    const notes = [];
    if (m.expand) notes.push(m.expand);
    if (d.warnings && d.warnings.length) notes.push(`推測 ${d.warnings.length} 件`);
    if (d.svg) {
      current = d;
      show(d.svg, d.focus || []);
      vscode.setState({ svg: d.svg, focus: d.focus || [] });
      statusEl.textContent = notes.join(" ・ ");
      statusEl.title = (d.warnings || []).join("\n");
    } else {
      statusEl.textContent = [d.message || "描けません (前の図のまま)"].concat(notes).join(" ・ ");
    }
  }

  function setLayers(layers, chosen) {
    const keep = chosen === undefined ? "auto" : chosen;
    const want = ["auto", ""].concat(layers);
    const have = Array.from(layerSel.options).map((o) => o.value);
    if (want.join("|") !== have.join("|")) {
      layerSel.innerHTML = "";
      for (const v of want) {
        const o = document.createElement("option");
        o.value = v;
        o.textContent = v === "auto" ? "カーソルに任せる" : v === "" ? "なし" : v;
        layerSel.appendChild(o);
      }
    }
    layerSel.value = want.includes(keep) ? keep : "auto";
  }

  function show(svg, focus) {
    diagram.innerHTML = svg;
    const el = diagram.querySelector("svg");
    if (el) {
      el.removeAttribute("height");
      el.style.maxWidth = "100%";
      el.style.height = "auto";
    }
    const bind = (sel, kind, attr) => diagram.querySelectorAll(sel).forEach((n) => {
      n.classList.add("d2v-click");
      n.addEventListener("click", (e) => {
        e.stopPropagation();
        vscode.postMessage({ type: "jump", kind, id: n.getAttribute(attr) });
      });
    });
    bind("[data-host]", "device", "data-host");
    bind("[data-site]", "site", "data-site");
    bind("[data-site-type]", "site-type", "data-site-type");
    bind("[data-links]", "circuit", "data-link");
    diagram.querySelectorAll("[data-host]").forEach((n) => {
      if (focus.includes(n.getAttribute("data-host"))) n.classList.add("d2v-focus");
    });
  }
})();
