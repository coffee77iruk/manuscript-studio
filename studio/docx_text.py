"""Word (.docx) manuscripts as plain text, so the studio's editor can change them.

    text = read_text(docx_bytes)            # one line per paragraph
    new_bytes = write_text(docx_bytes, text) # the same file with the text changed

The text has one line per paragraph of the body (also those inside content controls).
Inside a line, a tab is a tab character and a line break is "↵". What cannot be typed as text
is shown as one token in brackets: a table takes a line of its own ("⟦표 1⟧"), and in a line a
picture, an equation, a footnote mark or a page break is "⟦그림⟧", "⟦수식⟧", "⟦각주 1⟧", ...
A token can be deleted or moved (also to another paragraph, as when Enter splits a paragraph),
but not changed: a token typed by hand is plain text.

Writing changes only what was edited: the old and new text of each paragraph are compared
character by character, and the characters are changed inside the runs that hold them, so
the formatting of untouched text (and of text typed next to it) is kept. A new paragraph
takes its formatting from the paragraph before it (a heading is followed by body text, as
in Word). Only the standard library is used.
"""

from __future__ import annotations

import copy
import difflib
import io
import re
import zipfile
import xml.etree.ElementTree as ET

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
DOC_PART = "word/document.xml"
BREAK = "↵"   # ↵ : a line break inside a paragraph
TOKEN_RE = re.compile(r"⟦[^⟦⟧\n]{1,40}⟧")   # ⟦...⟧


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


# Run children that are text-like (each one character of the line) or invisible.
INLINE = {w("tab"): "\t", w("cr"): BREAK, w("noBreakHyphen"): "‑"}
INVISIBLE_IN_RUN = {w("rPr"), w("fldChar"), w("instrText"), w("delText"), w("lastRenderedPageBreak"),
                    w("softHyphen"), w("commentReference"), w("annotationRef"), w("delInstrText")}
# Paragraph children whose content is part of the line.
DESCEND = {w("hyperlink"), w("smartTag"), w("customXml"), w("ins"), w("moveTo"), w("dir"), w("bdo"), w("fldSimple")}
SKIP_IN_PARA = {w("del"), w("moveFrom"), w("pPr")}


class DocxError(ValueError):
    pass


def _atom_label(el: ET.Element) -> str | None:
    """The token of a run child or paragraph child that is not text, or None for one that is not shown."""
    tag = el.tag
    if tag in (w("drawing"), w("pict"), w("object"), f"{{{MC}}}AlternateContent"):
        return "그림"
    if tag == w("footnoteReference"):
        return f"각주 {el.get(w('id'), '')}".strip()
    if tag == w("endnoteReference"):
        return f"미주 {el.get(w('id'), '')}".strip()
    if tag in (f"{{{M}}}oMath", f"{{{M}}}oMathPara"):
        return "수식"
    if tag == w("sym"):
        return "기호"
    if tag == w("ptab"):
        return "탭"
    if tag == w("br"):
        kind = el.get(w("type"), "textWrapping")
        return {"page": "쪽 나눔", "column": "단 나눔"}.get(kind)
    return None


class Unit:
    """One character of a line and where it lives in the XML."""
    __slots__ = ("kind", "el", "owner", "idx", "s")

    def __init__(self, kind: str, el: ET.Element, owner: ET.Element, idx: int, s: str) -> None:
        self.kind = kind     # "c": character of the w:t `el` at `idx`; "e": inline element (tab, break); "a": token
        self.el = el
        self.owner = owner   # the element that holds `el` (a run, or a paragraph-level container)
        self.idx = idx
        self.s = s           # what the line shows for it


def _units(container: ET.Element, out: list[Unit]) -> None:
    for el in list(container):
        tag = el.tag
        if tag == w("r"):
            for c in list(el):
                if c.tag == w("t"):
                    for i, ch in enumerate(c.text or ""):
                        out.append(Unit("c", c, el, i, " " if ch in "\r\n" else ch))
                elif c.tag in INLINE:
                    out.append(Unit("e", c, el, 0, INLINE[c.tag]))
                elif c.tag == w("br"):
                    label = _atom_label(c)
                    out.append(Unit("a", c, el, 0, f"⟦{label}⟧") if label else Unit("e", c, el, 0, BREAK))
                elif c.tag in INVISIBLE_IN_RUN:
                    continue
                else:
                    label = _atom_label(c)
                    if label:
                        out.append(Unit("a", c, el, 0, f"⟦{label}⟧"))
        elif tag in DESCEND:
            _units(el, out)
        elif tag == w("sdt"):
            content = el.find(w("sdtContent"))
            if content is not None:
                _units(content, out)
        elif tag in SKIP_IN_PARA:
            continue
        else:
            label = _atom_label(el)
            if label:
                out.append(Unit("a", el, container, 0, f"⟦{label}⟧"))


