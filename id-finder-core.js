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
    lastF: "idFinder.lastF"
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

  global.IdFinder = { KEYS, store, $, setMsg, compileFormula, toNum, fmt, colLetter,
                      fileToRaw, buildTable, guessIdCol, saveRaw, clearData, loadSavedRaw,
                      loadConfig, findRow, previousRow, renderRow };
})(window);
