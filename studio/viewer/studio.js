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
const SHARE = QUERY.get("share");  // set by a share link: this page is a guest in someone else's studio
let GUEST = false;
let VIEWER = false;                // came in through a read-only link: sees everything live, changes nothing
let SHARED = false;                // the open paper is shared: its files are edited together, live
function withPaper(path) {
  if (!PAPER || path.startsWith("/api/papers")) return path;
  return `${path}${path.includes("?") ? "&" : "?"}paper=${encodeURIComponent(PAPER)}${SHARE ? `&share=${encodeURIComponent(SHARE)}` : ""}`;
}
function nameGate(html, ask) {
  // full-page card: asks a guest for a name, or says that the share link no longer works
  return new Promise((resolve) => {
    const o = document.createElement("div");
    o.id = "nameGate";
    o.innerHTML = `<form>${html}${ask ? `<input type="text" maxlength="40" placeholder="이름" spellcheck="false" autocomplete="off"><button class="primary">들어가기</button>` : ""}</form>`;
    document.body.append(o);
    if (!ask) return;
    o.querySelector("input").focus();
    o.querySelector("form").onsubmit = (ev) => {
      ev.preventDefault();
      const name = o.querySelector("input").value.trim();
      if (!name) return o.querySelector("input").focus();
      o.remove();
      resolve(name);
    };
  });
}
try {
  const r = await api(SHARE ? `/api/papers?paper=${encodeURIComponent(QUERY.get("paper") || "")}&share=${encodeURIComponent(SHARE)}` : "/api/papers");
  PAPERS = r.data?.papers || [];
  GUEST = !!r.data?.guest;
  VIEWER = r.data?.guest === "view";
} catch (e) { console.error(e); }
if (SHARE && !PAPERS.length) {
  nameGate(`<h2>열 수 없는 링크예요</h2><p>공유가 꺼졌거나 링크가 맞지 않아요. 링크를 준 사람에게 확인해 주세요.</p>`, false);
  throw new Error("share link refused");
}
PAPER = (PAPERS.find((x) => x.id === (QUERY.get("paper") ?? store.get("paper", null))) || PAPERS[0])?.id ?? null;
if (PAPER) {
  if (!GUEST) store.set("paper", PAPER);
  if (QUERY.get("paper") !== PAPER) { QUERY.set("paper", PAPER); history.replaceState(null, "", `?${QUERY}`); }
}
SHARED = GUEST || !!PAPERS.find((x) => x.id === PAPER)?.shared;
// A Word paper (main.docx): the editor shows its text, one line per paragraph; Word or LibreOffice makes the PDF.
const DOCX = PAPERS.find((x) => x.id === PAPER)?.format === "docx";
const MAIN = DOCX ? "main.docx" : "main.tex";
document.body.classList.toggle("docx", DOCX);
let myName = store.get("collabName", "");
if (GUEST && !myName) {
  myName = await nameGate(`<h2>함께 편집하기</h2><p><b>${esc(PAPER)}</b> 논문에 초대되었어요. 다른 사람에게 보일 이름을 적어 주세요.</p>`, true);
  store.set("collabName", myName);
}
if (!myName) myName = "Host";
const pdfUrl = (lay) => `/pdf/${encodeURIComponent(PAPER)}/${lay}.pdf${SHARE ? `?share=${encodeURIComponent(SHARE)}` : ""}`;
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
// pdf.js lays the invisible, selectable text out in a stand-in font and stretches each piece (often a whole
// line) to the right total width, so inside a line the words sit a little off the drawn glyphs: a double
// click then marks, or even picks, the wrong stretch. Here each piece is set in the font of the PDF itself
// (pdf.js has loaded it for drawing), and what is left over is spread over the spaces, as TeX does when it
// justifies a line. The selection then covers exactly the word that is seen.
const fitCtx = document.createElement("canvas").getContext("2d");
function fitTextToGlyphs(page, content, divs) {
  const items = content.items.filter((it) => it.str !== undefined);
  if (items.length !== divs.length) return;
  for (let i = 0; i < items.length; i++) {
    const it = items[i], span = divs[i];
    if (!it.str.trim() || !it.width || it.dir === "ttb" || /rotate/.test(span.style.transform)) continue;
    const size = Number((span.style.fontSize.match(/\*\s*([\d.]+)px/) || [])[1]);
    const generic = content.styles[it.fontName]?.fontFamily || "sans-serif";
    let loaded = false;
    try { loaded = document.fonts.check(`${size}px "${it.fontName}"`); } catch { /* not a usable font name */ }
    if (!size || !loaded) continue;
    fitCtx.font = `${size}px "${it.fontName}", ${generic}`;
    const natural = fitCtx.measureText(it.str).width;
    if (!natural) continue;
    const spaces = it.str.split(" ").length - 1;
    const extra = spaces ? (it.width - natural) / spaces : 0;
    span.style.fontFamily = `"${it.fontName}", ${generic}`;
    if (spaces && extra > -0.3 * size && extra < 2 * size) {
      span.style.wordSpacing = `calc(var(--scale-factor) * ${extra.toFixed(3)}px)`;
      span.style.transform = "";
    } else span.style.transform = `scaleX(${(it.width / natural).toFixed(5)})`;
  }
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
    fitTextToGlyphs(item.page, content, tl.textDivs);
    const maxLeft = (100 * LINE_NUMBER_MAX_X) / (item.page.view[2] - item.page.view[0]);  // spans are placed in % of page width
    for (const span of tl.textDivs) {
      if (/^\s*\d+\s*$/.test(span.textContent) && parseFloat(span.style.left) < maxLeft) span.classList.add("lineno");
    }
    const end = document.createElement("div");
    end.className = "endOfContent";
    div.append(end);
    div.addEventListener("mousedown", () => div.classList.add("selecting"));
    item.div.append(div);
    markFurniture(item, div, tl.textDivs);
  } catch (e) { console.error(e); item.textLayer = null; }
}
document.addEventListener("mouseup", () => document.querySelectorAll(".textLayer.selecting").forEach((d) => d.classList.remove("selecting")));