class Block:
    """A line of the text: a paragraph, or a table (or other object) shown as one token."""
    __slots__ = ("el", "parent", "units", "line")

    def __init__(self, el: ET.Element, parent: ET.Element, units: list[Unit] | None, line: str) -> None:
        self.el, self.parent, self.units, self.line = el, parent, units, line


def _blocks(container: ET.Element, out: list[Block], counter: dict) -> None:
    for el in list(container):
        if el.tag == w("p"):
            units: list[Unit] = []
            _units(el, units)
            out.append(Block(el, container, units, "".join(u.s for u in units)))
        elif el.tag == w("tbl"):
            counter["tbl"] += 1
            out.append(Block(el, container, None, f"⟦표 {counter['tbl']}⟧"))
        elif el.tag in (w("sdt"), w("customXml")):
            content = el.find(w("sdtContent")) if el.tag == w("sdt") else el
            if content is not None:
                _blocks(content, out, counter)
        elif el.tag in (w("sectPr"), w("bookmarkStart"), w("bookmarkEnd"), w("proofErr"), w("permStart"), w("permEnd")):
            continue
        else:
            counter["obj"] += 1
            out.append(Block(el, container, None, f"⟦개체 {counter['obj']}⟧"))


def _read_xml(data: bytes) -> tuple[zipfile.ZipFile, str]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        xml = z.read(DOC_PART).decode("utf-8")
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError) as e:
        raise DocxError(f"Word 문서(.docx)로 읽을 수 없어요 ({e})") from e
    return z, xml


def _register_namespaces(xml: str) -> None:
    head = xml[:xml.find(">", xml.find("<w:document")) + 1] if "<w:document" in xml else xml[:4000]
    for prefix, uri in re.findall(r'xmlns:([A-Za-z_][\w.-]*)="([^"]+)"', head):
        if not re.fullmatch(r"ns\d+", prefix):
            try:
                ET.register_namespace(prefix, uri)
            except ValueError:
                pass


def _style_names(z: zipfile.ZipFile) -> dict[str, str]:
    """styleId -> style name. Word in other languages gives styles ids of its own ("a3" for the title in
    Korean), but the names of the built-in styles stay English ("Title", "heading 1")."""
    try:
        xml = z.read("word/styles.xml").decode("utf-8", "replace")
    except KeyError:
        return {}
    out = {}
    for m in re.finditer(r'<w:style\b[^>]*?w:styleId="([^"]+)"[^>]*>(.*?)</w:style>', xml, re.S):
        n = re.search(r'<w:name w:val="([^"]+)"', m.group(2))
        out[m.group(1)] = n.group(1) if n else m.group(1)
    return out


def _style_of(p: ET.Element, names: dict[str, str]) -> str:
    st = p.find(f"{w('pPr')}/{w('pStyle')}")
    sid = st.get(w("val")) if st is not None else ""
    return names.get(sid, sid) if sid else ""


def _parse(data: bytes):
    z, xml = _read_xml(data)
    _register_namespaces(xml)
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise DocxError(f"Word 문서의 본문을 읽을 수 없어요 ({e})") from e
    body = root.find(w("body"))
    if body is None:
        raise DocxError("Word 문서에 본문이 없어요")
    blocks: list[Block] = []
    _blocks(body, blocks, {"tbl": 0, "obj": 0})
    return z, xml, root, body, blocks


def read_text(data: bytes) -> str:
    """The text of a .docx file as the editor shows it: one line per paragraph."""
    return "\n".join(b.line for b in _parse(data)[4])


