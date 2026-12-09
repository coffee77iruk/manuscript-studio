import * as pdfjsLib from "./vendor/pdf.min.mjs";

pdfjsLib.GlobalWorkerOptions.workerSrc = "./assets/vendor/pdf.worker.min.mjs";

const $ = (id) => document.getElementById(id);
const LABELS = { manuscript: "Manuscript", twocolumn: "Two-column" };
const store = {
  get: (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set: (k, v) => localStorage.setItem(k, JSON.stringify(v)),
};
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function toast(msg, ms = 2200) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), ms);
}

async function api(path, { method = "GET", json, body, headers = {} } = {}) {
  const init = { method, headers: { ...headers }, cache: "no-store" };
  if (method !== "GET") init.headers["X-Paper-Editor"] = "1";
  if (json !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(json); }
  else if (body !== undefined) init.body = body;
  const r = await fetch(withPaper(path), init);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  return { ok: r.ok, status: r.status, data };
}

// ===========================================================================
// Papers: the workspace holds one folder per paper, and this page shows one of them
// (?paper=<folder name>; without it, the paper opened last).
// ===========================================================================
const QUERY = new URLSearchParams(location.search);
let PAPERS = [];
let PAPER = null;
function withPaper(path) {
  if (!PAPER || path.startsWith("/api/papers")) return path;
  return `${path}${path.includes("?") ? "&" : "?"}paper=${encodeURIComponent(PAPER)}`;
}
try { PAPERS = (await api("/api/papers")).data?.papers || []; } catch (e) { console.error(e); }
PAPER = (PAPERS.find((x) => x.id === (QUERY.get("paper") ?? store.get("paper", null))) || PAPERS[0])?.id ?? null;
if (PAPER) {
  store.set("paper", PAPER);
  if (QUERY.get("paper") !== PAPER) { QUERY.set("paper", PAPER); history.replaceState(null, "", `?${QUERY}`); }
}
// Open tabs, unsaved drafts and scroll positions are kept per paper, under "p:<paper>:<key>".
const pkey = (k) => `p:${PAPER}:${k}`;
const pstore = {
  get: (k, d) => store.get(pkey(k), d),
  set: (k, v) => store.set(pkey(k), v),
  remove: (k) => localStorage.removeItem(pkey(k)),
};
if (PAPER && !store.get("paperState", false)) {
  // First run since the studio holds several papers: state saved before belongs to the paper open then.
  for (const k of Object.keys(localStorage)) {
    if (["tabs", "file", "openDirs"].includes(k) || /^(draft|view|pdfpos):/.test(k)) {
      localStorage.setItem(pkey(k), localStorage.getItem(k));
      localStorage.removeItem(k);
    }
  }
  store.set("paperState", true);
}

// ===========================================================================
// Panels and splitters
// ===========================================================================
// ?view=editor or ?view=pdf shows a single area, so the two can be opened side by side.
// The two tabs reach each other through /api/nav.
const VIEW = ["editor", "pdf"].includes(QUERY.get("view")) ? QUERY.get("view") : null;
const panels = Object.assign({ editor: true, pdf: true, tree: true }, store.get("panels2", {}));
delete panels.chat;
if (VIEW) Object.assign(panels, { editor: VIEW === "editor", pdf: VIEW === "pdf", tree: store.get("treeOpen", true) });
document.body.classList.toggle("single", !!VIEW);
document.title = `${PAPER || "Studio"} · ${VIEW === "pdf" ? "PDF" : VIEW === "editor" ? "편집기" : "manuscript"}`;
function applyPanels() {
  for (const p of ["editor", "pdf", "tree"]) document.body.classList.toggle(`no-${p}`, !panels[p]);
  for (const b of $("panelToggles").children) b.classList.toggle("on", panels[b.dataset.panel]);
  if (VIEW) store.set("treeOpen", panels.tree); else store.set("panels2", panels);
  setTimeout(() => cm.refresh(), 30);
}
for (const b of $("panelToggles").children) {
  b.onclick = () => {
    panels[b.dataset.panel] = !panels[b.dataset.panel];
    if (!panels.editor && !panels.pdf) panels[b.dataset.panel] = true;
    applyPanels();
  };
}
$("treeToggle").onclick = () => { panels.tree = !panels.tree; applyPanels(); };