// Copy from the PDF as running text: lines broken only by TeX's line breaking are joined with a
// space; a line that ends short of the column edge, or a next line that starts indented, keeps
// the line break (paragraph end). A word hyphenated at a line end is rejoined when the source
// file has the unhyphenated word.
// What is not part of the running text of a page and is left out when copying: the running head
// (short title, authors, page number) at the top, a page number at the bottom, and the footnotes.
// Footnotes are the block of smaller lines at the bottom of a column that starts with a footnote
// mark (a number or symbol) or with the corresponding-author note.
// A footnote mark is a number directly followed by words ("3 https://..."), never "2." or "2.1." (a section
// or subsection title, which is part of the text and is copied) and never a longer number (a table row).
const FOOTNOTE_START = /^\s*(\d{1,3}(?![\d.])|[*\u2020\u2021\u00a7\u00b6\u2217]|[a-z](?=\s))\s*[^\s\d.,;:)\]]|^\s*(Corresponding author|Email|E-mail)\b/;
function pageFurniture(page) {
  const pr = page.getBoundingClientRect();
  const mid = pr.left + pr.width / 2;
  const two = layout === "twocolumn";
  const colOf = (r) => (two && r.left >= mid - 2 ? 1 : 0);
  const items = [];
  for (const s of page.querySelectorAll(".textLayer span")) {
    if (s.classList.contains("lineno") || s.classList.contains("markedContent") || !s.textContent.trim()) continue;
    const r = s.getBoundingClientRect();
    if (r.height) items.push({ r, text: s.textContent, col: colOf(r) });
  }
  items.sort((a, b) => a.col - b.col || a.r.top - b.r.top || a.r.left - b.r.left);
  const lines = [];
  for (const it of items) {
    const prev = lines[lines.length - 1];
    if (prev && prev.col === it.col && Math.abs(it.r.top - prev.top) < Math.max(it.r.height, prev.h) * 0.5) {
      prev.text += it.text;
      prev.bottom = Math.max(prev.bottom, it.r.bottom);
      if (it.text.length > prev.longest) { prev.longest = it.text.length; prev.h = it.r.height; }  // font size of the line, not of a superscript
    } else lines.push({ col: it.col, top: it.r.top, bottom: it.r.bottom, h: it.r.height, longest: it.text.length, text: it.text });
  }
  const hs = lines.map((l) => l.h).sort((a, b) => a - b);
  const bodyH = hs.length ? hs[Math.floor(hs.length / 2)] : 0;
  const headBottom = pr.top + 0.085 * pr.height;
  const footTop = pr.top + 0.93 * pr.height;
  const noteTop = [Infinity, Infinity];
  for (const col of [0, 1]) {
    const inCol = lines.filter((l) => l.col === col && l.bottom >= headBottom).sort((a, b) => a.top - b.top);
    let k = inCol.length;
    while (k > 0 && inCol[k - 1].h < 0.9 * bodyH && inCol[k - 1].top > pr.top + 0.4 * pr.height) k--;  // the small lines at the bottom
    const first = inCol.slice(k).find((l) => FOOTNOTE_START.test(l.text));
    if (first) noteTop[col] = first.top - 1;
  }
  return (r, text) => r.bottom < headBottom || (r.top > footTop && /^\s*\d+\s*$/.test(text)) || r.top >= noteTop[colOf(r)];
}
// Running heads, page numbers and footnotes cannot be selected at all, so dragging over them shows no
// highlight. The positions are only known once the page is on screen, hence the retries.
function markFurniture(item, div, spans, tries = 0) {
  if (item.textLayer !== div) return;
  if (!div.isConnected || !item.div.getBoundingClientRect().height) { if (tries < 40) setTimeout(() => markFurniture(item, div, spans, tries + 1), 150); return; }
  const skip = pageFurniture(item.div);
  const boxes = [];
  for (const span of spans) {
    if (span.classList.contains("lineno") || !span.textContent) continue;
    const r = span.getBoundingClientRect();
    if (skip(r, span.textContent)) span.classList.add("skip");
    else if (r.width && r.height) boxes.push({ span, r });
  }
  // A piece that mostly lies on another one (a space between two pieces, an accent on its letter) would get the
  // selection color twice, which shows as a darker patch: such a piece does not paint the selection itself.
  for (let i = 0; i < boxes.length; i++) {
    const a = boxes[i].r;
    for (let j = Math.max(0, i - 4); j < Math.min(boxes.length, i + 5); j++) {
      if (j === i) continue;
      const b = boxes[j].r;
      const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (w <= 0 || h <= 0 || a.width * a.height > b.width * b.height) continue;
      if (w * h > 0.5 * a.width * a.height) { boxes[i].span.classList.add("under"); break; }
    }
  }
}
function pdfLinesFromSelection(range) {
  const furniture = new Map();
  const spans = [...viewport.querySelectorAll(".textLayer span")].filter((s) =>
    !s.classList.contains("lineno") && !s.classList.contains("skip") && !s.classList.contains("markedContent") && s.textContent && range.intersectsNode(s));
  const lines = [];
  for (const span of spans) {
    const pg = span.closest(".page");
    if (!furniture.has(pg)) furniture.set(pg, pageFurniture(pg));
    if (furniture.get(pg)(span.getBoundingClientRect(), span.textContent)) continue;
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
  $("openPdf").href = pdfUrl(layout);
  if (!st?.version) {
    viewport.innerHTML = `<p class="chat-empty">${DOCX ? "아직 PDF가 없어요." : "아직 컴파일된 PDF가 없어요."}</p>`;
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
  try { entry = await loadDoc(key, `${pdfUrl(layout)}${SHARE ? "&" : "?"}v=${st.version}`); }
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
  if (VIEWER) return toast("읽기 전용 링크로는 파일을 올릴 수 없어요");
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
    "Ctrl-Z": () => undoKey(false), "Cmd-Z": () => undoKey(false),
    "Ctrl-Y": () => undoKey(true), "Shift-Ctrl-Z": () => undoKey(true), "Shift-Cmd-Z": () => undoKey(true), "Cmd-Y": () => undoKey(true),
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
let openTabs = pstore.get("tabs", [MAIN]);
let currentPath = null;
let lastTexPath = MAIN;
let saving = false;
let conflict = null;

const modeFor = (p) => ({ tex: "stex", cls: "stex", sty: "stex" }[ext(p)] ?? null);
const isDirty = (e) => !!e && e.editable && (e.live ? e.liveDirty : !e.doc.isClean(e.savedGen));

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
  if (p === currentPath) openPath(openTabs[openTabs.length - 1] || MAIN);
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
  $("runBtn").classList.toggle("hidden", GUEST || !/^figures_src\/[\w-]+\.py$/.test(path));
  renderTabs();
}

async function openPath(path, line = null) {
  const entry = tree.find((e) => e.path === path);
  if (!entry && tree.length) {
    openTabs = openTabs.filter((x) => x !== path);
    pstore.set("tabs", openTabs);
    return path === MAIN ? undefined : openPath(MAIN);
  }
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

async function openText(path, line = null, hit = null) {
  if (!docs[path] && SHARED && tree.find((x) => x.path === path)?.editable) {
    // a file of a shared paper: everyone edits the same text, which the server hands out
    if (!(await liveOpen(path))) return toast(`${path} 를 열 수 없어요 (연결을 확인해 주세요)`);
  }
  if (!docs[path]) {
    const r = await api(`/api/file?path=${encodeURIComponent(path)}`);
    if (!r.ok) return toast(r.data?.error || `${path} 를 열 수 없어요`, 5000);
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
  if (isDocxPath(path)) markTokens(e.doc);
  $("assetView").classList.add("hidden");
  $("cmHost").classList.remove("hidden");
  $("readonlyNote").classList.toggle("hidden", e.editable);
  if (cm.getDoc() !== e.doc) cm.swapDoc(e.doc);
  cm.setOption("readOnly", readOnlyFor(e));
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
    if (!(hit?.word && selectWordNear(ln, hit))) {  // no word to show: flash the whole source line
      const h = cm.addLineClass(ln, "background", "cm-synctex-line");
      setTimeout(() => cm.removeLineClass(h, "background", "cm-synctex-line"), 1500);
    }
  }
  cm.focus();
}
// A word was double-clicked in the PDF and SyncTeX gave the source line (a whole paragraph is often one
// line): select that word in the editor. Of several occurrences, the one whose neighbors match the PDF best.
function selectWordNear(ln, hit, whole = false) {
  const squash = (t) => t.replace(/[\s\\{}$~]/g, "").toLowerCase();
  const before = squash(hit.before || ""), after = squash(hit.after || "");
  let best = null;
  const lo = whole ? 0 : Math.max(0, ln - 3), hi = whole ? cm.lastLine() : Math.min(cm.lastLine(), ln + 3);
  for (const insensitive of [false, true]) {
    for (let l = lo; l <= hi; l++) {
      const text = cm.getLine(l), hay = insensitive ? text.toLowerCase() : text, w = insensitive ? hit.word.toLowerCase() : hit.word;
      for (let i = hay.indexOf(w); i !== -1; i = hay.indexOf(w, i + 1)) {
        const b = squash(text.slice(Math.max(0, i - 80), i)), a = squash(text.slice(i + w.length, i + w.length + 80));
        let score = l === ln ? 2 : 0, k = 0;
        while (k < b.length && k < before.length && b[b.length - 1 - k] === before[before.length - 1 - k]) k++;
        score += k;
        for (k = 0; k < a.length && k < after.length && a[k] === after[k]; k++);
        score += k;
        if (!best || score > best.score) best = { score, line: l, ch: i };
      }
    }
    if (best) break;
  }
  if (!best) return false;
  const from = { line: best.line, ch: best.ch }, to = { line: best.line, ch: best.ch + hit.word.length };
  cm.setCursor(to);
  cm.scrollIntoView({ from, to }, cm.getScrollInfo().clientHeight / 3);
  const mark = cm.markText(from, to, { className: "cm-synctex-word" });  // exactly the word, for a few seconds
  setTimeout(() => mark.clear(), 3000);
  return true;
}
function pdfWordClicked() {
  // the word the browser selected on the double click, with the text around it on the page
  const sel = getSelection();
  if (!sel.rangeCount) return null;
  const range = sel.getRangeAt(0);
  const word = (sel.toString().match(/[\p{L}\p{N}]+(?:[-'’.][\p{L}\p{N}]+)*/u) || [""])[0];
  const span = (range.startContainer.nodeType === 3 ? range.startContainer.parentElement : range.startContainer)?.closest?.(".textLayer span");
  if (!word || !span) return null;
  const own = span.textContent, at = range.startContainer.nodeType === 3 ? range.startOffset : 0;
  const around = (el, dir) => {
    let out = "";
    for (let s = el[dir]; s && out.length < 80; s = s[dir]) {
      if (s.classList?.contains("lineno") || !s.textContent) continue;
      out = dir === "previousElementSibling" ? s.textContent + out : out + s.textContent;
    }
    return out;
  };
  const start = own.indexOf(word, Math.max(0, at - word.length));
  const cut = start >= 0 ? start : at;
  let box = null;
  if (start >= 0 && span.firstChild?.nodeType === 3) {
    const r = document.createRange();
    r.setStart(span.firstChild, start);
    r.setEnd(span.firstChild, start + word.length);
    box = r.getBoundingClientRect();
  }
  return { word, box, before: (around(span, "previousElementSibling") + own.slice(0, cut)).slice(-80), after: (own.slice(cut + word.length) + around(span, "nextElementSibling")).slice(0, 80) };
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
const AUTO_DELAY = DOCX ? 1500 : 400;  // a Word paper: each PDF takes Word a few seconds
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
  const [lp, le] = Object.entries(docs).find(([, x]) => x.live && x.doc === cm.getDoc()) || [];
  if (le) {
    if (changes.every((c) => c.origin === "remote")) return;  // someone else's edit: nothing of ours to send or save
    liveLocalChange(lp, le);
  }
  markDirty();
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => {
    for (const [p, e] of Object.entries(docs)) if (isDirty(e) && !e.live) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
  }, 600);
  scheduleAuto();
});

async function saveDoc(path, overrideBase = null) {
  const e = docs[path];
  if (!e || !e.editable) return true;
  if (e.live) return liveSave(path, overrideBase != null);
  if (!isDirty(e) && overrideBase == null) return true;
  if (conflict?.path === path && overrideBase == null) return false;
  const text = e.doc.getValue();
  const gen = e.doc.changeGeneration();
  let r;
  try { r = await api("/api/file", { method: "PUT", json: { path, text, base: overrideBase ?? e.base } }); }
  catch { return false; }  // the server is away: the edit stays in the editor (and as a draft in the browser)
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
  if (VIEWER) return;
  clearTimeout(autoTimer);
  if (saving) { scheduleAuto(); return; }
  saving = true;
  try {
    let ok = true;
    for (const p of Object.keys(docs)) ok = (await saveDoc(p)) && ok;
    markDirty();
    fastPollUntil = performance.now() + 15000;
    try { await api("/api/compile", { method: "POST", json: {} }); }
    catch { setBuild("error", "서버에 연결할 수 없어요"); return; }  // the server is away: saved and compiled when it is back
    clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, 60);
    setBuild("building", ok ? (DOCX ? "저장 · PDF 만드는 중…" : "저장 · 컴파일 중…") : "컴파일 중 (일부 파일 저장 안 됨)");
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
    if (e.live || !h || h === e.base || conflict?.path === path) continue;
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
  if (conflict.live) { liveSend({ t: "reload", path: conflict.path }); conflict = null; return hideBanner(); }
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
  if (await (conflict.live ? liveSave(path, true) : saveDoc(path, hash))) { markDirty(); api("/api/compile", { method: "POST", json: {} }); }
};

// ===========================================================================
// Word papers: what cannot be typed (tables, pictures, equations, footnote marks) is one token
// in brackets, ⟦표 1⟧, ⟦그림⟧, ... The cursor steps over a token and Backspace removes it whole;
// cut and paste moves the object itself (studio/docx_text.py).
// ===========================================================================
const isDocxPath = (p) => ext(p) === "docx";
const TOKEN_RE = /\u27e6[^\u27e6\u27e7\n]{1,40}\u27e7/g;
const tokenMarks = new WeakMap();
function markTokens(doc) {
  for (const m of tokenMarks.get(doc) || []) m.clear();
  const marks = [];
  doc.eachLine((lh) => {
    const text = lh.text;
    if (!text.includes("\u27e6")) return;
    const line = doc.getLineNumber(lh);
    for (const m of text.matchAll(TOKEN_RE)) {
      marks.push(doc.markText({ line, ch: m.index }, { line, ch: m.index + m[0].length },
        { atomic: true, className: "cm-docx-token", title: "Word에서만 고칠 수 있는 부분이에요 (지우거나 옮길 수는 있어요)" }));
    }
  });
  tokenMarks.set(doc, marks);
}
let tokenTimer = null;
cm.on("changes", (_cm, changes) => {
  const doc = cm.getDoc();
  if (!isDocxPath(currentPath) || !changes.some((c) => c.text.join("").includes("\u27e6") || c.removed.join("").includes("\u27e6"))) return;
  clearTimeout(tokenTimer);
  tokenTimer = setTimeout(() => markTokens(doc), 120);
});
if (DOCX) {
  $("compileBtn").innerHTML = "저장 · PDF <kbd>Ctrl S</kbd>";
  $("compileBtn").title = "모든 변경을 저장하고 PDF를 다시 만듭니다";
  $("autoToggle").lastChild.textContent = " 실시간 PDF";
  $("autoToggle").title = "입력을 멈추면 자동으로 저장하고 PDF를 다시 만듭니다";
}
$("openWordBtn").classList.toggle("hidden", !DOCX || GUEST);
$("openWordBtn").onclick = async () => {
  await saveAndCompile();
  const r = await api("/api/open-main", { method: "POST", json: {} });
  toast(r.ok ? "Word에서 열었어요. 표·그림·서식은 Word에서 고치고 저장하면 여기에 바로 반영돼요. Word에 열려 있는 동안은 여기서 저장되지 않으니, 다 고친 뒤 Word를 닫아 주세요."
    : (r.data?.error || "Word에서 열지 못했어요"), 9000);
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
  const hit = pdfWordClicked();
  if (DOCX) {
    // no SyncTeX for Word: find the word, with the text around it, in the document's text
    if (!hit?.word || VIEW === "pdf") return;
    if (!panels.editor) { panels.editor = true; applyPanels(); }
    await openText(MAIN);
    if (!selectWordNear(0, hit, true)) toast("편집기에서 이 단어를 찾지 못했어요");
    return;
  }
  if (hit?.box) {  // keep the word marked in the PDF too: the selection itself goes away when the editor takes the focus
    const hl = document.createElement("div");
    hl.className = "hl word";
    Object.assign(hl.style, { left: `${hit.box.left - rect.left - 1}px`, top: `${hit.box.top - rect.top - 1}px`, width: `${hit.box.width + 2}px`, height: `${hit.box.height + 2}px` });
    div.appendChild(hl);
    setTimeout(() => hl.remove(), 3000);
  }
  const r = await api(`/api/synctex/inverse?layout=${layout}&page=${Number(div.dataset.index) + 1}&x=${(ev.clientX - rect.left) / currentScale}&y=${(ev.clientY - rect.top) / currentScale}`);
  if (!r.ok) return toast("이 위치에 해당하는 소스를 찾지 못했어요");
  if (VIEW === "pdf") {
    await api("/api/nav", { method: "POST", json: { kind: "src", file: r.data.file, line: r.data.line, word: hit?.word, before: hit?.before, after: hit?.after } });
    return toast("편집기 화면에서 해당 줄로 이동했어요");
  }
  if (!panels.editor) { panels.editor = true; applyPanels(); }
  openText(r.data.file, r.data.line, hit);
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
    setBuild("error", DOCX ? "PDF를 만들지 못했어요" : "LaTeX 오류 · 마지막 정상 PDF 표시 중");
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
    if (st.state === "building") setBuild("building", DOCX ? "PDF 만드는 중…" : st.phase === "refs" ? "참조 정리 중… (PDF는 이미 갱신됨)" : "컴파일 중…");
    else if (st.state === "ok") setBuild("ok", `${DOCX ? "PDF 갱신 완료" : "컴파일 완료"}${st.seconds != null ? ` · ${st.seconds}s` : ""}${st.fast ? " ⚡" : ""}${st.warnings ? ` · 미정의 ref/cite ${st.warnings}` : ""}`);
  }
}
let uiVersion = null;
let pollTimer = null;
let navSeq = null;
let reloading = false;
async function poll() {
  try {
    const r = await api(`/api/status?layout=${encodeURIComponent(layout)}`);
    if (r.status === 403 && GUEST) return shareEnded();
    if (r.status === 404) {  // the paper folder was renamed or removed while this page was open
      setBuild("error", `${PAPER} 폴더를 찾을 수 없어요 · 왼쪽 위에서 다른 논문을 골라 주세요`);
      clearTimeout(pollTimer);
      pollTimer = setTimeout(poll, 3000);
      return;
    }
    if (uiVersion && r.data.ui && r.data.ui !== uiVersion) {
      // The studio page itself was updated: unsaved edits are kept as drafts, so reload is safe.
      for (const [p, e] of Object.entries(docs)) if (isDirty(e) && !e.live) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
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
      if (nav.kind === "src" && VIEW === "editor") openText(nav.file, nav.line, nav.word ? nav : null);
      if (nav.kind === "pdf" && VIEW === "pdf") {
        if (nav.layout !== layout && status[nav.layout]) { layout = nav.layout; store.set("layout", layout); renderLayouts(); await showPdf({ keepPage: false }); }
        showPdfLocation(nav);
      }
    }
    status = r.data.status;
    if (r.data.version && (r.data.version !== studioInfo.version || r.data.latest !== studioInfo.latest)) {
      if (r.data.latest && !GUEST && r.data.latest !== studioInfo.latest) toast(`Studio 새 버전 v${r.data.latest} 이 나왔어요 · 왼쪽 위 메뉴에서 받는 방법을 볼 수 있어요`, 6000);
      studioInfo = { version: r.data.version, latest: r.data.latest };
      renderPaperMenu();
    }
    if (r.data.share) {
      if (!GUEST && !switchingShare && r.data.share.on !== SHARED) {  // sharing was switched in another tab: start over in the right mode
        for (const [p, e] of Object.entries(docs)) if (isDirty(e) && !e.live) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
        reloading = true;
        return location.reload();
      }
      const had = JSON.stringify(shareInfo);
      shareInfo = r.data.share;
      if (JSON.stringify(shareInfo) !== had && $("shareMenu").classList.contains("open") && document.activeElement?.id !== "shareName") renderShare();
      $("roleBadge").classList.toggle("hidden", !VIEWER);
    }
    diskHashes = r.data.hashes;
    if (!status[layout]) layout = r.data.layouts[0];
    renderStatus();
    if (r.data.treeVersion !== treeVersion) { treeVersion = r.data.treeVersion; await loadTree(); }
    if (!currentPath) {
      const want = pstore.get("file", MAIN);
      await openPath(tree.some((e) => e.path === want) ? want : MAIN);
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
// Sharing and live editing
// ===========================================================================
// While a paper is shared, its editable files are not loaded and saved by each page on its own:
// every page holds the same text, kept in step through a WebSocket. A local edit becomes a splice
// {pos, del, ins}; one is sent at a time, on the revision this page knows, and the rest wait.
// Edits of others that arrive meanwhile are applied here and the waiting edits are adjusted to
// them (xform). The server refuses an edit made on an old revision ("nack"); it is then sent again.
// Without a connection, editing goes on: the edits wait, and when the connection is back they are
// adjusted to what the server has by then and sent (see the "doc" message).
// Undo takes back only this page's own edits: for each one the splice that undoes it is kept, and
// kept valid by adjusting it to every edit of others that comes in.
const live = { ws: null, online: false, me: null, peers: new Map(), opening: new Map(), saving: [] };
let shareInfo = { on: SHARED, links: null, tunnel: null };
let shareScope = null;  // which pair of links the panel shows: "public" (anywhere) or "lan" (same network)

// a: an edit made here and not yet accepted; b: an edit accepted by the server; both made on the same text.
// Returns [a as it applies after b, b as it applies after a]; either order then gives the same text.
function xform(a, b) {
  const a2 = a.pos + a.del, b2 = b.pos + b.del;
  if (a2 <= b.pos) return [a, { pos: b.pos + a.ins.length - a.del, del: b.del, ins: b.ins }];
  if (a.pos >= b2) return [{ pos: a.pos + b.ins.length - b.del, del: a.del, ins: a.ins }, b];
  // the two edits touch the same stretch: it ends up replaced by both insertions, the server's first
  const L = Math.min(a.pos, b.pos), R = Math.max(a2, b2), ins = b.ins + a.ins;
  return [{ pos: L, del: (b.pos - L) + b.ins.length + (R - b2), ins }, { pos: L, del: (a.pos - L) + a.ins.length + (R - a2), ins }];
}
function spliceBetween(old, text) {
  let a = 0;
  const max = Math.min(old.length, text.length);
  while (a < max && old[a] === text[a]) a++;
  let b = 0;
  while (b < max - a && old[old.length - 1 - b] === text[text.length - 1 - b]) b++;
  return { pos: a, del: old.length - b - a, ins: text.slice(a, text.length - b) };
}
const readOnlyFor = (e) => !e.editable || VIEWER;
function liveSend(m) { if (live.ws?.readyState === 1) live.ws.send(JSON.stringify(m)); }
function setLiveOnline(on) {
  live.online = on;
  document.body.classList.toggle("live-offline", SHARED && !on);
  const e = Object.values(docs).find((x) => x.doc === cm.getDoc());
  if (e) cm.setOption("readOnly", readOnlyFor(e));
}
function liveConnect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${withPaper("/api/live")}`);
  live.ws = ws;
  ws.onopen = () => {
    liveSend({ t: "hello", name: myName });
    for (const [p, e] of Object.entries(docs)) if (e.live) liveSend({ t: "open", path: p });  // after a reconnect: take the server's text
    for (const p of live.opening.keys()) if (!docs[p]) liveSend({ t: "open", path: p });
    setLiveOnline(true);
    sendCursor();
  };
  ws.onmessage = (ev) => { try { liveMessage(JSON.parse(ev.data)); } catch (e) { console.error(e); } };
  ws.onclose = (ev) => {
    if (live.ws !== ws) return;
    setLiveOnline(false);
    if (ev.code === 4000) return shareEnded();
    setTimeout(liveConnect, 1500);
  };
}
function shareEnded() {
  if (reloading) return;
  reloading = true;
  if (!GUEST) return location.reload();
  const o = document.createElement("div");
  o.id = "nameGate";
  o.innerHTML = `<form><h2>공유가 끝났어요</h2><p>이 논문의 공유가 꺼졌거나 링크가 더 이상 맞지 않아요. 링크를 준 사람에게 확인해 주세요.</p></form>`;
  document.body.append(o);
}
function liveOpen(path) {
  if (live.opening.has(path)) return live.opening.get(path).promise;
  let resolve;
  const promise = new Promise((r) => (resolve = r));
  live.opening.set(path, { promise, resolve });
  liveSend({ t: "open", path });
  setTimeout(() => { if (live.opening.get(path)?.resolve === resolve) { live.opening.delete(path); resolve(false); } }, 8000);
  return promise;
}
function liveFlush(path) {
  const L = docs[path]?.live;
  if (!L || L.out || !L.queue.length || !live.online) return;
  L.out = L.queue.shift();
  liveSend({ t: "op", path, rev: L.rev, ...L.out });
}
const applySplice = (t, o) => t.slice(0, o.pos) + o.ins + t.slice(o.pos + o.del);
const newLive = (text, rev) => ({ rev, out: null, queue: [], shadow: text, base: text, undo: [], redo: [], undoing: null, into: null, editedAt: 0, sealed: true });
function liveLocalChange(path, e) {
  const text = e.doc.getValue(), L = e.live;
  if (text === L.shadow) return;
  const op = spliceBetween(L.shadow, text);
  const inverse = { pos: op.pos, del: op.ins.length, ins: L.shadow.slice(op.pos, op.pos + op.del) };
  if (L.undoing) L.into.push(inverse);  // an undo or redo: its inverse goes to the other stack (see liveUndo)
  else {
    const now = Date.now(), top = L.undo[L.undo.length - 1];
    if (top && !L.sealed && now - L.editedAt < 700) top.push(inverse);  // typing in one go is undone in one go
    else { L.undo.push([inverse]); if (L.undo.length > 300) L.undo.shift(); }
    L.sealed = false;
    L.editedAt = now;
    L.redo.length = 0;
  }
  L.shadow = text;
  L.queue.push(op);
  e.liveDirty = true;
  liveFlush(path);
}
// The undo and redo stacks hold groups of splices; read from the newest backwards, each one applies to the text
// as it is after the ones before it were applied. An edit of someone else is carried through that whole chain.
function shiftStack(stack, b) {
  for (let g = stack.length - 1; g >= 0; g--) {
    for (let i = stack[g].length - 1; i >= 0; i--) { let q; [q, b] = xform(stack[g][i], b); stack[g][i] = q; }
  }
}
function liveUndo(e, redo) {
  const L = e.live, group = (redo ? L.redo : L.undo).pop();
  if (!group) return;
  const back = [];
  L.undoing = true;
  L.into = back;
  let end = null;
  cm.operation(() => {
    for (let i = group.length - 1; i >= 0; i--) {
      const v = group[i], len = e.doc.getValue().length;
      if ((!v.del && !v.ins) || v.pos > len) continue;
      const del = Math.min(v.del, len - v.pos);
      e.doc.replaceRange(v.ins, e.doc.posFromIndex(v.pos), e.doc.posFromIndex(v.pos + del), "liveundo");
      liveLocalChange(Object.keys(docs).find((p) => docs[p] === e), e);  // one inverse per step, in order
      end = v.pos + v.ins.length;
    }
  });
  L.undoing = false;
  L.into = null;
  L.sealed = true;
  if (back.length) (redo ? L.undo : L.redo).push(back);
  if (end != null) { cm.setCursor(e.doc.posFromIndex(end)); cm.scrollIntoView(null, 80); }
}
function undoKey(redo) {
  const e = Object.values(docs).find((x) => x.doc === cm.getDoc());
  if (e?.live) { if (!VIEWER) liveUndo(e, redo); }
  else if (redo) cm.redo();
  else cm.undo();
}
function liveMessage(m) {
  if (m.t === "peers") {
    live.me = m.you;
    const seen = new Set();
    for (const p of m.peers) {
      seen.add(p.id);
      const old = live.peers.get(p.id);
      live.peers.set(p.id, Object.assign(old || {}, p));
      drawCursor(live.peers.get(p.id));
    }
    for (const [id, p] of live.peers) if (!seen.has(id)) { p.mark?.clear(); live.peers.delete(id); }
    return renderPeers();
  }
  if (m.t === "cursor") {
    const p = live.peers.get(m.id);
    if (p) { p.path = m.path; p.pos = m.pos; drawCursor(p, true); }
    return;
  }
  const path = m.path;
  if (m.t === "doc") {
    let e = docs[path];
    if (e?.live) {
      // Connected again. What was typed meanwhile is kept: it is adjusted to what the server has now and sent.
      const L = e.live;
      let mine = [L.out, ...L.queue].filter(Boolean);
      if (m.text === L.base) { /* nothing changed there, and the edit on its way never arrived */ }
      else if (L.out && m.text === applySplice(L.base, L.out)) mine.shift();  // the edit on its way did arrive
      else {
        let b = spliceBetween(L.base, m.text);  // what changed on the server, as one edit
        mine = mine.map((p) => { let q; [q, b] = xform(p, b); return q; });
        e.doc.replaceRange(b.ins, e.doc.posFromIndex(b.pos), e.doc.posFromIndex(b.pos + b.del), "remote");
        shiftStack(L.undo, b);
        shiftStack(L.redo, b);
      }
      if (!mine.length && e.doc.getValue() !== m.text) applyExternal(e, m.text);  // should not happen: take the server's text
      Object.assign(L, { rev: m.rev, out: null, queue: mine, base: m.text, shadow: e.doc.getValue() });
      e.liveDirty = m.dirty || mine.length > 0;
      liveFlush(path);
      if (e.liveDirty) scheduleAuto();  // what was typed without a connection is saved now
    } else {
      const doc = CodeMirror.Doc(m.text, modeFor(path));
      e = docs[path] = { doc, base: m.hash, savedGen: doc.changeGeneration(), editable: true, restoreView: pstore.get(`view:${path}`, null) };
      if (isDocxPath(path)) markTokens(doc);
      e.live = newLive(m.text, m.rev);
      e.liveDirty = m.dirty;
    }
    e.base = m.hash;
    live.opening.get(path)?.resolve(true);
    live.opening.delete(path);
    for (const p of live.peers.values()) if (p.path === path) drawCursor(p);
    return markDirty();
  }
  if (m.t === "error") {
    live.opening.get(path)?.resolve(false);
    live.opening.delete(path);
    for (const w of live.saving.splice(0)) w.path === path ? w.done(false) : live.saving.push(w);
    return toast(m.msg || `${path}: 오류`, 4000);
  }
  const e = docs[path], L = e?.live;
  if (!L) return;
  if (m.t === "op") {
    let b = { pos: m.pos, del: m.del, ins: m.ins };
    L.base = applySplice(L.base, b);
    if (L.out) [L.out, b] = xform(L.out, b);
    L.queue = L.queue.map((p) => { let q; [q, b] = xform(p, b); return q; });
    e.doc.replaceRange(b.ins, e.doc.posFromIndex(b.pos), e.doc.posFromIndex(b.pos + b.del), "remote");
    shiftStack(L.undo, b);
    shiftStack(L.redo, b);
    L.rev = m.rev;
    L.shadow = e.doc.getValue();
    e.liveDirty = true;
    markDirty();
  } else if (m.t === "ack") {
    L.rev = m.rev;
    if (L.out) L.base = applySplice(L.base, L.out);
    L.out = null;
    liveFlush(path);
  } else if (m.t === "nack") {
    if (L.out) liveSend({ t: "op", path, rev: L.rev, ...L.out });
  } else if (m.t === "saved") {
    e.base = m.hash;
    if (L.rev === m.rev && !L.out && !L.queue.length) e.liveDirty = false;
    if (conflict?.path === path) { conflict = null; hideBanner(); }
    for (const w of live.saving.splice(0)) w.path === path ? w.done(true) : live.saving.push(w);
    markDirty();
  } else if (m.t === "conflict") {
    if (VIEWER) return;  // a reader has nothing to decide
    conflict = { path, live: true };
    for (const w of live.saving.splice(0)) w.path === path ? w.done(false) : live.saving.push(w);
    showBanner(`${path} 이(가) 다른 곳(Claude/Codex 등)에서 바뀌었는데, 함께 편집 중인 내용에 저장하지 않은 변경이 있어요.`);
  }
}
async function liveSave(path, force) {
  const e = docs[path];
  if (!e.liveDirty && !force) return true;
  if (conflict?.path === path && !force) return false;
  if (!live.online) return false;  // saved after the connection is back (the top bar says that it is down)
  for (let i = 0; i < 150 && (e.live.out || e.live.queue.length); i++) await new Promise((r) => setTimeout(r, 20));  // let own edits arrive first
  const saved = new Promise((done) => { live.saving.push({ path, done }); setTimeout(() => done(false), 6000); });
  liveSend({ t: "save", path, force: !!force });
  return saved;
}

// ---- where the others are: a colored caret in the editor; hovering it shows the name ----
let cursorTimer = null;
function sendCursor() {
  if (!SHARED) return;
  clearTimeout(cursorTimer);
  cursorTimer = setTimeout(() => {
    const [path, e] = Object.entries(docs).find(([, x]) => x.doc === cm.getDoc()) || [];
    const shown = e?.live && !$("cmHost").classList.contains("hidden");
    liveSend({ t: "cursor", path: shown ? path : null, pos: shown ? cm.indexFromPos(cm.getCursor()) : 0 });
  }, 60);
}
function drawCursor(p, moved = false) {
  p.mark?.clear();
  p.mark = null;
  const e = docs[p.path];
  if (p.id === live.me || !e?.live) return;
  const el = document.createElement("span");
  el.className = "peer-cursor";
  el.style.setProperty("--c", p.color);
  el.dataset.name = p.name;
  el.title = p.name;
  el.append(document.createElement("i"));
  if (moved) { el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1500); }
  p.mark = e.doc.setBookmark(e.doc.posFromIndex(p.pos), { widget: el, insertLeft: true });
}
function renderPeers() {
  const others = [...live.peers.values()].filter((p) => p.id !== live.me);
  $("peers").replaceChildren(...others.map((p) => {
    const d = document.createElement("span");
    d.className = "peer-dot";
    d.style.background = p.color;
    d.textContent = [...p.name][0]?.toUpperCase() || "?";
    d.title = `${p.name}${p.role === "view" ? " (읽기 전용)" : ""}${p.path ? ` · ${p.path}` : ""}`;
    d.classList.toggle("reader", p.role === "view");
    d.onclick = () => { if (p.path && docs[p.path]) openText(p.path, docs[p.path].doc.posFromIndex(p.pos).line + 1); else if (p.path) openPath(p.path); };
    return d;
  }));
  $("shareBtn").classList.toggle("on", SHARED);
  if ($("shareMenu").classList.contains("open")) renderShare();
}

// ---- the 공유 button ----
let switchingShare = false;
const closeShare = () => $("shareMenu").classList.remove("open");
async function setShare(on) {
  const name = $("shareName")?.value.trim();
  if (name) { myName = name; store.set("collabName", name); }
  for (const b of $("sharePanel").querySelectorAll("button")) b.disabled = true;
  await saveAndCompile();
  switchingShare = true;  // the status poll must not reload the page on its own meanwhile
  const r = await api("/api/share", { method: "POST", json: { paper: PAPER, on } });
  if (!r.ok) { switchingShare = false; toast(r.data?.error || `공유를 ${on ? "켤" : "끌"} 수 없어요 (${r.status})`, 6000); return renderShare(); }
  if (on) sessionStorage.setItem("showShare", "1");
  reloading = true;
  location.reload();
}
function renderShare() {
  const p = $("sharePanel");
  const others = [...live.peers.values()].filter((x) => x.id !== live.me);
  const dot = (x) => `<span class="peer-dot${x.role === "view" ? " reader" : ""}" style="background:${esc(x.color)}">${esc([...x.name][0]?.toUpperCase() || "?")}</span>`;
  const who = `<div class="group">지금 함께 보는 사람</div>` + (others.length
    ? others.map((x) => `<div class="share-peer">${dot(x)}<span>${esc(x.name)}</span>${x.role === "view" ? `<span class="tag">읽기 전용</span>` : x.role === "edit" ? `<span class="tag edit">편집</span>` : ""}${x.path ? `<span class="muted where">${esc(x.path)}</span>` : ""}</div>`).join("")
    : `<div class="share-peer muted">아직 아무도 없어요</div>`);
  const nameRow = `<div class="group">내 이름</div><div class="share-row"><input id="shareName" type="text" maxlength="40" spellcheck="false" autocomplete="off"><button id="shareNameBtn">바꾸기</button></div>`;
  if (GUEST) {
    p.innerHTML = `${VIEWER ? `<p class="note">읽기 전용 링크로 들어왔어요. 고치는 내용은 실시간으로 보이지만 직접 고칠 수는 없어요.</p>` : ""}${nameRow}${who}`;
  } else if (!SHARED) {
    p.innerHTML = `<h3>함께 보기 · 함께 고치기</h3>
      <p>공유를 시작하면 이 논문의 링크 두 개가 만들어져요. 하나는 <b>편집 가능</b>, 하나는 <b>읽기 전용</b>이에요. 다른 논문은 보이지 않아요.</p>
      <div class="group">내 이름 (다른 사람에게 보여요)</div><div class="share-row"><input id="shareName" type="text" maxlength="40" spellcheck="false" autocomplete="off"></div>
      <div class="share-row end"><button id="shareStart" class="primary">공유 시작</button></div>`;
  } else {
    const L = shareInfo.links || {};
    if (!shareScope || !L[shareScope]) shareScope = L.public ? "public" : "lan";
    const cur = L[shareScope];
    const row = (role, label, hint) => `<div class="link-row"><div class="link-label"><b>${label}</b><span>${hint}</span></div><input type="text" readonly data-role="${role}"><button data-copy="${role}"${role === "edit" ? ' class="primary"' : ""}>복사</button></div>`;
    const note = shareScope === "public"
      ? (cur ? "Cloudflare를 거쳐 이 컴퓨터로 연결돼요. Studio를 다시 켜면 주소가 바뀌어요."
        : shareInfo.tunnel === "starting" ? "링크를 준비하고 있어요. 몇 초 뒤에 나타나요."
          : "이 컴퓨터에 <b>cloudflared</b>가 없어서 만들 수 없어요. <code>winget install Cloudflare.cloudflared</code> 로 설치한 뒤 Studio를 다시 켜고 공유를 다시 시작해 주세요.")
      : (cur ? "같은 연구실·학교 네트워크에 있는 컴퓨터에서 열 수 있어요." : "이 컴퓨터의 네트워크 주소로 열지 못했어요.");
    p.innerHTML = `<div class="seg small scope"><button data-scope="public">어디서나</button><button data-scope="lan">같은 네트워크</button></div>
      ${cur ? row("edit", "편집 가능", "함께 고칠 수 있어요") + row("view", "읽기 전용", "보기만 할 수 있어요") : ""}
      <p class="note">${note}</p>
      ${who}${nameRow}
      <div class="share-row end"><span class="muted">이 컴퓨터와 Studio가 켜져 있는 동안만 열려요.</span><button id="shareStop">공유 끝내기</button></div>`;
    for (const b of p.querySelectorAll(".scope button")) {
      b.classList.toggle("on", b.dataset.scope === shareScope);
      b.onclick = () => { shareScope = b.dataset.scope; renderShare(); };
    }
    for (const input of p.querySelectorAll(".link-row input")) {
      input.value = cur[input.dataset.role];
      input.onclick = () => input.select();
    }
    for (const b of p.querySelectorAll("button[data-copy]")) {
      b.onclick = async () => {
        const url = cur[b.dataset.copy];
        try { await navigator.clipboard.writeText(url); } catch { const i = p.querySelector(`input[data-role="${b.dataset.copy}"]`); i.select(); document.execCommand("copy"); }
        toast(b.dataset.copy === "edit" ? "편집 가능 링크를 복사했어요" : "읽기 전용 링크를 복사했어요");
      };
    }
    $("shareStop").onclick = () => setShare(false);
  }
  if ($("shareName")) $("shareName").value = myName;
  if ($("shareStart")) $("shareStart").onclick = () => setShare(true);
  if ($("shareNameBtn")) $("shareNameBtn").onclick = () => {
    const name = $("shareName").value.trim();
    if (!name) return;
    myName = name;
    store.set("collabName", name);
    liveSend({ t: "hello", name });
    toast("이름을 바꿨어요");
  };
}
$("shareBtn").onclick = (ev) => {
  ev.stopPropagation();
  if ($("shareMenu").classList.toggle("open")) renderShare();
};
document.addEventListener("click", (ev) => { if (!ev.target.closest("#shareMenu")) closeShare(); });
if (!PAPER) $("shareMenu").classList.add("hidden");
document.body.classList.toggle("guest", GUEST);
document.body.classList.toggle("viewer", VIEWER);
if (SHARED) {
  cm.on("cursorActivity", sendCursor);
  cm.on("swapDoc", sendCursor);
  liveConnect();
  renderPeers();
  if (sessionStorage.getItem("showShare")) { sessionStorage.removeItem("showShare"); $("shareMenu").classList.add("open"); renderShare(); }
}

// ---- the 기록 button: automatic snapshots of the paper, and going back to one ----
const fmtTime = (t) => { const d = new Date(t * 1000), p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; };
let studioInfo = { version: null, latest: null };
const histOpen = new Set();  // versions whose list of edits is unfolded
async function renderHistory() {
  const panel = $("histPanel");
  if (!panel.childElementCount) panel.innerHTML = `<div class="group">기록 불러오는 중…</div>`;
  const r = await api("/api/history");
  if (!r.ok || !r.data.available) { panel.innerHTML = `<p>이 컴퓨터에서 git을 찾지 못해 기록을 남기지 못하고 있어요. Git을 설치하면 자동으로 켜져요.</p>`; return; }
  const keepScroll = panel.scrollTop;
  panel.innerHTML = `<div class="hist-top"><div><h3>기록</h3><span class="muted">바뀌는 동안 1분마다 이 컴퓨터에 자동 저장돼요</span></div><button id="histNow">지금 저장</button></div>`;
  $("histNow").onclick = async () => {
    await saveAndCompile();
    const m = await api("/api/history", { method: "POST", json: {} });
    toast(m.data?.made ? "지금 상태를 기록에 저장했어요" : "마지막 기록 이후 바뀐 것이 없어요");
    renderHistory();
  };
  // one timeline: each saved version, and under it who changed what since the version before
  const versions = r.data.items, edits = [...(r.data.edits || [])].sort((a, b) => b.time - a.time);
  const groups = [];
  let k = 0;
  const pending = [];
  while (k < edits.length && (!versions.length || edits[k].time > versions[0].time)) pending.push(edits[k++]);
  if (pending.length) groups.push({ pending: true, time: pending[0].time, edits: pending });
  for (const v of versions) {
    const own = [];
    const floor = versions[versions.indexOf(v) + 1]?.time ?? -Infinity;
    while (k < edits.length && edits[k].time > floor) own.push(edits[k++]);
    groups.push({ ...v, edits: own });
  }
  if (!groups.length) panel.insertAdjacentHTML("beforeend", `<p class="note">아직 기록이 없어요.</p>`);
  const short = (t) => t.replace(/\n/g, "⏎ ");
  const dayOf = (t) => { const d = new Date(t * 1000), now = new Date(), y = new Date(now - 864e5); const same = (a, b) => a.toDateString() === b.toDateString();
    return same(d, now) ? "오늘" : same(d, y) ? "어제" : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
  const clock = (t) => { const d = new Date(t * 1000); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
  let day = null;
  for (const g of groups) {
    if (dayOf(g.time) !== day) { day = dayOf(g.time); panel.insertAdjacentHTML("beforeend", `<div class="group day">${esc(day)}</div>`); }
    const names = [...new Set(g.edits.map((e) => e.name))];
    const note = g.pending ? "아직 저장 전" : g.note && g.note !== "자동 저장" ? g.note : "";
    const files = !g.edits.length && g.files?.length ? g.files.slice(0, 3).join(", ") + (g.files.length > 3 ? ` 외 ${g.files.length - 3}개` : "") : "";
    const box = document.createElement("div");
    box.className = "ver";
    box.innerHTML = `<div class="ver-head"><b>${esc(clock(g.time))}</b>${names.map((n) => `<span class="tag who">${esc(n)}</span>`).join("")}${note ? `<span class="tag">${esc(note)}</span>` : ""}<span class="muted files">${esc(files)}</span></div>`;
    const head = box.firstChild;
    if (g.edits.length) {
      const key = g.pending ? "pending" : g.id;
      const more = document.createElement("button");
      more.className = "ghost fold";
      const list = document.createElement("div");
      list.className = "ver-edits";
      const show = () => { const open = histOpen.has(key); list.classList.toggle("hidden", !open); more.textContent = open ? "접기" : `수정 ${g.edits.length}곳`; };
      more.onclick = () => { histOpen.has(key) ? histOpen.delete(key) : histOpen.add(key); show(); };
      for (const ed of g.edits) {
        const row = document.createElement("div");
        row.className = "edit-row";
        row.title = "이 줄로 이동";
        row.innerHTML = `<div class="who"><b>${esc(ed.name)}</b> <span class="muted">${esc(clock(ed.time))} · ${esc(ed.path)} ${esc(ed.line)}번째 줄</span></div>${
          ed.removed ? `<div class="was">${esc(short(ed.removed))}</div>` : ""}${ed.added ? `<div class="now">${esc(short(ed.added))}</div>` : ""}`;
        row.onclick = () => { if (tree.some((x) => x.path === ed.path)) openText(ed.path, ed.line); };
        list.append(row);
      }
      head.append(more);
      box.append(list);
      show();
    }
    if (!g.pending && !VIEWER) {
      const b = document.createElement("button");
      b.className = "restore";
      b.textContent = "되돌리기";
      b.title = "이 시점의 파일로 되돌려요. 지금 상태도 기록에 남아요.";
      b.onclick = async () => {
        if (!b.classList.contains("sure")) { b.classList.add("sure"); b.textContent = "정말 되돌리기"; setTimeout(() => { b.classList.remove("sure"); b.textContent = "되돌리기"; }, 4000); return; }
        b.disabled = true;
        await saveAndCompile();
        const m = await api("/api/history/restore", { method: "POST", json: { id: g.id } });
        toast(m.ok ? `${dayOf(g.time)} ${clock(g.time)} 상태로 되돌렸어요` : (m.data?.error || "되돌리지 못했어요"), 4000);
        renderHistory();
      };
      head.append(b);
    }
    panel.append(box);
  }
  panel.scrollTop = keepScroll;
}
$("histBtn").onclick = (ev) => {
  ev.stopPropagation();
  if ($("histMenu").classList.toggle("open")) renderHistory();
};
document.addEventListener("click", (ev) => { if (!ev.target.closest("#histMenu")) $("histMenu").classList.remove("open"); });
if (GUEST || !PAPER) $("histMenu").classList.add("hidden");

// ===========================================================================
// Paper menu (top bar): switch papers, make a new one
// ===========================================================================
function gotoPaper(id) {
  // unsaved edits stay behind as drafts of this paper and come back when it is opened again
  for (const [p, e] of Object.entries(docs)) if (isDirty(e) && !e.live) pstore.set(`draft:${p}`, { base: e.base, text: e.doc.getValue() });
  reloading = true;
  const q = new URLSearchParams(location.search);
  q.set("paper", id);
  location.search = `?${q}`;
}
const closePaperMenu = () => $("paperMenu").classList.remove("open");
// Journal formats: a LaTeX paper is made in, or copied to, the format of a journal (studio/journals.py)
// No journal is the default: the author picks the journal first, and its official files are fetched then
let JOURNALS = [];
async function loadJournals(force) {
  if (loadJournals.done && !force) return;
  const r = await api("/api/journals").catch(() => null);
  if (r?.ok && r.data.journals?.length) { JOURNALS = r.data.journals; loadJournals.done = true; renderPaperMenu(); }
}
// Make sure the official files of a journal are here: download them, or ask the author to upload the zip
async function ensureJournal(jid) {
  const j = JOURNALS.find((x) => x.id === jid);
  if (!j) return false;
  if (j.ready) return true;
  toast(`${j.short} 공식 템플릿을 받는 중…`, 60000);
  const r = await api("/api/journals/fetch", { method: "POST", json: { journal: jid } });
  if (r.ok) { toast(`${j.short} 템플릿을 받았어요`); j.ready = true; return true; }
  toast("", 1);
  return askJournalZip(j, r.data?.error || `받지 못했어요 (${r.status})`);
}
function askJournalZip(j, why) {
  return new Promise((resolve) => {
    $("journalGet")?.remove();
    const box = document.createElement("div");
    box.id = "journalGet";
    box.innerHTML = `<b></b><button class="x" title="닫기">✕</button><p class="why"></p>
      <ol><li><a target="_blank" rel="noopener">공식 페이지</a>에서 템플릿 zip을 받아요.</li><li>받은 zip을 여기에 올려요: <input type="file" accept=".zip,application/zip"></li></ol><p class="state"></p>`;
    box.querySelector("b").textContent = `${j.short} 공식 템플릿 올리기`;
    box.querySelector(".why").textContent = why;
    const a = box.querySelector("a");
    a.href = j.page || "#";
    a.title = j.page || "";
    const done = (ok) => { box.remove(); resolve(ok); };
    box.querySelector(".x").onclick = () => done(false);
    box.querySelector("input").onchange = async (ev) => {
      const f = ev.target.files[0];
      if (!f) return;
      box.querySelector(".state").textContent = "올리는 중…";
      const r = await api(`/api/journals/upload?journal=${encodeURIComponent(j.id)}&name=${encodeURIComponent(f.name)}`,
        { method: "POST", body: f, headers: { "Content-Type": "application/zip" } });
      if (!r.ok) { box.querySelector(".state").textContent = r.data?.error || `올리지 못했어요 (${r.status})`; ev.target.value = ""; return; }
      j.ready = true;
      toast(`${j.short} 템플릿을 넣었어요`);
      done(true);
    };
    document.body.append(box);
  });
}
function journalNotes(id, notes) {
  if (notes?.length) sessionStorage.setItem(`journalNotes:${id}`, JSON.stringify(notes));
}
function showJournalNotes() {
  const key = `journalNotes:${PAPER}`;
  const notes = JSON.parse(sessionStorage.getItem(key) || "null");
  if (!notes?.length) return;
  const box = document.createElement("div");
  box.id = "journalNotes";
  box.innerHTML = `<b>저널 양식으로 바꾼 뒤 확인할 것</b><button title="닫기">✕</button><ul></ul>`;
  for (const n of notes) { const li = document.createElement("li"); li.textContent = n; box.querySelector("ul").append(li); }
  box.querySelector("button").onclick = () => { sessionStorage.removeItem(key); box.remove(); };
  document.body.append(box);
}
async function createPaper() {
  const input = $("newPaperName");
  const name = input.value.trim();
  if (!name) return input.focus();
  const kind = $("newPaperKind")?.value || "paper";
  const journal = kind === "paper" ? PROFILE?.journal || "" : "";
  if (journal && !(await ensureJournal(journal))) return;
  const r = await api("/api/papers", { method: "POST", json: { name, kind, journal } });
  if (!r.ok) { toast(r.data?.error || `만들 수 없어요 (${r.status})`, 5000); return input.focus(); }
  journalNotes(r.data.id, r.data.notes);
  gotoPaper(r.data.id);
}

// ===========================================================================
// First start: who is writing, what, and for which journal. The answers are kept in studio/.profile.json
// and used for every new document (the author's name, the journal of a new paper).
// ===========================================================================
let PROFILE = null;
async function loadProfile() {
  const r = await api("/api/profile").catch(() => null);
  PROFILE = r?.ok ? r.data.profile : null;
  return PROFILE;
}
const journalShort = (id) => JOURNALS.find((j) => j.id === id)?.short || "";
function freeName(base) {
  base = base.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[^A-Za-z0-9]+|[^A-Za-z0-9]+$/g, "").slice(0, 56) || "My_Document";
  const taken = new Set(PAPERS.map((x) => x.id.toLowerCase()));
  let n = base, i = 2;
  while (taken.has(n.toLowerCase())) n = `${base}_${i++}`;
  return n;
}
function suggestFolder(task, name, journal, other) {
  const ascii = (name || "").split(/\s+/).filter((w) => /^[A-Za-z][A-Za-z.'-]*$/.test(w));
  const surname = ascii.length ? ascii[ascii.length - 1].replace(/[^A-Za-z]/g, "") : "";
  if (task === "cv") return freeName(ascii.length ? `${ascii.join("_")}_CV` : "My_CV");
  if (task === "other") return freeName(/[A-Za-z0-9]/.test(other || "") ? other : "My_Document");
  return freeName(`${surname || "My"}_Paper${journal ? "_" + journalShort(journal).replace(/[^A-Za-z0-9]/g, "") : ""}`);
}
async function openSetup(edit) {
  if (GUEST || $("setup")) return;
  await loadJournals();
  const p = PROFILE || {};
  const box = document.createElement("div");
  box.id = "setup";
  box.innerHTML = `<div class="card">
    <h2>${edit ? "내 정보" : "Manuscript Studio 시작하기"}</h2>
    <p class="lead">${edit ? "새 문서를 만들 때 쓰는 정보예요." : "몇 가지만 알려 주시면 첫 문서를 바로 만들어 둘게요."}</p>
    <label class="field"><span>이름</span><input id="suName" type="text" placeholder="예: Gil-dong Hong" autocomplete="name"></label>
    <div class="field"><span>무엇을 하실 건가요?</span>
      <div class="opts">
        <label><input type="radio" name="suTask" value="paper"> 논문 작성</label>
        <label><input type="radio" name="suTask" value="cv"> CV 작성</label>
        <label><input type="radio" name="suTask" value="other"> 기타 <input id="suOther" type="text" placeholder="직접 입력 (예: 연구 계획서)"></label>
      </div></div>
    <label class="field" id="suJournalRow"><span>투고할 저널</span><select id="suJournal"><option value="">아직 정하지 않음</option>${JOURNALS.map((j) => `<option value="${esc(j.id)}">${esc(j.name)}</option>`).join("")}</select></label>
    <label class="field" id="suFormatRow"><span>형식</span><select id="suFormat"><option value="tex">LaTeX</option><option value="docx">Word (.docx)</option></select></label>
    <label class="field" id="suFolderRow"><span>폴더 이름</span><input id="suFolder" type="text" spellcheck="false" maxlength="64"></label>
    <p class="state"></p>
    <div class="buttons"><button id="suLater">${edit ? "저장만" : "나중에"}</button><button id="suGo" class="primary">${edit ? "저장하고 새 문서 만들기" : "시작"}</button></div>
  </div>`;
  document.body.append(box);
  const name = $("suName"), other = $("suOther"), journal = $("suJournal"), format = $("suFormat"), folder = $("suFolder");
  name.value = p.name || "";
  other.value = p.other || "";
  journal.value = p.journal || "";
  const task = () => box.querySelector("input[name=suTask]:checked")?.value || "paper";
  (box.querySelector(`input[name=suTask][value="${p.task || "paper"}"]`) || box.querySelector("input[name=suTask]")).checked = true;
  let folderTouched = false;
  const sync = () => {
    $("suJournalRow").hidden = task() !== "paper";
    $("suFormatRow").hidden = task() === "cv";
    if (!folderTouched) folder.value = suggestFolder(task(), name.value, journal.value, other.value);
  };
  folder.oninput = () => { folderTouched = true; };
  other.onfocus = () => { box.querySelector("input[name=suTask][value=other]").checked = true; sync(); };
  for (const el of [name, other, journal]) el.addEventListener("input", sync);
  box.querySelectorAll("input[name=suTask]").forEach((r) => (r.onchange = sync));
  sync();
  const state = box.querySelector(".state");
  const save = async (skipped) => {
    const r = await api("/api/profile", { method: "POST", json: { name: name.value, journal: task() === "paper" ? journal.value : p.journal || "", task: task(), other: other.value, skipped } });
    if (!r.ok) { state.textContent = r.data?.error || `저장하지 못했어요 (${r.status})`; return false; }
    PROFILE = r.data.profile;
    renderPaperMenu();
    return true;
  };
  $("suLater").onclick = async () => { if (await save(!edit)) box.remove(); };
  $("suGo").onclick = async () => {
    if (!name.value.trim()) { state.textContent = "이름을 적어 주세요"; return name.focus(); }
    if (task() === "other" && !other.value.trim()) { state.textContent = "어떤 문서인지 적어 주세요"; return other.focus(); }
    if (!folder.value.trim()) return folder.focus();
    const go = $("suGo");
    go.disabled = true;
    state.textContent = "";
    try {
      if (!(await save(false))) return;
      const t = task(), docx = t !== "cv" && format.value === "docx";
      const kind = docx ? "docx" : t === "cv" ? "cv" : t === "other" ? "doc" : "paper";
      const jid = kind === "paper" ? journal.value : "";
      if (jid) {
        state.textContent = `${journalShort(jid)} 공식 템플릿을 준비하는 중…`;
        if (!(await ensureJournal(jid))) { state.textContent = "저널 템플릿이 있어야 만들 수 있어요"; return; }
      }
      state.textContent = "만드는 중…";
      const r = await api("/api/papers", { method: "POST", json: { name: folder.value.trim(), kind, journal: jid, title: t === "other" ? other.value : "" } });
      if (!r.ok) { state.textContent = r.data?.error || `만들 수 없어요 (${r.status})`; return folder.focus(); }
      journalNotes(r.data.id, r.data.notes);
      box.remove();
      gotoPaper(r.data.id);
    } finally { go.disabled = false; }
  };
  name.focus();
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
    if (x.format === "docx") b.querySelector("b").insertAdjacentHTML("beforeend", ` <span class="tag word">Word</span>`);
    b.onclick = () => { closePaperMenu(); if (x.id !== PAPER) gotoPaper(x.id); };
    items.push(b);
  }
  if (!PAPERS.length) { const d = document.createElement("div"); d.className = "paper-none"; d.textContent = "아직 논문이 없어요"; items.push(d); }
  const keep = $("newPaperName")?.value || "";
  const form = document.createElement("div");
  form.className = "paper-new";
  const keepKind = $("newPaperKind")?.value || "paper";
  const pj = journalShort(PROFILE?.journal);
  form.innerHTML = `<input id="newPaperName" type="text" placeholder="폴더 이름 (예: My_Paper)" spellcheck="false" autocomplete="off" maxlength="64"><select id="newPaperKind" title="만들 문서"><option value="paper">논문 · ${pj ? esc(pj) : "저널 미정"}</option><option value="cv">CV</option><option value="doc">기타 문서 (LaTeX)</option><option value="docx">Word (.docx)</option></select><button id="newPaperBtn" class="primary">만들기</button>`;
  form.querySelector("input").value = keep;
  form.querySelector("select").value = keepKind;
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
  const about = document.createElement("div");
  about.className = "paper-about";
  const me = document.createElement("div");
  me.className = "paper-me";
  if (!GUEST) {
    me.innerHTML = `<span></span> <button class="link">바꾸기</button>`;
    me.querySelector("span").textContent = PROFILE?.name ? `${PROFILE.name}${pj ? " · " + pj : ""}` : "이름·투고 저널을 아직 정하지 않았어요";
    me.querySelector("button").onclick = () => { closePaperMenu(); openSetup(true); };
  }
  about.innerHTML = studioInfo.version ? `Manuscript Studio v${esc(studioInfo.version)}${studioInfo.latest
    ? `<div class="newer">새 버전 <b>v${esc(studioInfo.latest)}</b> 이 나왔어요. Studio 폴더에서 <code>git pull</code> 을 실행하면 바로 적용돼요.</div>` : ""}` : "";
  $("paperList").replaceChildren(...items, ...rename, group("새 문서"), form, me, about);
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
  if (GUEST) return;  // a guest stays in the shared paper
  const open = $("paperMenu").classList.toggle("open");
  if (open) { refreshPapers(); loadJournals(); }
};
document.addEventListener("click", (ev) => { if (!ev.target.closest("#paperMenu")) closePaperMenu(); });
renderPaperMenu();
showJournalNotes();
if (!GUEST) loadProfile().then((p) => { renderPaperMenu(); if (!p) openSetup(false); });

applyPanels();
if (PAPER) poll();
else {
  setBuild("error", "논문이 없어요");
  viewport.innerHTML = `<p class="chat-empty">이 작업 폴더에 아직 논문이 없어요.<br>왼쪽 위 메뉴에서 새 논문을 만들어 주세요.</p>`;
  loadJournals();
  // a paper folder may also be added by hand: show it as soon as it is there
  setInterval(async () => {
    const r = await api("/api/papers").catch(() => null);
    if (r?.ok && r.data.papers.length && !$("setup") && document.activeElement?.id !== "newPaperName") location.reload();
  }, 2500);
}