def title_of(data: bytes) -> str:
    """The title of a .docx: its document property, else the first paragraph in a Title style, else ""."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        core = z.read("docProps/core.xml").decode("utf-8", "replace")
        m = re.search(r"<dc:title>([^<]*)</dc:title>", core)
        if m and m.group(1).strip():
            return " ".join(m.group(1).split())[:200]
    except (zipfile.BadZipFile, KeyError):
        pass
    try:
        blocks = _parse(data)[4]
    except DocxError:
        return ""
    names = _style_names(zipfile.ZipFile(io.BytesIO(data)))
    for b in blocks[:40]:
        if b.units is None:
            continue
        if _style_of(b.el, names).lower() == "title" and b.line.strip():
            return TOKEN_RE.sub("", b.line).strip()[:200]
    return ""


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _tokens(line: str) -> list[str]:
    out, i = [], 0
    for m in TOKEN_RE.finditer(line):
        out.extend(line[i:m.start()])
        out.append(m.group(0))
        i = m.end()
    out.extend(line[i:])
    return out


def _detach(el: ET.Element, owner: ET.Element) -> None:
    for c in list(owner):
        if c is el:
            owner.remove(el)
            return


def _index(parent: ET.Element, el: ET.Element) -> int:
    for i, c in enumerate(parent):
        if c is el:
            return i
    raise DocxError("internal: element not found")


def _parent_in(root: ET.Element, el: ET.Element) -> ET.Element:
    for p in root.iter():
        for c in p:
            if c is el:
                return p
    raise DocxError("internal: parent not found")


def _new_t(text: str) -> ET.Element:
    t = ET.Element(w("t"))
    t.text = text
    t.set(XML_SPACE, "preserve")
    return t


def _new_run(rpr: ET.Element | None) -> ET.Element:
    r = ET.Element(w("r"))
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    return r


class Pool:
    """Tokens (pictures, footnotes, tables, ...) removed somewhere, so that the same token typed
    in elsewhere (a cut and paste, a paragraph split by Enter) brings the object itself back.
    `stash` keeps the objects removed by earlier saves (the caller holds it between saves), so a
    cut and a paste that are saved separately still move the object."""

    STASH_KEEP = 200   # objects kept per document

    def __init__(self, stash: dict | None = None) -> None:
        self.items: dict[str, list[tuple[ET.Element, ET.Element]]] = {}
        self.taken: set[int] = set()   # ids of objects already put in their new place: not deleted again
        self.stash = stash if stash is not None else {}

    def keep_rest(self) -> None:
        """Objects removed by this save and not put back: into the stash, newest last."""
        for s, lst in self.items.items():
            for el, owner in lst:
                if id(el) not in self.taken:
                    self.stash.setdefault(s, []).append((ET.tostring(el, encoding="unicode"), owner.tag))
        while sum(len(v) for v in self.stash.values()) > self.STASH_KEEP:
            oldest = next(iter(self.stash))
            self.stash[oldest].pop(0)
            if not self.stash[oldest]:
                del self.stash[oldest]

    def add(self, s: str, el: ET.Element, owner: ET.Element) -> None:
        self.items.setdefault(s, []).append((el, owner))

    def take(self, s: str) -> tuple[ET.Element, ET.Element] | None:
        lst = self.items.get(s)
        if not lst:
            kept = self.stash.get(s)
            if not kept:
                return None
            xml, owner_tag = kept.pop()       # the one removed last
            if not kept:
                del self.stash[s]
            try:
                el = ET.fromstring(xml)
            except ET.ParseError:
                return None
            self.taken.add(id(el))
            return el, ET.Element(owner_tag)  # a stand-in owner: it says whether the object lives in a run
        el, owner = lst.pop(0)
        _detach(el, owner)
        self.taken.add(id(el))
        return el, owner


def _insert(para: ET.Element, run: ET.Element, t: ET.Element, k: int, tokens: list[str], pool: Pool) -> None:
    """Put `tokens` into the paragraph at offset `k` of the w:t `t` (in run `run`)."""
    text = t.text or ""
    head, tail = text[:k], text[k:]
    t.text = head
    t.set(XML_SPACE, "preserve")
    cur_t: ET.Element | None = t
    pos = _index(run, t)
    rpr = run.find(w("rPr"))

    def put(el: ET.Element) -> None:
        nonlocal pos
        run.insert(pos + 1, el)
        pos += 1

    for tok in tokens:
        if len(tok) > 1:  # a token: the object, if one with this token was removed
            got = pool.take(tok)
            if got is None:
                tok_text = tok
            else:
                el, owner = got
                if owner.tag == w("r"):        # an element that lives inside a run
                    put(el)
                    cur_t = None
                else:                          # an element at paragraph level: the run is split around it
                    parent = _parent_in(para, run)
                    r2 = _new_run(rpr)
                    for c in list(run)[pos + 1:]:
                        run.remove(c)
                        r2.append(c)
                    at = _index(parent, run)
                    parent.insert(at + 1, el)
                    parent.insert(at + 2, r2)
                    run, pos, cur_t = r2, (0 if rpr is not None else -1), None
                continue
        else:
            tok_text = tok
        if tok_text == "\t":
            put(ET.Element(w("tab")))
            cur_t = None
        elif tok_text == BREAK:
            put(ET.Element(w("br")))
            cur_t = None
        else:
            if cur_t is None:
                cur_t = _new_t("")
                put(cur_t)
            cur_t.text = (cur_t.text or "") + tok_text
    if tail:
        if cur_t is None:
            cur_t = _new_t("")
            put(cur_t)
        cur_t.text = (cur_t.text or "") + tail
    if cur_t is not None:
        cur_t.set(XML_SPACE, "preserve")


def _place_new_run(para: ET.Element, units: list[Unit], i1: int, i2: int) -> tuple[ET.Element, ET.Element]:
    """A new, empty run for text typed where no text run is next to it (an empty paragraph, or
    between two objects). It takes the formatting of the paragraph mark."""
    ppr = para.find(w("pPr"))
    mark = ppr.find(w("rPr")) if ppr is not None else None
    rpr = None
    if mark is not None:
        rpr = copy.deepcopy(mark)
        rpr.tag = w("rPr")
        for c in list(rpr):
            if c.tag in (w("ins"), w("del"), w("moveFrom"), w("moveTo")):
                rpr.remove(c)
    run = _new_run(rpr)
    t = _new_t("")
    run.append(t)
    prev = units[i1 - 1] if i1 > 0 else None
    nxt = units[i2] if i2 < len(units) else None
    if prev is not None:
        anchor = prev.owner if prev.owner.tag == w("r") else prev.el
        parent = _parent_in(para, anchor)
        parent.insert(_index(parent, anchor) + 1, run)
    elif nxt is not None:
        anchor = nxt.owner if nxt.owner.tag == w("r") else nxt.el
        parent = _parent_in(para, anchor)
        parent.insert(_index(parent, anchor), run)
    else:
        para.insert(1 if ppr is not None and len(para) and para[0] is ppr else 0, run)
    return run, t


def _delete_units(units: list[Unit], pool: Pool) -> None:
    by_t: dict[int, tuple[ET.Element, set[int]]] = {}
    for u in units:
        if u.kind == "c":
            by_t.setdefault(id(u.el), (u.el, set()))[1].add(u.idx)
        elif id(u.el) not in pool.taken:
            _detach(u.el, u.owner)
    for t, idxs in by_t.values():
        t.text = "".join(ch for i, ch in enumerate(t.text or "") if i not in idxs)
        t.set(XML_SPACE, "preserve")


def _plan(units: list[Unit], line: str):
    old = [u.s for u in units]
    new = _tokens(line)
    return new, difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()


def _edit_paragraph(para: ET.Element, units: list[Unit], new: list[str], ops, pool: Pool) -> None:
    for tag, i1, i2, j1, j2 in reversed(ops):
        if tag == "equal":
            continue
        ins = new[j1:j2]
        gone = units[i1:i2]
        prev = units[i1 - 1] if i1 > 0 else None
        nxt = units[i2] if i2 < len(units) else None
        if not ins:
            _delete_units(gone, pool)
        elif prev is not None and prev.kind == "c":
            _delete_units(gone, pool)                       # after the deletion: the insertion point is before it
            _insert(para, prev.owner, prev.el, prev.idx + 1, ins, pool)
        elif nxt is not None and nxt.kind == "c":
            _insert(para, nxt.owner, nxt.el, nxt.idx, ins, pool)   # first: what is deleted lies before it
            _delete_units(gone, pool)
        else:
            _delete_units(gone, pool)
            run, t = _place_new_run(para, units, i1, i2)
            _insert(para, run, t, 0, ins, pool)


HEADING_RE = re.compile(r"heading|title|subtitle|caption|제목", re.I)


def _new_paragraph(template: ET.Element | None, line: str, pool: Pool, names: dict[str, str]) -> ET.Element:
    p = ET.Element(w("p"))
    rpr = None
    if template is not None:
        ppr = template.find(w("pPr"))
        heading = False
        if ppr is not None:
            ppr = copy.deepcopy(ppr)
            for c in list(ppr):
                if c.tag in (w("sectPr"), w("pPrChange")):
                    ppr.remove(c)
            style = ppr.find(w("pStyle"))
            if style is not None and HEADING_RE.search(names.get(style.get(w("val")) or "", style.get(w("val")) or "")):
                heading = True
                ppr.remove(style)
                for c in list(ppr):  # outline level and numbering of the heading do not carry over
                    if c.tag in (w("outlineLvl"), w("numPr")):
                        ppr.remove(c)
            p.append(ppr)
        if not heading:
            for r in template.iter(w("r")):
                if r.find(w("t")) is not None:
                    rpr = r.find(w("rPr"))
                    break
    run = _new_run(rpr)
    t = _new_t("")
    run.append(t)
    p.append(run)
    _insert(p, run, t, 0, _tokens(line), pool)
    return p


def write_text(data: bytes, text: str, stash: dict | None = None) -> bytes:
    """The .docx `data` with its text changed to `text` (as read_text gives it, edited).
    `stash` (a dict the caller keeps per document) remembers objects removed by earlier saves."""
    z, xml, root, body, blocks = _parse(data)
    old_lines = [b.line for b in blocks]
    new_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if old_lines == new_lines:
        return data
    ops = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes()
    names = _style_names(z)

    # Phase 1: what each changed paragraph becomes, and which objects are removed (they may come back elsewhere).
    pool = Pool(stash)
    edits: list[tuple[Block, list[str], list]] = []
    deleted: list[Block] = []
    inserts: list[tuple[Block | None, int, list[str]]] = []   # (insert after this block, order, lines)
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            continue
        olds, news = blocks[i1:i2], new_lines[j1:j2]
        paired = 0
        if tag == "replace":
            for b, line in zip(olds, news):
                if b.units is None:
                    break
                new, pops = _plan(b.units, line)
                edits.append((b, new, pops))
                for _t, a1, a2, _b1, _b2 in pops:
                    if _t in ("delete", "replace"):
                        for u in b.units[a1:a2]:
                            if u.kind == "a":
                                pool.add(u.s, u.el, u.owner)
                paired += 1
        for b in olds[paired:]:
            deleted.append(b)
            if b.units is None:
                pool.add(b.line, b.el, b.parent)
            else:
                for u in b.units:
                    if u.kind == "a":
                        pool.add(u.s, u.el, u.owner)
        if news[paired:]:
            after = blocks[i1 + paired - 1] if i1 + paired > 0 else None
            inserts.append((after, i1 + paired, news[paired:]))

    # Phase 2: change the paragraphs, add the new ones, remove the deleted ones.
    for b, new, pops in edits:
        _edit_paragraph(b.el, b.units, new, pops, pool)
    for after, at, lines in inserts:
        if after is not None:
            parent, pos = after.parent, _index(after.parent, after.el) + 1
            template = after.el if after.units is not None else None
        elif blocks:
            first = blocks[0]
            parent, pos = first.parent, _index(first.parent, first.el)
            template = first.el if first.units is not None else None
        else:
            parent = body
            sect = body.find(w("sectPr"))
            pos = _index(body, sect) if sect is not None else len(body)
            template = None
        for line in lines:
            moved = pool.take(line) if TOKEN_RE.fullmatch(line) else None
            el = moved[0] if moved else _new_paragraph(template, line, pool, names)
            parent.insert(pos, el)
            pos += 1
            if el.tag == w("p"):
                template = el
    for b in deleted:
        ppr = b.el.find(w("pPr"))
        if ppr is not None and ppr.find(w("sectPr")) is not None:  # holds a section break: kept, emptied
            for c in list(b.el):
                if c is not ppr:
                    b.el.remove(c)
        elif id(b.el) not in pool.taken:
            _detach(b.el, b.parent)
    pool.keep_rest()

    out_xml = ET.tostring(root, encoding="unicode")
    m_old = re.search(r"<w:document\b[^>]*>", xml)
    m_new = re.match(r"<[^>]+>", out_xml)
    if m_old and m_new:  # keep every namespace declaration of the original (Word needs the ignorable ones)
        out_xml = m_old.group(0) + out_xml[m_new.end():]
    out_xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + out_xml

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for info in z.infolist():
            payload = out_xml.encode("utf-8") if info.filename == DOC_PART else z.read(info.filename)
            out.writestr(info, payload, compress_type=info.compress_type)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# A new, empty manuscript
# ---------------------------------------------------------------------------

_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>"""
_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""
_CORE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title></dc:title></cp:coreProperties>"""
_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="Malgun Gothic" w:cs="Times New Roman"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US" w:eastAsia="ko-KR"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="360" w:lineRule="auto"/><w:jc w:val="both"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="240"/><w:jc w:val="center"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:jc w:val="left"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="28"/><w:szCs w:val="28"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:jc w:val="left"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:i/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:style>
</w:styles>"""


def new_document(paragraphs: list[tuple[str, str]]) -> bytes:
    """A small .docx with the given (style, text) paragraphs; style "" is body text."""
    def para(style: str, text: str) -> str:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        esc = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{esc}</w:t></w:r></w:p>'
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           f'<w:document xmlns:w="{W}"><w:body>' + "".join(para(s, t) for s, t in paragraphs) +
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" '
           'w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", _STYLES)
        z.writestr("docProps/core.xml", _CORE)
    return buf.getvalue()