const sizes = Object.assign({ left: "50%", tree: "200px" }, store.get("sizes2", {}));
function applySizes() {
  const s = document.documentElement.style;
  s.setProperty("--left", sizes.left);
  s.setProperty("--tree", sizes.tree);
}
applySizes();
function dragSplit(el, onMove) {
  el.addEventListener("mousedown", (e) => {
    e.preventDefault();
    el.classList.add("drag");
    document.body.classList.add("dragging");
    const move = (ev) => onMove(ev);
    const up = () => {
      el.classList.remove("drag");
      document.body.classList.remove("dragging");
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      store.set("sizes2", sizes);
      cm.refresh();
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  });
}
dragSplit($("mainSplit"), (ev) => {
  const r = $("ws").getBoundingClientRect();
  sizes.left = `${Math.min(80, Math.max(22, ((ev.clientX - r.left) / r.width) * 100)).toFixed(1)}%`;
  applySizes();
});
dragSplit($("treeSplit"), (ev) => {
  const r = $("editorCard").getBoundingClientRect();
  sizes.tree = `${Math.min(420, Math.max(130, ev.clientX - r.left))}px`;
  applySizes();
});

// ===========================================================================
// PDF preview
// ===========================================================================
const pdfPane = $("pdfPane");
const viewport = $("viewport");
let layout = store.get("layout", "manuscript");
let zoom = store.get("zoom", "fit");
let status = {};
let shownKey = null;
let cachedDoc = null;
let pages = [];
let observer = null;
let renderGen = 0;
let pendingAnchor = null;
let currentScale = 1;
const dpr = () => window.devicePixelRatio || 1;

function docFraction() {
  const h = pdfPane.scrollHeight - pdfPane.clientHeight;
  return h > 0 ? pdfPane.scrollTop / h : 0;
}
function anchor() {
  const y = pdfPane.scrollTop;
  for (let i = 0; i < pages.length; i++) {
    const d = pages[i].div;
    if (d.offsetTop + d.offsetHeight >= y) return { index: i, frac: Math.max(0, (y - d.offsetTop) / d.offsetHeight), doc: docFraction() };
  }
  return { index: 0, frac: 0, doc: docFraction() };
}
const scaleFor = (w) => (zoom === "fit" ? Math.max(0.3, (pdfPane.clientWidth - 40) / w) : Number(zoom));

async function renderPage(item, scale) {
  if (item.rendered || item.task) return;
  const vp = item.page.getViewport({ scale: scale * dpr() });
  item.canvas.width = Math.floor(vp.width);
  item.canvas.height = Math.floor(vp.height);
  item.task = item.page.render({ canvasContext: item.canvas.getContext("2d"), viewport: vp });
  try { await item.task.promise; item.rendered = true; addTextLayer(item, scale); }
  catch (e) { if (e?.name !== "RenderingCancelledException") console.error(e); }
  finally { item.task = null; }
}
// Selectable text over the rendered page (drag to select, Ctrl+C to copy). The manuscript's line
// numbers (digits in the left margin) are not selectable, so copied text has no line numbers.
const LINE_NUMBER_MAX_X = 46;  // pt from the left edge; the text starts at about 51 pt
async function addTextLayer(item, scale) {
  if (item.textLayer) return;
  const div = document.createElement("div");
  div.className = "textLayer";
  item.div.style.setProperty("--scale-factor", scale);
  item.textLayer = div;
  try {
    const content = await item.page.getTextContent();
    if (item.textLayer !== div) return;
    const tl = new pdfjsLib.TextLayer({ textContentSource: content, container: div, viewport: item.page.getViewport({ scale }) });
    await tl.render();
    const maxLeft = (100 * LINE_NUMBER_MAX_X) / (item.page.view[2] - item.page.view[0]);  // spans are placed in % of page width
    for (const span of tl.textDivs) {
      if (/^\s*\d+\s*$/.test(span.textContent) && parseFloat(span.style.left) < maxLeft) span.classList.add("lineno");
    }
    const end = document.createElement("div");
    end.className = "endOfContent";
    div.append(end);
    div.addEventListener("mousedown", () => div.classList.add("selecting"));
    item.div.append(div);
  } catch (e) { console.error(e); item.textLayer = null; }
}
document.addEventListener("mouseup", () => document.querySelectorAll(".textLayer.selecting").forEach((d) => d.classList.remove("selecting")));

// Copy from the PDF as running text: lines broken only by TeX's line breaking are joined with a
// space; a line that ends short of the column edge, or a next line that starts indented, keeps
// the line break (paragraph end). A word hyphenated at a line end is rejoined when the source
// file has the unhyphenated word.
function pdfLinesFromSelection(range) {
  const spans = [...viewport.querySelectorAll(".textLayer span")].filter((s) =>
    !s.classList.contains("lineno") && !s.classList.contains("markedContent") && s.textContent && range.intersectsNode(s));
  const lines = [];
  for (const span of spans) {
    const tn = span.firstChild;
    const start = tn === range.startContainer ? range.startOffset : 0;
    const end = tn === range.endContainer ? range.endOffset : span.textContent.length;
    const text = span.textContent.slice(start, end);
    const r = span.getBoundingClientRect();
    const page = span.closest(".page");
    const prev = lines[lines.length - 1];
    if (prev && prev.page === page && Math.abs(r.top - prev.top) < Math.max(r.height, prev.height) * 0.5) {
      prev.text += text; prev.right = Math.max(prev.right, r.right); prev.left = Math.min(prev.left, r.left);
    } else lines.push({ page, text, top: r.top, height: r.height, left: r.left, right: r.right });
  }
  return lines;
}
function columnBounds(page, line) {
  // body text edges of the column that holds this line, from all lines on the page
  const pr = page.getBoundingClientRect();
  const two = layout === "twocolumn";
  const mid = pr.left + pr.width / 2;
  const inCol = (l, r) => !two || ((line.left < mid) === (l < mid));
  const lefts = [], rights = [];
  for (const s of page.querySelectorAll(".textLayer span")) {
    if (s.classList.contains("lineno") || !s.textContent.trim()) continue;
    const r = s.getBoundingClientRect();
    if (!inCol(r.left, r.right)) continue;
    lefts.push(r.left); rights.push(r.right);
  }
  lefts.sort((a, b) => a - b); rights.sort((a, b) => a - b);
  const q = (arr, f) => arr.length ? arr[Math.min(arr.length - 1, Math.floor(f * arr.length))] : 0;
  return { left: q(lefts, 0.05), right: q(rights, 0.97) };
}
function joinPdfLines(lines) {
  const source = (docs[lastTexPath]?.doc.getValue() || "").toLowerCase();
  let out = lines[0]?.text || "";
  for (let i = 1; i < lines.length; i++) {
    const a = lines[i - 1], b = lines[i];
    const ca = columnBounds(a.page, a), cb = columnBounds(b.page, b);
    const width = Math.max(1, ca.right - ca.left);
    const shortLine = a.right < ca.right - 0.06 * width;
    const indented = b.left > cb.left + 0.02 * width && /^[A-Z0-9(\[]/.test(b.text.trimStart());
    if (shortLine || indented) { out = out.replace(/\s+$/, "") + "\n" + b.text.trimStart(); continue; }
    const head = out.replace(/\s+$/, "");
    const next = b.text.trimStart();
    const m = head.match(/([A-Za-z]+)-$/), n = next.match(/^([a-z]+)/);
    if (m && n && source.includes((m[1] + n[1]).toLowerCase()) && !source.includes(`${m[1]}-${n[1]}`.toLowerCase())) {
      out = head.slice(0, -1) + next;     // TeX hyphenation: drop the hyphen
    } else if (/-$/.test(head)) {
      out = head + next;                   // a real hyphen at the line end: keep it, no space
    } else out = head + " " + next;
  }
  return out;
}
viewport.addEventListener("copy", (ev) => {
  const sel = getSelection();
  if (!sel.rangeCount || sel.isCollapsed) return;
  const lines = pdfLinesFromSelection(sel.getRangeAt(0));
  if (!lines.length) return;
  // TeX builds Å from a ring accent and A; put the character back together
  ev.clipboardData.setData("text/plain", joinPdfLines(lines).replace(/\u02da\s?A/g, "Å"));
  ev.preventDefault();
});
function unrenderPage(item) {
  if (item.task) item.task.cancel();
  if (item.rendered) { item.canvas.width = 0; item.canvas.height = 0; item.rendered = false; }
  if (item.textLayer) { item.textLayer.remove(); item.textLayer = null; }
}
// One pdf.js worker for all documents: starting a new worker for every compile cost about 0.5-1 s.
let pdfWorker = null;
const sharedPdfWorker = () => (pdfWorker ??= new pdfjsLib.PDFWorker());
async function loadDoc(key, url) {
  if (cachedDoc?.key === key) return cachedDoc;
  const doc = await pdfjsLib.getDocument({ url, worker: sharedPdfWorker() }).promise;
  const list = await Promise.all(Array.from({ length: doc.numPages }, async (_, k) => {
    const page = await doc.getPage(k + 1);
    const vp = page.getViewport({ scale: 1 });
    return { page, w: vp.width, h: vp.height };
  }));
  const old = cachedDoc;
  cachedDoc = { key, doc, list };
  if (old) setTimeout(() => old.doc.destroy(), 2000);
  return cachedDoc;
}
function updatePageInfo() {
  if (!pages.length) { $("pageInfo").textContent = ""; return; }
  const mid = pdfPane.scrollTop + pdfPane.clientHeight / 3;
  let cur = 1;
  for (let i = 0; i < pages.length; i++) if (pages[i].div.offsetTop <= mid) cur = i + 1;
  $("pageInfo").textContent = `${cur} / ${pages.length}`;
}
pdfPane.addEventListener("scroll", updatePageInfo, { passive: true });
let pdfPosTimer = null;
pdfPane.addEventListener("scroll", () => {
  clearTimeout(pdfPosTimer);
  pdfPosTimer = setTimeout(() => { if (pages.length && shownKey) pstore.set(`pdfpos:${layout}`, anchor()); }, 250);
}, { passive: true });

async function showPdf({ keepPage = true } = {}) {
  const st = status[layout];
  $("openPdf").href = `/pdf/${encodeURIComponent(PAPER)}/${layout}.pdf`;
  if (!st?.version) {
    viewport.innerHTML = `<p class="chat-empty">아직 컴파일된 PDF가 없어요.</p>`;
    shownKey = null;
    return;
  }
  if (pdfPane.clientWidth === 0) return;
  const my = ++renderGen;
  const key = `${layout}@${st.version}`;
  // after a page reload there are no pages yet: start where this layout was last viewed
  const where = pendingAnchor || (pages.length ? anchor() : pstore.get(`pdfpos:${layout}`, null) || anchor());
  pendingAnchor = null;
  let entry;
  try { entry = await loadDoc(key, `/pdf/${encodeURIComponent(PAPER)}/${layout}.pdf?v=${st.version}`); }
  catch (e) { console.error(e); return; }
  if (my !== renderGen) return;
  const scale = scaleFor(entry.list[0].w);
  const next = entry.list.map((s, i) => {
    const div = document.createElement("div");
    div.className = "page";
    div.dataset.index = i;
    div.style.width = `${s.w * scale}px`;
    div.style.height = `${s.h * scale}px`;
    const canvas = document.createElement("canvas");
    div.append(canvas);
    return { div, canvas, page: s.page, rendered: false, task: null };
  });
  let idx = keepPage ? Math.min(where.index, next.length - 1) : Math.round(where.doc * (next.length - 1));
  idx = Math.max(0, idx);
  // Draw only the pages that will be on screen before swapping; the rest are drawn afterwards.
  const visible = [];
  let covered = -(keepPage ? where.frac : 0) * entry.list[idx].h * scale;
  for (let i = idx; i < next.length && covered < pdfPane.clientHeight; i++) {
    visible.push(i);
    covered += entry.list[i].h * scale + 12;
  }
  await Promise.all(visible.map((i) => renderPage(next[i], scale)));
  if (my !== renderGen) return;
  observer?.disconnect();
  pages.forEach(unrenderPage);
  pages = next;
  currentScale = scale;
  viewport.replaceChildren(...pages.map((p) => p.div));
  const t = pages[idx].div;
  pdfPane.scrollTop = t.offsetTop + (keepPage ? where.frac : 0) * t.offsetHeight;
  observer = new IntersectionObserver((entries) => {
    for (const e of entries) {
      const it = pages[Number(e.target.dataset.index)];
      if (!it || it.div !== e.target) continue;
      if (e.isIntersecting) renderPage(it, scale); else unrenderPage(it);
    }
  }, { root: pdfPane, rootMargin: "1500px 0px" });
  pages.forEach((p) => observer.observe(p.div));
  shownKey = key;
  $("zoom").textContent = `${Math.round(scale * 100)}%`;
  updatePageInfo();
}
function setZoom(z) { zoom = z; store.set("zoom", z); showPdf(); }
const baseScale = () => (zoom === "fit" ? scaleFor(cachedDoc?.list[0].w || 612) : Number(zoom));
$("zoomIn").onclick = () => setZoom(baseScale() * 1.15);
$("zoomOut").onclick = () => setZoom(baseScale() / 1.15);
$("fitBtn").onclick = () => setZoom("fit");
let lastPdfWidth = 0;
let pdfResizeTimer;
new ResizeObserver(() => {
  const w = pdfPane.clientWidth;
  if (w === lastPdfWidth) return;
  const wasHidden = lastPdfWidth === 0;
  lastPdfWidth = w;
  if (!w) return;
  clearTimeout(pdfResizeTimer);
  pdfResizeTimer = setTimeout(() => { if (wasHidden || zoom === "fit" || !shownKey) showPdf(); }, 150);
}).observe(pdfPane);
function renderLayouts() {
  const seg = $("layouts");
  const names = Object.keys(status);
  if (seg.childElementCount !== names.length) {
    seg.replaceChildren(...names.map((n) => {
      const b = document.createElement("button");
      b.textContent = LABELS[n] || n;
      b.dataset.layout = n;
      b.onclick = () => {
        if (n === layout) return;
        pendingAnchor = { index: 0, frac: 0, doc: docFraction() };
        layout = n;
        store.set("layout", n);
        renderLayouts();
        showPdf({ keepPage: false });
      };
      return b;
    }));
  }
  for (const b of seg.children) b.classList.toggle("on", b.dataset.layout === layout);
}

// ===========================================================================
// File tree
// ===========================================================================
let tree = [];
let treeVersion = null;
let diskHashes = {};
const openDirs = new Set(pstore.get("openDirs", ["figures"]));
const ext = (p) => (p && p.includes(".") ? p.split(".").pop().toLowerCase() : "");
const base = (p) => p.split("/").pop();
const FIG_EXT = ["png", "jpg", "jpeg", "pdf", "eps"];

async function loadTree() {
  const r = await api("/api/tree");
  if (r.ok) { tree = r.data.entries; renderTree(); buildInsertMenu(); }
}
function renderTree() {
  const rows = [];
  for (const e of tree) {
    const parts = e.path.split("/");
    const parents = parts.slice(0, -1);
    let hidden = false;
    for (let i = 1; i <= parents.length; i++) if (!openDirs.has(parents.slice(0, i).join("/"))) hidden = true;
    if (hidden) continue;
    const row = document.createElement("div");
    row.className = "row";
    row.style.paddingLeft = `${6 + parents.length * 14}px`;
    row.dataset.path = e.path;
    if (e.type === "dir") {
      const open = openDirs.has(e.path);
      row.innerHTML = `<span class="caret">${open ? "▼" : "▶"}</span><span class="badge dir">${open ? "📂" : "📁"}</span><span class="name"></span>`;
      row.querySelector(".name").textContent = base(e.path);
      row.onclick = () => { open ? openDirs.delete(e.path) : openDirs.add(e.path); pstore.set("openDirs", [...openDirs]); renderTree(); };
    } else {
      const x = ext(e.path);
      row.innerHTML = `<span class="caret"></span><span class="badge ${x}">${esc((x || "file").slice(0, 4).toUpperCase())}</span><span class="name"></span>`;
      row.querySelector(".name").textContent = base(e.path);
      row.title = e.editable ? e.path : `${e.path} (읽기 전용)`;
      if (e.path.startsWith("figures/") && FIG_EXT.includes(x)) {
        const b = document.createElement("button");
        b.className = "act";
        b.textContent = "삽입";
        b.title = "figure 환경으로 원고에 삽입";
        b.onclick = (ev) => { ev.stopPropagation(); insertSnippet(figureSnippet(e.path)); };
        row.append(b);
      }
      row.onclick = () => openPath(e.path);
      if (e.path === currentPath) row.classList.add("active");
    }
    rows.push(row);
  }
  $("tree").replaceChildren(...rows);
  markDirty();
}

async function uploadFiles(fileList) {
  for (const f of fileList) {
    const path = `figures/${f.name.replace(/\s+/g, "_")}`;
    let r = await api(`/api/upload?path=${encodeURIComponent(path)}`, { method: "PUT", body: f });
    if (r.status === 409 && confirm(`${path} 가 이미 있어요. 덮어쓸까요?`)) {
      r = await api(`/api/upload?path=${encodeURIComponent(path)}&overwrite=1`, { method: "PUT", body: f });
    }
    if (r.ok) { toast(`${path} 저장`); openDirs.add("figures"); pstore.set("openDirs", [...openDirs]); }
    else if (r.status !== 409) toast(r.data?.error || `업로드 실패 (${r.status})`, 3500);
  }
  await loadTree();
}
const filesEl = $("files");
filesEl.addEventListener("dragover", (e) => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); filesEl.classList.add("drop"); } });
filesEl.addEventListener("dragleave", (e) => { if (!filesEl.contains(e.relatedTarget)) filesEl.classList.remove("drop"); });
filesEl.addEventListener("drop", (e) => { e.preventDefault(); filesEl.classList.remove("drop"); uploadFiles(e.dataTransfer.files); });
$("uploadBtn").onclick = () => $("uploadInput").click();
$("uploadInput").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
$("newFileBtn").onclick = async () => {
  const path = prompt("새 파일 경로 (예: figures_src/fig01_speed.py, notes/outline.md)");
  if (!path) return;
  const r = await api("/api/file", { method: "PUT", json: { path: path.trim(), text: "", create: true } });
  if (!r.ok) return toast(r.status === 409 ? "이미 있는 파일이에요" : "만들 수 없는 파일이에요 (.tex .bib .md .txt .py .csv)", 3500);
  await loadTree();
  openPath(path.trim());
};

