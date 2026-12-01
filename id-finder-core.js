/* Shared logic for the settings screen and the F-input screen. */
(function (global) {
  "use strict";
  const KEYS = {
    formula: "idFinder.formula",
    data: "idFinder.data2",        // JSON: { name, raw: [{ n, c: [...] }] }
    legacyCsv: "idFinder.csv",
    legacyName: "idFinder.csvName",
    idCol: "idFinder.idCol",
    headerMode: "idFinder.headerMode", // "auto" | "yes" | "no"
    lastF: "idFinder.lastF",
    xml: "idFinder.xml",              // JSON: { name, text }
    xmlTarget: "idFinder.xmlTarget",  // JSON: { path: [childIndex...], tags: [...], attr: name|null }
    modeRules: "idFinder.modeRules",  // JSON: [{ target, table: "value", fixed: "value" }]
    txMode: "idFinder.txMode",        // "table" | "fixed"
    startTarget: "idFinder.startTarget", // XML location for Table → Start
    stopTarget: "idFinder.stopTarget",   // XML location for Table → Stop
    startVal: "idFinder.startVal", stopVal: "idFinder.stopVal",
    collapsed: "idFinder.collapsed",  // JSON: { sectionId: true }
    program: "idFinder.program"       // JSON: { path, args, auto } – desktop app only
  };

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); return true; } catch (e) { return false; } },
    del(k) { try { localStorage.removeItem(k); } catch (e) {} }
  };

  const $ = (id) => document.getElementById(id);
  function setMsg(el, text, kind) { el.textContent = text || ""; el.className = "msg " + (kind || ""); }

  /* ---------- Formula ---------- */
  const MATH_NAMES = ["round","floor","ceil","abs","sqrt","log","log10","log2","exp","sin","cos","tan",
    "asin","acos","atan","atan2","pow","min","max","sign","trunc","PI","E"];

  function compileFormula(src) {
    const s = String(src || "").trim();
    if (!s) throw new Error("The formula is empty");
    if (!/^[0-9A-Za-z_+\-*/^%().,\s]*$/.test(s)) throw new Error("The formula contains invalid characters");
    const words = s.match(/[A-Za-z_][A-Za-z0-9_]*/g) || [];
    for (const w of words) {
      if (w !== "F" && !MATH_NAMES.includes(w)) throw new Error("Unknown name in formula: " + w);
    }
    if (!/\bF\b/.test(s)) throw new Error("The formula must contain the variable F");
    const js = s.replace(/\^/g, "**");
    const fn = new Function("F", "M", "const {" + MATH_NAMES.join(",") + "} = M; return (" + js + ");");
    const M = Object.assign({}, Math, { PI: Math.PI, E: Math.E });
    const f = (F) => fn(F, M);
    if (typeof f(1) !== "number") throw new Error("The formula does not return a number");
    return f;
  }

  /* ---------- Numbers ---------- */
  const toNum = (s) => {
    if (s == null) return NaN;
    const t = String(s).trim().replace(/,(?=\d{3}\b)/g, "");
    return t === "" ? NaN : Number(t);
  };
  const fmt = (x) => Number.isInteger(x) ? String(x) : String(+x.toPrecision(10));

  /* ---------- Column letters (A, B, ..., Z, AA, ...) ---------- */
  function colLetter(i) { let s = ""; i++; while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; }
  function colIndex(letters) { let n = 0; for (const ch of letters) n = n * 26 + (ch.charCodeAt(0) - 64); return n - 1; }

  /* ---------- CSV text -> raw rows [{ n: lineNumber, c: [...] }] ---------- */
  function detectDelimiter(text) {
    const first = text.split(/\r?\n/).find(l => l.trim()) || "";
    let best = ",", n = -1;
    for (const d of [",", ";", "\t", "|"]) { const c = first.split(d).length; if (c > n) { n = c; best = d; } }
    return best;
  }

  function csvToRaw(text) {
    text = String(text).replace(/^﻿/, "");
    const d = detectDelimiter(text);
    const raw = []; let row = []; let field = ""; let q = false; let line = 1; let rowStart = 1;
    const push = () => {
      row.push(field); field = "";
      if (row.some(x => x.trim() !== "")) raw.push({ n: rowStart, c: row.map(x => x.trim()) });
      row = [];
    };
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { field += '"'; i++; } else q = false; }
        else { if (c === "\n") line++; field += c; }
      } else if (c === '"') q = true;
      else if (c === d) { row.push(field); field = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        push(); line++; rowStart = line;
      } else field += c;
    }
    push();
    return raw;
  }

  /* ---------- XLSX (zip) -> raw rows, using the browser's built-in decompression ---------- */
  async function unzip(buf) {
    const dv = new DataView(buf), u8 = new Uint8Array(buf);
    let eocd = -1;
    for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 66000); i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error("The Excel file is damaged");
    const count = dv.getUint16(eocd + 10, true);
    let p = dv.getUint32(eocd + 16, true);
    const files = {};
    const dec = new TextDecoder("utf-8");
    for (let k = 0; k < count; k++) {
      if (dv.getUint32(p, true) !== 0x02014b50) break;
      const method = dv.getUint16(p + 10, true), csize = dv.getUint32(p + 20, true);
      const nlen = dv.getUint16(p + 28, true), elen = dv.getUint16(p + 30, true), clen = dv.getUint16(p + 32, true);
      const off = dv.getUint32(p + 42, true);
      const name = dec.decode(u8.subarray(p + 46, p + 46 + nlen));
      files[name] = { method, csize, off };
      p += 46 + nlen + elen + clen;
    }
    return async function read(name) {
      const f = files[name]; if (!f) return null;
      const start = f.off + 30 + dv.getUint16(f.off + 26, true) + dv.getUint16(f.off + 28, true);
      const data = u8.subarray(start, start + f.csize);
      if (f.method === 0) return dec.decode(data);
      if (f.method !== 8) throw new Error("Unsupported compression method");
      if (typeof DecompressionStream === "undefined") throw new Error("This browser is too old to read Excel files – save the file as CSV or update the browser");
      const ds = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
      return await new Response(ds).text();
    };
  }

  const byTag = (node, tag) => Array.from(node.getElementsByTagNameNS("*", tag));
  const xml = (s) => new DOMParser().parseFromString(s, "application/xml");

  async function xlsxToRaw(buf) {
    const read = await unzip(buf);
    let sheetPath = "xl/worksheets/sheet1.xml";
    const wb = await read("xl/workbook.xml"), rels = await read("xl/_rels/workbook.xml.rels");
    if (wb && rels) {
      const sheet = byTag(xml(wb), "sheet")[0];
      const rid = sheet && (sheet.getAttribute("r:id") || sheet.getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "id"));
      const rel = byTag(xml(rels), "Relationship").find(r => r.getAttribute("Id") === rid);
      if (rel) {
        let t = rel.getAttribute("Target");
        sheetPath = t.startsWith("/") ? t.slice(1) : "xl/" + t.replace(/^\.\//, "");
      }
    }
    const sheetXml = await read(sheetPath);
    if (!sheetXml) throw new Error("No worksheet found in the Excel file");
    const ssXml = await read("xl/sharedStrings.xml");
    const shared = ssXml ? byTag(xml(ssXml), "si").map(si => byTag(si, "t").map(t => t.textContent).join("")) : [];

    const raw = [];
    byTag(xml(sheetXml), "row").forEach((rowEl, ri) => {
      const n = parseInt(rowEl.getAttribute("r"), 10) || (ri + 1);
      const cells = [];
      byTag(rowEl, "c").forEach((c, ci) => {
        const ref = c.getAttribute("r") || "";
        const m = ref.match(/^([A-Z]+)/);
        const idx = m ? colIndex(m[1]) : ci;
        const type = c.getAttribute("t");
        const v = byTag(c, "v")[0];
        let val = "";
        if (type === "s") val = v ? (shared[parseInt(v.textContent, 10)] ?? "") : "";
        else if (type === "inlineStr") val = byTag(c, "t").map(t => t.textContent).join("");
        else if (type === "b") val = v ? (v.textContent === "1" ? "TRUE" : "FALSE") : "";
        else if (v) {
          val = v.textContent;
          if (!type || type === "n") { const x = Number(val); if (isFinite(x)) val = String(+x.toPrecision(15)); }
        }
        cells[idx] = String(val).trim();
      });
      for (let i = 0; i < cells.length; i++) if (cells[i] === undefined) cells[i] = "";
      if (cells.some(x => x !== "")) raw.push({ n, c: cells });
    });
    return raw;
  }

  /* ---------- Any file -> raw rows ---------- */
  async function fileToRaw(file) {
    const buf = await file.arrayBuffer();
    const u8 = new Uint8Array(buf);
    if (u8[0] === 0x50 && u8[1] === 0x4B) return xlsxToRaw(buf);                    // xlsx (zip)
    if (u8[0] === 0xD0 && u8[1] === 0xCF) throw new Error("This is an old Excel file (.xls). Open it in Excel and save it as .xlsx or .csv.");
    let text;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(u8); }
    catch (e) { text = new TextDecoder("windows-1255").decode(u8); }                // Hebrew Excel CSV
    return csvToRaw(text);
  }

  /* ---------- raw rows -> table ---------- */
  function looksLikeHeader(raw) {
    if (raw.length < 2) return false;
    // Header = the first row has text over a column whose other values are mostly numbers.
    const rest = raw.slice(1, 51);
    return raw[0].c.some((x, i) => {
      if (x === "" || isFinite(toNum(x))) return false;
      const vals = rest.map(r => r.c[i]).filter(v => v !== undefined && v !== "");
      return vals.length > 0 && vals.filter(v => isFinite(toNum(v))).length >= vals.length / 2;
    });
  }

  function buildTable(raw, headerMode) {
    if (!raw || !raw.length) throw new Error("The file is empty");
    const hasHeader = headerMode === "yes" ? true : headerMode === "no" ? false : looksLikeHeader(raw);
    const width = Math.max(...raw.map(r => r.c.length));
    const head = hasHeader ? raw[0] : null;
    const rows = (hasHeader ? raw.slice(1) : raw).map(r => {
      const c = r.c.slice(); while (c.length < width) c.push(""); return { n: r.n, c };
    });
    const headers = [];
    for (let i = 0; i < width; i++) {
      const t = head && head.c[i] ? head.c[i] : "";
      headers.push(t ? colLetter(i) + " – " + t : colLetter(i));
    }
    return { headers, rows, hasHeader, headerRow: head ? head.n : null };
  }

  function guessIdCol(table) {
    const i = table.headers.findIndex(h => /–\s*id$/i.test(h.trim()));
    if (i >= 0) return i;
    const j = table.headers.findIndex(h => /–.*id/i.test(h));
    if (j >= 0) return j;
    // first column that has numbers
    const k = table.headers.findIndex((h, ci) => table.rows.some(r => isFinite(toNum(r.c[ci]))));
    return k >= 0 ? k : 0;
  }

  /* ---------- Saved data ---------- */
  function loadSavedRaw() {
    const s = store.get(KEYS.data);
    if (s) { try { const o = JSON.parse(s); if (o && Array.isArray(o.raw)) return o; } catch (e) {} }
    const legacy = store.get(KEYS.legacyCsv);             // from the first version
    if (legacy && !/^PK/.test(legacy)) return { name: store.get(KEYS.legacyName), raw: csvToRaw(legacy) };
    return null;
  }
  function saveRaw(name, raw) {
    store.del(KEYS.legacyCsv); store.del(KEYS.legacyName);
    return store.set(KEYS.data, JSON.stringify({ name, raw }));
  }
  function clearData() { [KEYS.data, KEYS.legacyCsv, KEYS.legacyName, KEYS.idCol].forEach(store.del); }

  function loadConfig() {
    const out = { formulaSrc: store.get(KEYS.formula), formula: null, table: null, fileName: null,
                  idCol: null, headerMode: store.get(KEYS.headerMode) || "auto", errors: [] };
    if (out.formulaSrc !== null) {
      try { out.formula = compileFormula(out.formulaSrc); }
      catch (e) { out.errors.push("The saved formula is invalid: " + e.message); }
    }
    const saved = loadSavedRaw();
    if (saved) {
      out.fileName = saved.name;
      try { out.table = buildTable(saved.raw, out.headerMode); }
      catch (e) { out.errors.push("The saved file is invalid: " + e.message); }
    }
    if (out.table) {
      let idc = parseInt(store.get(KEYS.idCol), 10);
      if (!(idc >= 0 && idc < out.table.headers.length)) idc = guessIdCol(out.table);
      out.idCol = idc;
    }
    return out;
  }

  /* ---------- Lookup ---------- */
  function findRow(table, idCol, id) {
    const tol = 1e-9 * Math.max(1, Math.abs(id));
    let idx = table.rows.findIndex(r => Math.abs(toNum(r.c[idCol]) - id) <= tol);
    if (idx < 0) idx = table.rows.findIndex(r => (r.c[idCol] || "") === fmt(id));
    if (idx >= 0) return { row: table.rows[idx] };
    let best = null, bd = Infinity;
    table.rows.forEach(r => { const d = Math.abs(toNum(r.c[idCol]) - id); if (d < bd) { bd = d; best = r; } });
    return { row: null, closest: best ? best.c[idCol] : null };
  }

  /* The row whose number is one less (as in Excel / the file). */
  function previousRow(table, row) {
    const n = row.n - 1;
    return table.rows.find(r => r.n === n) || null;
  }

  function renderRow(tableEl, table, row) {
    tableEl.innerHTML = "";
    const trh = document.createElement("tr"), trd = document.createElement("tr");
    const th0 = document.createElement("th"); th0.textContent = "Row"; trh.appendChild(th0);
    const td0 = document.createElement("td"); td0.textContent = row.n; trd.appendChild(td0);
    table.headers.forEach((h, i) => {
      const th = document.createElement("th"); th.textContent = h; trh.appendChild(th);
      const td = document.createElement("td"); td.textContent = row.c[i] ?? ""; trd.appendChild(td);
    });
    tableEl.appendChild(trh); tableEl.appendChild(trd);
  }

  /* ---------- XML template ---------- */
  async function readXmlFile(file) {
    const u8 = new Uint8Array(await file.arrayBuffer());
    let enc = "utf-8";
    if (u8[0] === 0xFF && u8[1] === 0xFE) enc = "utf-16le";
    else if (u8[0] === 0xFE && u8[1] === 0xFF) enc = "utf-16be";
    else {
      const head = new TextDecoder("latin1").decode(u8.subarray(0, 200));
      const m = head.match(/<\?xml[^>]*encoding=["']([^"']+)["']/i);
      if (m) enc = m[1].toLowerCase();
    }
    let text;
    try { text = new TextDecoder(enc).decode(u8); } catch (e) { text = new TextDecoder("utf-8").decode(u8); }
    text = text.replace(/^﻿/, "");
    parseXml(text); // validate
    return text;
  }

  function parseXml(text) {
    const doc = new DOMParser().parseFromString(text, "application/xml");
    const err = doc.getElementsByTagName("parsererror")[0];
    if (err) throw new Error("The XML file is not valid: " + err.textContent.split("\n")[0].slice(0, 160));
    return doc;
  }

  const elemChildren = (el) => Array.from(el.children);

  /* Path of an element = indices among element children, starting at the root element. */
  function pathOf(el) {
    const path = [], tags = [], parts = [];
    const label = (e) => {
      const p = e.parentNode;
      if (!p || p.nodeType !== 1) return e.nodeName;
      const same = elemChildren(p).filter(c => c.nodeName === e.nodeName);
      return same.length > 1 ? e.nodeName + "[" + (same.indexOf(e) + 1) + "]" : e.nodeName;
    };
    while (el && el.parentNode && el.parentNode.nodeType === 1) {
      path.unshift(elemChildren(el.parentNode).indexOf(el)); tags.unshift(el.nodeName); parts.unshift(label(el));
      el = el.parentNode;
    }
    tags.unshift(el.nodeName); parts.unshift(el.nodeName);
    return { path, tags, label: "/" + parts.join("/") };
  }

  function resolveTarget(doc, target) {
    let el = doc.documentElement;
    if (!el || el.nodeName !== target.tags[0]) return null;
    for (let i = 0; i < target.path.length; i++) {
      el = elemChildren(el)[target.path[i]];
      if (!el || el.nodeName !== target.tags[i + 1]) return null;
    }
    if (target.attr && !el.hasAttribute(target.attr)) return null;
    return el;
  }

  function describeTarget(target) {
    // e.g. /Config/Channels/Channel[3]/@index   (position shown when needed is approximate; full index path kept internally)
    const base = target.label || "/" + target.tags.join("/");
    return base + (target.attr ? "/@" + target.attr : "");
  }

  function currentValue(el, target) {
    return target.attr ? el.getAttribute(target.attr) : el.textContent;
  }

  /* Apply a list of edits [{ target, value }] to the XML text and return the new text (keeps the XML declaration). */
  function applyEditsToXml(text, edits) {
    const doc = parseXml(text);
    for (const ed of edits) {
      const el = resolveTarget(doc, ed.target);
      if (!el) throw new Error("The XML location " + describeTarget(ed.target) + " no longer exists – choose it again in Settings.");
      if (ed.target.attr) el.setAttribute(ed.target.attr, ed.value);
      else el.textContent = ed.value;
    }
    let out = new XMLSerializer().serializeToString(doc).replace(/^<\?xml[^>]*\?>\s*/, "");
    const decl = text.match(/^\s*<\?xml[^>]*\?>\s*/);   // keep the original declaration and line break
    if (decl) out = decl[0].replace(/^\s+/, "").replace(/encoding=["'][^"']*["']/i, 'encoding="UTF-8"') + out;
    return out;
  }
  function applyToXml(text, target, value) { return applyEditsToXml(text, [{ target, value }]); }

  function loadXmlConfig() {
    let xml = null, target = null, rules = [];
    try { xml = JSON.parse(store.get(KEYS.xml) || "null"); } catch (e) {}
    try { target = JSON.parse(store.get(KEYS.xmlTarget) || "null"); } catch (e) {}
    try { rules = JSON.parse(store.get(KEYS.modeRules) || "[]") || []; } catch (e) {}
    let start = null, stop = null;
    try { start = JSON.parse(store.get(KEYS.startTarget) || "null"); } catch (e) {}
    try { stop = JSON.parse(store.get(KEYS.stopTarget) || "null"); } catch (e) {}
    return { xml, target, rules, start, stop };
  }

  /* Start / Stop: whole numbers from 0 to 599. Returns an error text, or "" when valid. */
  const RANGE_MIN = 0, RANGE_MAX = 599;
  function rangeError(name, v) {
    const t = String(v ?? "").trim();
    if (t === "") return name + " is empty.";
    if (!/^\d+$/.test(t)) return name + " must be a whole number from " + RANGE_MIN + " to " + RANGE_MAX + ".";
    const n = Number(t);
    if (n < RANGE_MIN || n > RANGE_MAX) return name + " must be between " + RANGE_MIN + " and " + RANGE_MAX + ".";
    return "";
  }

  /* XML edits for a Transmitter mode ("table" | "fixed"). */
  function modeEdits(rules, mode) {
    if (mode !== "table" && mode !== "fixed") return [];
    return (rules || []).map(r => ({ target: r.target, value: r[mode] ?? "" }));
  }

  /* ---------- Direct file access (Chrome / Edge): remember the chosen XML file ---------- */
  /* In the desktop app (Electron) window.desktop gives direct file access and program restart. */
  const desktop = global.desktop || null;
  const isDesktop = !!desktop;
  const canPickFile = isDesktop || typeof window.showOpenFilePicker === "function";

  /* A "handle" is either a browser FileSystemFileHandle or, in the desktop app, { kind: "desktop", path, name }. */
  const isDesktopHandle = (h) => !!(h && h.kind === "desktop");
  async function fileFromHandle(handle) {
    if (isDesktopHandle(handle)) return new File([await desktop.readFile(handle.path)], handle.name);
    return handle.getFile();
  }

  function idb() {
    return new Promise((res, rej) => {
      const r = indexedDB.open("idFinder", 1);
      r.onupgradeneeded = () => r.result.createObjectStore("kv");
      r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
    });
  }
  async function idbGet(k) {
    try {
      const db = await idb();
      return await new Promise((res, rej) => { const q = db.transaction("kv").objectStore("kv").get(k); q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error); });
    } catch (e) { return undefined; }
  }
  async function idbSet(k, v) {
    const db = await idb();
    return new Promise((res, rej) => { const t = db.transaction("kv", "readwrite"); v === undefined ? t.objectStore("kv").delete(k) : t.objectStore("kv").put(v, k); t.oncomplete = () => res(); t.onerror = () => rej(t.error); });
  }

  async function pickXmlHandle() {
    if (isDesktop) {
      const r = await desktop.pickXml();
      if (!r) { const e = new Error("cancelled"); e.name = "AbortError"; throw e; }
      return { kind: "desktop", path: r.path, name: r.name };
    }
    const [h] = await window.showOpenFilePicker({ multiple: false,
      types: [{ description: "XML file", accept: { "application/xml": [".xml"], "text/xml": [".xml"] } }] });
    return h;
  }

  async function ensureWritePermission(handle) {
    if (isDesktopHandle(handle)) return true;
    const opts = { mode: "readwrite" };
    if (handle.queryPermission && (await handle.queryPermission(opts)) === "granted") return true;
    if (handle.requestPermission && (await handle.requestPermission(opts)) === "granted") return true;
    return false;
  }

  /* Read the real file now, change only the chosen place, save it back to the same file.
     If another program has the file open/locked, retry for a few seconds before giving up. */
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const LOCK_RETRIES = 6, LOCK_WAIT_MS = 700;

  function lockedError(handle, e) {
    const err = new Error(handle.name + " is open in another program and could not be saved (" + (e && (e.name || e.message)) +
      "). Close the file there (or wait a moment) and press \"Save to XML again\".");
    err.locked = true;
    return err;
  }

  /* edits: [{ target, value }] – all written in one save. */
  async function writeIntoXmlFile(handle, edits, onRetry) {
    if (!(await ensureWritePermission(handle))) throw new Error("Permission to edit " + handle.name + " was not given.");
    let lastErr = null;
    for (let attempt = 1; attempt <= LOCK_RETRIES; attempt++) {
      let w = null;
      try {
        const text = await readXmlFile(await fileFromHandle(handle));
        const out = applyEditsToXml(text, edits);              // XML errors are thrown right away (no retry)
        try {
          if (isDesktopHandle(handle)) {
            const r = await desktop.writeFile(handle.path, out);
            if (!r || !r.ok) { const e = new Error((r && r.message) || "write failed"); e.name = "NoModificationAllowedError"; throw e; }
          } else {
            w = await handle.createWritable();
            await w.write(out); await w.close(); w = null;
          }
        } catch (e) { lastErr = e; throw e; }
        store.set(KEYS.xml, JSON.stringify({ name: handle.name, text: out }));
        return out;
      } catch (e) {
        if (w) { try { await w.abort(); } catch (x) {} }
        const fileProblem = e === lastErr || ["NotReadableError", "NoModificationAllowedError", "InvalidStateError", "NotAllowedError", "AbortError"].includes(e.name);
        if (!fileProblem) throw e;
        lastErr = e;
        if (attempt < LOCK_RETRIES) { if (onRetry) onRetry(attempt, LOCK_RETRIES); await sleep(LOCK_WAIT_MS); }
      }
    }
    throw lockedError(handle, lastErr);
  }

  /* ---------- External program restart (desktop app only) ---------- */
  function loadProgram() {
    try { return JSON.parse(store.get(KEYS.program) || "null") || { path: "", args: "", auto: true }; }
    catch (e) { return { path: "", args: "", auto: true }; }
  }
  function saveProgram(p) { store.set(KEYS.program, JSON.stringify(p)); }
  /* Called after every successful save to the XML. Returns a short status text ("" when nothing to do). */
  async function restartAfterSave() {
    if (!isDesktop) return "";
    const p = loadProgram();
    if (!p.auto || !p.path) return "";
    try {
      const r = await desktop.restartProgram(p.path, p.args || "");
      return r && r.ok ? "↻ " + r.name + " restarted" : "⚠ Could not restart the program: " + ((r && r.message) || "unknown error");
    } catch (e) { return "⚠ Could not restart the program: " + e.message; }
  }

  global.IdFinder = { KEYS, store, $, setMsg, compileFormula, toNum, fmt, colLetter,
                      fileToRaw, buildTable, guessIdCol, saveRaw, clearData, loadSavedRaw,
                      loadConfig, findRow, previousRow, renderRow,
                      readXmlFile, parseXml, pathOf, resolveTarget, describeTarget, currentValue, applyToXml, applyEditsToXml, modeEdits, rangeError, RANGE_MIN, RANGE_MAX, loadXmlConfig,
                      canPickFile, idbGet, idbSet, pickXmlHandle, ensureWritePermission, writeIntoXmlFile,
                      desktop, isDesktop, fileFromHandle, loadProgram, saveProgram, restartAfterSave };
})(window);