// ===========================================================================
// Editor with tabs
// ===========================================================================
const cm = CodeMirror($("cmHost"), {
  mode: "stex", lineNumbers: true, lineWrapping: true, matchBrackets: true, styleActiveLine: true, indentUnit: 2, tabSize: 2,
  extraKeys: {
    "Ctrl-S": () => saveAndCompile(), "Cmd-S": () => saveAndCompile(), "Ctrl-Enter": () => forwardSync(), "Cmd-Enter": () => forwardSync(),
    "Ctrl-F": () => openFind(), "Cmd-F": () => openFind(),
    "F3": () => stepFind(1), "Shift-F3": () => stepFind(-1),
    "Esc": () => { if (!$("findBar").classList.contains("hidden")) closeFind(); else return CodeMirror.Pass; },
  },
});

// Editor font size: buttons, Ctrl/Cmd + wheel, Ctrl/Cmd + = / - / 0. Remembered per browser.
const FONT_DEFAULT = 13.5, FONT_MIN = 9, FONT_MAX = 28;
let editorFont = FONT_DEFAULT;
function setEditorFont(px) {
  const v = Math.min(FONT_MAX, Math.max(FONT_MIN, Math.round(Number(px) * 2) / 2));
  if (!Number.isFinite(v)) return;
  editorFont = v;
  cm.getWrapperElement().style.fontSize = `${v}px`;
  $("fontSizeLabel").textContent = String(v);
  store.set("editorFont", v);
  cm.refresh();
}
setEditorFont(store.get("editorFont", FONT_DEFAULT));
$("fontUp").onclick = () => { setEditorFont(editorFont + 1); cm.focus(); };
$("fontDown").onclick = () => { setEditorFont(editorFont - 1); cm.focus(); };
$("fontSizeLabel").ondblclick = () => { setEditorFont(FONT_DEFAULT); cm.focus(); };
cm.getWrapperElement().addEventListener("wheel", (ev) => {
  if (!(ev.ctrlKey || ev.metaKey)) return;
  ev.preventDefault();
  setEditorFont(editorFont + (ev.deltaY < 0 ? 0.5 : -0.5));
}, { passive: false });
// ---- Find bar: all matches in the open file, n/N counter, previous/next ----
const findState = { matches: [], index: -1, len: 0, overlay: null, mark: null, caseSensitive: false };
const escRe = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
function clearFindMarks() {
  if (findState.overlay) { cm.removeOverlay(findState.overlay); findState.overlay = null; }
  if (findState.mark) { findState.mark.clear(); findState.mark = null; }
}
function computeFind(keepIndex = false) {
  const q = $("findInput").value;
  const prev = findState.matches[findState.index];
  clearFindMarks();
  findState.matches = [];
  findState.len = q.length;
  if (q) {
    const text = cm.getValue();
    const hay = findState.caseSensitive ? text : text.toLowerCase();
    const needle = findState.caseSensitive ? q : q.toLowerCase();
    for (let i = hay.indexOf(needle); i !== -1 && findState.matches.length < 10000; i = hay.indexOf(needle, i + needle.length)) findState.matches.push(i);
    const re = new RegExp(escRe(q), findState.caseSensitive ? "g" : "gi");
    findState.overlay = { token(stream) {
      re.lastIndex = stream.pos;
      const m = re.exec(stream.string);
      if (m && m.index === stream.pos) { stream.pos += m[0].length || 1; return "searching"; }
      if (m) stream.pos = m.index; else stream.skipToEnd();
      return null;
    } };
    cm.addOverlay(findState.overlay);
  }
  // keep the current match, or start from the cursor
  const from = keepIndex && prev != null ? prev : cm.indexFromPos(cm.getCursor("from"));
  let k = findState.matches.findIndex((m) => m >= from);
  if (k < 0) k = findState.matches.length ? 0 : -1;
  findState.index = k;
}
function showFind(scroll = true) {
  const n = findState.matches.length;
  $("findCount").textContent = n ? `${findState.index + 1}/${n}` : ($("findInput").value ? "없음" : "0/0");
  $("findBar").classList.toggle("none", !!$("findInput").value && !n);
  if (findState.mark) { findState.mark.clear(); findState.mark = null; }
  if (n && findState.index >= 0) {
    const a = cm.posFromIndex(findState.matches[findState.index]);
    const b = cm.posFromIndex(findState.matches[findState.index] + findState.len);
    findState.mark = cm.markText(a, b, { className: "cm-search-current" });
    if (scroll) { cm.setSelection(a, b); cm.scrollIntoView({ from: a, to: b }, cm.getScrollInfo().clientHeight / 3); }
  }
}
function openFind() {
  const bar = $("findBar"), input = $("findInput");
  const sel = cm.getSelection();
  if (sel && !sel.includes("\n")) input.value = sel;
  bar.classList.remove("hidden");
  computeFind();
  showFind(false);
  input.focus();
  input.select();
}
function stepFind(d) {
  if ($("findBar").classList.contains("hidden")) return openFind();
  const n = findState.matches.length;
  if (!n) return;
  findState.index = (findState.index + d + n) % n;
  showFind();
}
function closeFind() {
  $("findBar").classList.add("hidden");
  clearFindMarks();
  cm.focus();
}
$("findInput").addEventListener("input", () => { computeFind(); showFind(); });
$("findInput").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") { ev.preventDefault(); stepFind(ev.shiftKey ? -1 : 1); }
  else if (ev.key === "Escape") { ev.preventDefault(); closeFind(); }
  else if (ev.key === "F3") { ev.preventDefault(); stepFind(ev.shiftKey ? -1 : 1); }
});
$("findPrev").onclick = () => stepFind(-1);
$("findNext").onclick = () => stepFind(1);
$("findClose").onclick = closeFind;
$("findCase").onclick = () => {
  findState.caseSensitive = !findState.caseSensitive;
  $("findCase").classList.toggle("on", findState.caseSensitive);
  computeFind(true);
  showFind();
};
let findTimer = null;
cm.on("changes", () => {
  if ($("findBar").classList.contains("hidden")) return;
  clearTimeout(findTimer);
  findTimer = setTimeout(() => { computeFind(true); showFind(false); }, 150);
});
cm.on("swapDoc", () => { if (!$("findBar").classList.contains("hidden")) { computeFind(); showFind(false); } });

// Keyboard: handled by key value (works on any layout), only while the editor has focus,
// so the browser's own page zoom is not triggered there.
document.addEventListener("keydown", (ev) => {
  if (!(ev.ctrlKey || ev.metaKey) || ev.altKey || !cm.hasFocus()) return;
  const step = { "=": 1, "+": 1, "-": -1, "_": -1 }[ev.key];
  if (step) setEditorFont(editorFont + step);
  else if (ev.key === "0") setEditorFont(FONT_DEFAULT);
  else return;
  ev.preventDefault();
  ev.stopPropagation();
}, true);
const docs = {};          // path -> { doc, base, savedGen, editable }
let openTabs = pstore.get("tabs", ["main.tex"]);
let currentPath = null;
let lastTexPath = "main.tex";
let saving = false;
let conflict = null;

const modeFor = (p) => ({ tex: "stex", cls: "stex", sty: "stex" }[ext(p)] ?? null);
const isDirty = (e) => !!e && e.editable && !e.doc.isClean(e.savedGen);

function renderTabs() {
  const host = $("tabs");
  host.replaceChildren(...openTabs.map((p) => {
    const t = document.createElement("div");
    t.className = "tab";
    t.classList.toggle("on", p === currentPath);
    t.classList.toggle("dirty", isDirty(docs[p]));
    t.title = p;
    t.innerHTML = `<span class="label"></span><span class="x" title="닫기"></span>`;
    t.querySelector(".label").textContent = base(p);
    t.onclick = () => openPath(p);
    t.querySelector(".x").onclick = (ev) => { ev.stopPropagation(); closeTab(p); };
    return t;
  }));
  host.querySelector(".tab.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
function closeTab(p) {
  if (isDirty(docs[p]) && !confirm(`${p} 에 저장하지 않은 변경이 있어요. 닫을까요? (변경은 임시 보관돼요)`)) return;
  openTabs = openTabs.filter((x) => x !== p);
  pstore.set("tabs", openTabs);
  if (p === currentPath) openPath(openTabs[openTabs.length - 1] || "main.tex");
  else renderTabs();
}
function addTab(p) {
  if (!openTabs.includes(p)) { openTabs.push(p); pstore.set("tabs", openTabs); }
}
function markDirty() {
  for (const row of document.querySelectorAll(".row[data-path]")) {
    const d = isDirty(docs[row.dataset.path]);
    const has = row.querySelector(".mod");
    if (d && !has) row.querySelector(".name").insertAdjacentHTML("afterend", `<span class="mod" title="저장 안 됨"></span>`);
    if (!d && has) has.remove();
  }
  renderTabs();
}
function setActive(path) {
  currentPath = path;
  pstore.set("file", path);
  addTab(path);
  document.querySelectorAll(".row.active").forEach((r) => r.classList.remove("active"));
  document.querySelector(`.row[data-path="${CSS.escape(path)}"]`)?.classList.add("active");
  $("csvBtn").classList.toggle("hidden", ext(path) !== "csv");
  $("runBtn").classList.toggle("hidden", !/^figures_src\/[\w-]+\.py$/.test(path));
  renderTabs();
}

async function openPath(path, line = null) {
  const entry = tree.find((e) => e.path === path);
  if (!entry && tree.length) { openTabs = openTabs.filter((x) => x !== path); pstore.set("tabs", openTabs); return openPath("main.tex"); }
  const kind = entry?.kind || "text";
  if (kind === "text") return openText(path, line);
  setActive(path);
  $("cmHost").classList.add("hidden");
  $("readonlyNote").classList.add("hidden");
  const av = $("assetView");
  av.classList.remove("hidden");
  av.replaceChildren();
  const url = withPaper(`/api/raw?path=${encodeURIComponent(path)}&v=${entry?.mtime || 0}`);
  const meta = document.createElement("div");
  meta.className = "meta";
  const actions = document.createElement("div");
  if (path.startsWith("figures/")) {
    const b = document.createElement("button");
    b.className = "primary";
    b.textContent = "이 그림을 원고에 삽입";
    b.onclick = () => insertSnippet(figureSnippet(path));
    actions.append(b);
  }
  if (kind === "image") {
    const img = new Image();
    img.onload = () => { meta.textContent = `${path} · ${img.naturalWidth}×${img.naturalHeight}px · ${(entry.size / 1024).toFixed(0)} KB`; };
    img.src = url;
    av.append(meta, actions, img);
  } else if (kind === "pdf") {
    const doc = await pdfjsLib.getDocument({ url, worker: sharedPdfWorker() }).promise;
    const page = await doc.getPage(1);
    const vp1 = page.getViewport({ scale: 1 });
    const scale = Math.min(2.5, (av.clientWidth - 60) / vp1.width);
    const vp = page.getViewport({ scale: scale * dpr() });
    const canvas = document.createElement("canvas");
    canvas.width = vp.width; canvas.height = vp.height;
    canvas.style.width = `${vp.width / dpr()}px`;
    await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
    meta.textContent = `${path} · ${(vp1.width / 72).toFixed(2)}×${(vp1.height / 72).toFixed(2)} in · ${doc.numPages} page · vector PDF`;
    av.append(meta, actions, canvas);
    doc.destroy();
  } else {
    meta.textContent = `${path} — 미리보기를 지원하지 않는 형식이에요.`;
    av.append(meta);
  }
}

async function openText(path, line = null) {
  if (!docs[path]) {
    const r = await api(`/api/file?path=${encodeURIComponent(path)}`);
    if (!r.ok) return toast(`${path} 를 열 수 없어요`);
    const doc = CodeMirror.Doc(r.data.text, modeFor(path));
    docs[path] = { doc, base: r.data.hash, savedGen: doc.changeGeneration(), editable: r.data.editable,
                   restoreView: pstore.get(`view:${path}`, null) };
    const draft = pstore.get(`draft:${path}`, null);
    if (draft && draft.base === r.data.hash && draft.text !== r.data.text) {
      doc.setValue(draft.text);
      toast(`${path}: 저장하지 않았던 변경을 복구했어요 (Ctrl+S로 저장)`, 3500);
    }
  }
  const e = docs[path];
  $("assetView").classList.add("hidden");
  $("cmHost").classList.remove("hidden");
  $("readonlyNote").classList.toggle("hidden", e.editable);
  if (cm.getDoc() !== e.doc) cm.swapDoc(e.doc);
  cm.setOption("readOnly", !e.editable);
  if (ext(path) === "tex" && e.editable) lastTexPath = path;
  setActive(path);
  cm.refresh();
  if (line == null && e.restoreView) {
    // first open after a page reload: go back to where this file was being read
    const v = e.restoreView;
    e.restoreView = null;
    const last = cm.lastLine();
    cm.setCursor({ line: Math.min(v.line ?? 0, last), ch: v.ch ?? 0 }, null, { scroll: false });
    const toTop = () => cm.scrollTo(null, cm.heightAtLine(Math.min(v.top ?? 0, last), "local"));
    toTop();
    requestAnimationFrame(() => requestAnimationFrame(toTop));  // again once the layout has settled
  }
  if (line != null) {
    const ln = Math.max(0, line - 1);
    cm.setCursor({ line: ln, ch: 0 });
    cm.scrollIntoView({ line: ln, ch: 0 }, cm.getScrollInfo().clientHeight / 3);
    const h = cm.addLineClass(ln, "background", "cm-synctex-line");
    setTimeout(() => cm.removeLineClass(h, "background", "cm-synctex-line"), 1500);
  }
  cm.focus();
}

let viewTimer = null;
function rememberView() {
  clearTimeout(viewTimer);
  viewTimer = setTimeout(() => {
    if (!currentPath || !docs[currentPath] || cm.getDoc() !== docs[currentPath].doc) return;
    const c = cm.getCursor();
    pstore.set(`view:${currentPath}`, { top: cm.lineAtHeight(cm.getScrollInfo().top, "local"), line: c.line, ch: c.ch });
  }, 250);
}
cm.on("scroll", rememberView);
cm.on("cursorActivity", rememberView);

let draftTimer;
// Live compile (Overleaf-like): after typing stops for AUTO_DELAY ms, save the edited files and compile.
const AUTO_DELAY = 400;
let fastPollUntil = 0;     // poll the build status quickly for a while after each save
let autoTimer = null;
const autoBox = $("autoCompile");
autoBox.checked = store.get("autoCompile", true);
autoBox.onchange = () => {
  store.set("autoCompile", autoBox.checked);
  if (autoBox.checked && Object.values(docs).some(isDirty)) scheduleAuto();
};
function scheduleAuto() {
  clearTimeout(autoTimer);
  if (!autoBox.checked) return;
  autoTimer = setTimeout(async () => {
    if (saving || conflict) return;
    if (!Object.values(docs).some(isDirty)) return;
    await saveAndCompile();
  }, AUTO_DELAY);
}
cm.on("changes", (_cm, changes) => {
  if (changes.every((c) => c.origin === "external")) return;
  markDirty();
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => {
    for (const [p, e] of Object.entries(docs)) if (isDirty(e)) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
  }, 600);
  scheduleAuto();
});

async function saveDoc(path, overrideBase = null) {
  const e = docs[path];
  if (!e || !e.editable) return true;
  if (!isDirty(e) && overrideBase == null) return true;
  if (conflict?.path === path && overrideBase == null) return false;
  const text = e.doc.getValue();
  const gen = e.doc.changeGeneration();
  const r = await api("/api/file", { method: "PUT", json: { path, text, base: overrideBase ?? e.base } });
  if (r.status === 409) {
    conflict = { path, hash: r.data.hash, text: r.data.text };
    showBanner(`${path} 이(가) 다른 곳(Claude/Codex 등)에서 바뀌었는데, 편집기에 저장하지 않은 변경이 있어요.`);
    return false;
  }
  if (!r.ok) { toast(`저장 실패: ${r.data?.error || r.status}`); return false; }
  e.base = r.data.hash;
  e.savedGen = gen;
  diskHashes[path] = r.data.hash;
  pstore.remove(`draft:${path}`);
  if (conflict?.path === path) { conflict = null; hideBanner(); }
  return true;
}
async function saveAndCompile() {
  clearTimeout(autoTimer);
  if (saving) { scheduleAuto(); return; }
  saving = true;
  try {
    let ok = true;
    for (const p of Object.keys(docs)) ok = (await saveDoc(p)) && ok;
    markDirty();
    fastPollUntil = performance.now() + 15000;
    await api("/api/compile", { method: "POST", json: {} });
    clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, 60);
    setBuild("building", ok ? "저장 · 컴파일 중…" : "컴파일 중 (일부 파일 저장 안 됨)");
  } finally { saving = false; }
}
$("compileBtn").onclick = saveAndCompile;
window.addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
    if (ev.target.closest?.("#composer")) return;
    ev.preventDefault();
    saveAndCompile();
  }
}, true);
window.addEventListener("beforeunload", (ev) => { if (!reloading && Object.values(docs).some(isDirty)) { ev.preventDefault(); ev.returnValue = ""; } });

function applyExternal(e, text) {
  const doc = e.doc;
  const old = doc.getValue();
  if (old === text) return;
  let a = 0;
  const max = Math.min(old.length, text.length);
  while (a < max && old[a] === text[a]) a++;
  let b = 0;
  while (b < max - a && old[old.length - 1 - b] === text[text.length - 1 - b]) b++;
  doc.replaceRange(text.slice(a, text.length - b), doc.posFromIndex(a), doc.posFromIndex(old.length - b), "external");
}
async function checkExternal() {
  if (saving) return;
  for (const [path, e] of Object.entries(docs)) {
    const h = diskHashes[path];
    if (!h || h === e.base || conflict?.path === path) continue;
    const r = await api(`/api/file?path=${encodeURIComponent(path)}`);
    if (!r.ok) continue;
    if (isDirty(e)) {
      conflict = { path, hash: r.data.hash, text: r.data.text };
      showBanner(`${path} 이(가) 다른 곳(Claude/Codex 등)에서 바뀌었는데, 편집기에 저장하지 않은 변경이 있어요.`);
      continue;
    }
    applyExternal(e, r.data.text);
    e.base = r.data.hash;
    e.savedGen = e.doc.changeGeneration();
    if (path === currentPath) toast(`${path}: 바뀐 내용을 반영했어요`);
  }
  markDirty();
}
function showBanner(msg) { $("bannerMsg").textContent = msg; $("banner").classList.add("show"); }
function hideBanner() { $("banner").classList.remove("show"); }
$("takeDisk").onclick = () => {
  if (!conflict) return;
  const e = docs[conflict.path];
  applyExternal(e, conflict.text);
  e.base = conflict.hash;
  e.savedGen = e.doc.changeGeneration();
  pstore.remove(`draft:${conflict.path}`);
  conflict = null;
  hideBanner();
  markDirty();
};
$("keepMine").onclick = async () => {
  if (!conflict) return;
  const { path, hash } = conflict;
  if (await saveDoc(path, hash)) { markDirty(); api("/api/compile", { method: "POST", json: {} }); }
};

// ===========================================================================
// Insert figures, tables, equations
// ===========================================================================
function figureSnippet(path, wide = false) {
  const file = path.replace(/^figures\//, "");
  const label = file.replace(/\.[^.]+$/, "").replace(/^fig\d+[_-]?/i, "") || "TODO";
  const env = wide ? "figure*" : "figure";
  return `\\begin{${env}}[htb!]\n\\centering\n\\includegraphics[width=${wide ? "\\textwidth" : "\\linewidth"}]{${file}}\n\\caption{TODO.}\n\\label{fig:${label}}\n\\end{${env}}\n`;
}
const SNIPPETS = {
  figure: () => figureSnippet("figures/TODO.pdf"),
  figurewide: () => figureSnippet("figures/TODO.pdf", true),
  table: () => "\\begin{deluxetable}{lcc}[htb!]\n\\tablecaption{TODO. \\label{tab:TODO}}\n\\tablehead{\n  \\colhead{Model} & \\colhead{RMSE (km s$^{-1}$)} & \\colhead{CC}\n}\n\\startdata\nModel A & 0.0 & 0.00 \\\\\nModel B & 0.0 & 0.00 \\\\\n\\enddata\n\\tablecomments{TODO.}\n\\end{deluxetable}\n",
  tablewide: () => "\\begin{deluxetable*}{lcccc}[htb!]\n\\tablecaption{TODO. \\label{tab:TODO}}\n\\tablehead{\n  \\colhead{Model} & \\colhead{RMSE} & \\colhead{MAE} & \\colhead{CC} & \\colhead{N}\n}\n\\startdata\nModel A & 0.0 & 0.0 & 0.00 & 0 \\\\\n\\enddata\n\\end{deluxetable*}\n",
  equation: () => "\\begin{equation}\n  TODO\n  \\label{eq:TODO}\n\\end{equation}\n",
  cite: () => "\\citep{TODO}",
};
function buildInsertMenu() {
  const m = $("insertMenu");
  const btn = (label, fn) => { const b = document.createElement("button"); b.textContent = label; b.onclick = () => { closeMenu(); fn(); }; return b; };
  const group = (t) => { const d = document.createElement("div"); d.className = "group"; d.textContent = t; return d; };
  const figs = tree.filter((e) => e.type === "file" && e.path.startsWith("figures/") && FIG_EXT.includes(ext(e.path)));
  const items = [group("figures/ 의 그림")];
  if (figs.length) for (const f of figs) items.push(btn(base(f.path), () => insertSnippet(figureSnippet(f.path))));
  else items.push(btn("아직 없음 — 파일 목록에 그림을 끌어다 놓기", () => $("uploadBtn").click()));
  items.push(group("템플릿"),
    btn("그림 · figure", () => insertSnippet(SNIPPETS.figure())),
    btn("넓은 그림 · figure*", () => insertSnippet(SNIPPETS.figurewide())),
    btn("표 · deluxetable", () => insertSnippet(SNIPPETS.table())),
    btn("넓은 표 · deluxetable*", () => insertSnippet(SNIPPETS.tablewide())),
    btn("수식 · equation", () => insertSnippet(SNIPPETS.equation())),
    btn("인용 · \\citep{}", () => insertSnippet(SNIPPETS.cite())));
  m.replaceChildren(...items);
}
function closeMenu() { document.querySelector(".menu").classList.remove("open"); }
$("insertBtn").onclick = (e) => { e.stopPropagation(); document.querySelector(".menu").classList.toggle("open"); };
document.addEventListener("click", (e) => { if (!e.target.closest(".menu")) closeMenu(); });

const BLOCK_ENV = /\\(begin|end)\{(figure\*?|table\*?|deluxetable\*?|equation\*?|align\*?|gather\*?|eqnarray\*?)\}/g;
function afterEnclosingBlock(line) {
  let depth = 0;
  for (let i = line; i >= 0; i--) {
    for (const m of [...cm.getLine(i).matchAll(BLOCK_ENV)].reverse()) {
      if (m[1] === "end") depth++;
      else if (depth > 0) depth--;
      else {
        let d = 0;
        for (let j = i; j < cm.lineCount(); j++) {
          for (const k of cm.getLine(j).matchAll(BLOCK_ENV)) {
            if (j === i && k.index < m.index) continue;
            d += k[1] === "begin" ? 1 : -1;
            if (d === 0) return j;
          }
        }
        return line;
      }
    }
  }
  return line;
}
async function insertSnippet(text) {
  const target = docs[currentPath]?.editable && ext(currentPath) === "tex" ? currentPath : lastTexPath;
  if (target !== currentPath) await openText(target);
  let from;
  if (text.endsWith("\n")) {
    const ln = afterEnclosingBlock(cm.getCursor("to").line);
    if (cm.getLine(ln).trim() === "") from = { line: ln, ch: 0 };
    else { cm.replaceRange("\n", { line: ln, ch: cm.getLine(ln).length }); from = { line: ln + 1, ch: 0 }; }
    cm.replaceRange(text, from);
  } else { from = cm.getCursor("from"); cm.replaceSelection(text); }
  cm.setCursor(from);
  const todo = cm.getSearchCursor("TODO", from);
  if (todo.findNext()) cm.setSelection(todo.from(), todo.to());
  cm.focus();
  toast(`${target} 에 삽입했어요 (Ctrl+S로 저장·컴파일)`);
}
function parseCsv(text) {
  const rows = [];
  let row = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') q = false; else cell += c; }
    else if (c === '"') q = true;
    else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((r) => r.some((c) => c.trim() !== ""));
}
const texEscape = (s) => s.trim().replace(/([&%#_$])/g, "\\$1");
$("runBtn").onclick = async () => {
  const path = currentPath;
  if (!path) return;
  await saveDoc(path);
  const btn = $("runBtn");
  btn.disabled = true;
  btn.textContent = "실행 중…";
  try {
    const r = await api("/api/run-script", { method: "POST", json: { path } });
    if (!r.ok) toast(`실행할 수 없어요: ${r.data?.error || r.status}`, 4000);
    else if (r.data.rc === 0) toast(`${path} 실행 완료 (${r.data.seconds}s)`, 3000);
    else { toast(`${path} 실행 실패 (코드 ${r.data.rc}) · 콘솔에 출력이 있어요`, 5000); console.error(r.data.output); }
    window.__lastRun = r.data;
  } finally {
    btn.disabled = false;
    btn.textContent = "스크립트 실행";
  }
};
$("csvBtn").onclick = () => {
  const rows = parseCsv(docs[currentPath].doc.getValue());
  if (rows.length < 2) return toast("머리글과 한 줄 이상의 값이 필요해요");
  const [head, ...body] = rows;
  const spec = "l" + "c".repeat(Math.max(0, head.length - 1));
  const label = base(currentPath).replace(/\.csv$/i, "").replace(/^tab\d+[_-]?/i, "") || "TODO";
  insertSnippet(`% Values from ${currentPath}\n\\begin{deluxetable}{${spec}}[htb!]\n\\tablecaption{TODO. \\label{tab:${label}}}\n\\tablehead{\n  ${head.map((h) => `\\colhead{${texEscape(h)}}`).join(" & ")}\n}\n\\startdata\n${body.map((r) => head.map((_, i) => texEscape(r[i] ?? "")).join(" & ") + " \\\\").join("\n")}\n\\enddata\n\\tablecomments{TODO.}\n\\end{deluxetable}\n`);
};

// ===========================================================================
// SyncTeX
// ===========================================================================
async function forwardSync() {
  if (!currentPath || ext(currentPath) !== "tex") return;
  if (isDirty(docs[currentPath])) { await saveAndCompile(); toast("저장 후 컴파일 중이에요. 잠시 뒤 다시 눌러 주세요."); return; }
  const r = await api(`/api/synctex/forward?layout=${layout}&file=${encodeURIComponent(currentPath)}&line=${cm.getCursor().line + 1}`);
  if (!r.ok) return toast("이 줄에 해당하는 PDF 위치를 찾지 못했어요");
  if (VIEW === "editor") {
    await api("/api/nav", { method: "POST", json: { kind: "pdf", layout, ...r.data } });
    return toast("PDF 화면에 표시했어요");
  }
  if (!panels.pdf) { panels.pdf = true; applyPanels(); await new Promise((res) => setTimeout(res, 200)); }
  await showPdfLocation(r.data);
}
async function showPdfLocation(p) {
  if (!shownKey) await showPdf();
  const it = pages[p.Page - 1];
  if (!it) return;
  const s = currentScale;
  pdfPane.scrollTop = it.div.offsetTop + (p.v - p.H) * s - pdfPane.clientHeight / 3;
  const hl = document.createElement("div");
  hl.className = "hl";
  Object.assign(hl.style, { left: `${p.h * s - 2}px`, top: `${(p.v - p.H) * s - 2}px`, width: `${Math.max(p.W, 20) * s + 4}px`, height: `${Math.max(p.H, 8) * s + 4}px` });
  it.div.appendChild(hl);
  setTimeout(() => hl.remove(), 2300);
}
$("toPdfBtn").onclick = forwardSync;
viewport.addEventListener("dblclick", async (ev) => {
  const div = ev.target.closest(".page");
  if (!div) return;
  const rect = div.getBoundingClientRect();
  const r = await api(`/api/synctex/inverse?layout=${layout}&page=${Number(div.dataset.index) + 1}&x=${(ev.clientX - rect.left) / currentScale}&y=${(ev.clientY - rect.top) / currentScale}`);
  if (!r.ok) return toast("이 위치에 해당하는 소스를 찾지 못했어요");
  if (VIEW === "pdf") {
    await api("/api/nav", { method: "POST", json: { kind: "src", file: r.data.file, line: r.data.line } });
    return toast("편집기 화면에서 해당 줄로 이동했어요");
  }
  if (!panels.editor) { panels.editor = true; applyPanels(); }
  openText(r.data.file, r.data.line);
});

// ===========================================================================
// Status polling
// ===========================================================================
function setBuild(state, msg) {
  $("buildPill").querySelector(".dot").className = `dot ${state}`;
  $("buildMsg").textContent = msg;
}
function renderStatus() {
  renderLayouts();
  const st = status[layout] || {};
  const errs = $("errors");
  if (st.state === "error") {
    setBuild("error", "LaTeX 오류 · 마지막 정상 PDF 표시 중");
    errs.replaceChildren(...(st.errors || []).map((line) => {
      const row = document.createElement("div");
      const m = line.match(/^(?:\.\/)?([^:\s]+\.(?:tex|bib)):(\d+):(.*)$/);
      if (m) {
        const loc = document.createElement("span");
        loc.className = "loc";
        loc.textContent = `${m[1]}:${m[2]}`;
        loc.onclick = () => openText(m[1], Number(m[2]));
        row.append(loc, m[3]);
      } else row.textContent = line;
      return row;
    }));
    errs.classList.add("show");
  } else {
    errs.classList.remove("show");
    if (st.state === "building") setBuild("building", st.phase === "refs" ? "참조 정리 중… (PDF는 이미 갱신됨)" : "컴파일 중…");
    else if (st.state === "ok") setBuild("ok", `컴파일 완료${st.seconds != null ? ` · ${st.seconds}s` : ""}${st.fast ? " ⚡" : ""}${st.warnings ? ` · 미정의 ref/cite ${st.warnings}` : ""}`);
  }
}
let uiVersion = null;
let pollTimer = null;
let navSeq = null;
let reloading = false;
async function poll() {
  try {
    const r = await api(`/api/status?layout=${encodeURIComponent(layout)}`);
    if (r.status === 404) {  // the paper folder was renamed or removed while this page was open
      setBuild("error", `${PAPER} 폴더를 찾을 수 없어요 · 왼쪽 위에서 다른 논문을 골라 주세요`);
      clearTimeout(pollTimer);
      pollTimer = setTimeout(poll, 3000);
      return;
    }
    if (uiVersion && r.data.ui && r.data.ui !== uiVersion) {
      // The studio page itself was updated: unsaved edits are kept as drafts, so reload is safe.
      for (const [p, e] of Object.entries(docs)) if (isDirty(e)) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
      window.onbeforeunload = null;
      reloading = true;
      location.reload();
      return;
    }
    uiVersion = r.data.ui;
    const nav = r.data.nav || {};
    if (navSeq === null) navSeq = nav.seq || 0;
    else if (nav.seq && nav.seq !== navSeq) {
      navSeq = nav.seq;
      if (nav.kind === "src" && VIEW === "editor") openText(nav.file, nav.line);
      if (nav.kind === "pdf" && VIEW === "pdf") {
        if (nav.layout !== layout && status[nav.layout]) { layout = nav.layout; store.set("layout", layout); renderLayouts(); await showPdf({ keepPage: false }); }
        showPdfLocation(nav);
      }
    }
    status = r.data.status;
    diskHashes = r.data.hashes;
    if (!status[layout]) layout = r.data.layouts[0];
    renderStatus();
    if (r.data.treeVersion !== treeVersion) { treeVersion = r.data.treeVersion; await loadTree(); }
    if (!currentPath) {
      const want = pstore.get("file", "main.tex");
      await openPath(tree.some((e) => e.path === want) ? want : "main.tex");
    }
    await checkExternal();
    const st = status[layout];
    if (st?.version && `${layout}@${st.version}` !== shownKey) await showPdf();
  } catch (e) {
    console.error(e);
    setBuild("error", "서버에 연결할 수 없어요");
  }
  const busy = Object.values(status || {}).some((x) => x?.state === "building");
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, busy || performance.now() < fastPollUntil ? 100 : 700);
}
// ===========================================================================
// Paper menu (top bar): switch papers, make a new one
// ===========================================================================
function gotoPaper(id) {
  // unsaved edits stay behind as drafts of this paper and come back when it is opened again
  for (const [p, e] of Object.entries(docs)) if (isDirty(e)) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
  reloading = true;
  const q = new URLSearchParams(location.search);
  q.set("paper", id);
  location.search = `?${q}`;
}
const closePaperMenu = () => $("paperMenu").classList.remove("open");
async function createPaper() {
  const input = $("newPaperName");
  const name = input.value.trim();
  if (!name) return input.focus();
  const r = await api("/api/papers", { method: "POST", json: { name } });
  if (!r.ok) { toast(r.data?.error || `만들 수 없어요 (${r.status})`, 5000); return input.focus(); }
  gotoPaper(r.data.id);
}
async function renamePaper() {
  const input = $("renamePaperName");
  const name = input.value.trim();
  if (!name || name === PAPER) return input.focus();
  const btn = $("renamePaperBtn");
  btn.disabled = true;
  btn.textContent = "바꾸는 중…";
  const r = await api("/api/papers/rename", { method: "POST", json: { paper: PAPER, name } });
  if (!r.ok) {
    btn.disabled = false;
    btn.textContent = "바꾸기";
    toast(r.data?.error || `이름을 바꿀 수 없어요 (${r.status})`, 6000);
    return input.focus();
  }
  // open tabs, drafts and positions follow the paper to its new name
  const from = pkey("");
  for (const k of Object.keys(localStorage)) {
    if (!k.startsWith(from)) continue;
    localStorage.setItem(`p:${r.data.id}:${k.slice(from.length)}`, localStorage.getItem(k));
    localStorage.removeItem(k);
  }
  PAPER = r.data.id;
  store.set("paper", PAPER);
  gotoPaper(PAPER);
}
function renderPaperMenu() {
  const cur = PAPERS.find((x) => x.id === PAPER);
  $("paperLogo").textContent = (PAPER || "S").slice(0, 1).toUpperCase();
  $("paperName").textContent = PAPER || "논문 없음";
  $("paperTitle").textContent = cur?.title || (PAPER ? "manuscript" : "새 논문을 만들어 주세요");
  $("paperBtn").title = `${cur?.title ? `${cur.title}\n` : ""}논문 바꾸기 · 새 논문 만들기`;
  const group = (t) => { const d = document.createElement("div"); d.className = "group"; d.textContent = t; return d; };
  const items = [group("논문")];
  for (const x of PAPERS) {
    const b = document.createElement("button");
    b.className = "paper-item";
    b.classList.toggle("on", x.id === PAPER);
    b.innerHTML = "<b></b><span></span>";
    b.querySelector("b").textContent = x.id;
    b.querySelector("span").textContent = x.title || "제목 없음";
    b.onclick = () => { closePaperMenu(); if (x.id !== PAPER) gotoPaper(x.id); };
    items.push(b);
  }
  if (!PAPERS.length) { const d = document.createElement("div"); d.className = "paper-none"; d.textContent = "아직 논문이 없어요"; items.push(d); }
  const keep = $("newPaperName")?.value || "";
  const form = document.createElement("div");
  form.className = "paper-new";
  form.innerHTML = `<input id="newPaperName" type="text" placeholder="폴더 이름 (예: My_Paper_ApJ)" spellcheck="false" autocomplete="off" maxlength="64"><button id="newPaperBtn" class="primary">만들기</button>`;
  form.querySelector("input").value = keep;
  form.querySelector("input").addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); createPaper(); } else if (ev.key === "Escape") closePaperMenu(); });
  form.querySelector("button").onclick = createPaper;
  const rename = [];
  if (PAPER) {
    const row = document.createElement("div");
    row.className = "paper-new";
    row.innerHTML = `<input id="renamePaperName" type="text" spellcheck="false" autocomplete="off" maxlength="64"><button id="renamePaperBtn">바꾸기</button>`;
    row.querySelector("input").value = PAPER;
    row.querySelector("input").addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); renamePaper(); } else if (ev.key === "Escape") closePaperMenu(); });
    row.querySelector("button").onclick = renamePaper;
    rename.push(group("지금 연 논문의 폴더 이름 바꾸기"), row);
  }
  $("paperList").replaceChildren(...items, ...rename, group("새 논문 (AASTeX 템플릿)"), form);
}
async function refreshPapers() {
  const r = await api("/api/papers");
  if (!r.ok) return;
  const had = document.activeElement?.id === "newPaperName";
  PAPERS = r.data.papers;
  renderPaperMenu();
  if (had) $("newPaperName").focus();
}
$("paperBtn").onclick = (ev) => {
  ev.stopPropagation();
  const open = $("paperMenu").classList.toggle("open");
  if (open) refreshPapers();
};
document.addEventListener("click", (ev) => { if (!ev.target.closest("#paperMenu")) closePaperMenu(); });
renderPaperMenu();

applyPanels();
if (PAPER) poll();
else {
  setBuild("error", "논문이 없어요");
  viewport.innerHTML = `<p class="chat-empty">이 작업 폴더에 아직 논문이 없어요.<br>왼쪽 위 메뉴에서 새 논문을 만들어 주세요.</p>`;
  $("paperMenu").classList.add("open");
  // a paper folder may also be added by hand: show it as soon as it is there
  setInterval(async () => {
    const r = await api("/api/papers").catch(() => null);
    if (r?.ok && r.data.papers.length && document.activeElement?.id !== "newPaperName") location.reload();
  }, 2500);
}
