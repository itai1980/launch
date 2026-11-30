/* Shared logic for id-finder-settings.html (admin) and id-finder.html (user). */
(function (global) {
  "use strict";
  const KEYS = {
    formula: "idFinder.formula",
    csv: "idFinder.csv",
    csvName: "idFinder.csvName",
    idCol: "idFinder.idCol",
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
    if (!s) throw new Error("הנוסחה ריקה");
    if (!/^[0-9A-Za-z_+\-*/^%().,\s]*$/.test(s)) throw new Error("תווים לא חוקיים בנוסחה");
    const words = s.match(/[A-Za-z_][A-Za-z0-9_]*/g) || [];
    for (const w of words) {
      if (w !== "F" && !MATH_NAMES.includes(w)) throw new Error("שם לא מוכר בנוסחה: " + w);
    }
    if (!/\bF\b/.test(s)) throw new Error("הנוסחה חייבת להכיל את המשתנה F");
    const js = s.replace(/\^/g, "**");
    const fn = new Function("F", "M", "const {" + MATH_NAMES.join(",") + "} = M; return (" + js + ");");
    const M = Object.assign({}, Math, { PI: Math.PI, E: Math.E });
    const f = (F) => fn(F, M);
    if (typeof f(1) !== "number") throw new Error("הנוסחה לא מחזירה מספר");
    return f;
  }

  /* ---------- CSV ---------- */
  function detectDelimiter(text) {
    const first = text.split(/\r?\n/).find(l => l.trim()) || "";
    let best = ",", n = -1;
    for (const d of [",", ";", "\t", "|"]) { const c = first.split(d).length; if (c > n) { n = c; best = d; } }
    return best;
  }

  function parseCSV(text) {
    text = String(text).replace(/^﻿/, "");
    const d = detectDelimiter(text);
    const rows = []; let row = []; let field = ""; let q = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { field += '"'; i++; } else q = false; }
        else field += c;
      } else if (c === '"') q = true;
      else if (c === d) { row.push(field); field = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(field); field = "";
        if (row.some(x => x.trim() !== "")) rows.push(row);
        row = [];
      } else field += c;
    }
    row.push(field);
    if (row.some(x => x.trim() !== "")) rows.push(row);
    if (rows.length < 2) throw new Error("הקובץ צריך לכלול שורת כותרות ולפחות שורת נתונים אחת");
    const headers = rows[0].map((h, i) => h.trim() || ("עמודה " + (i + 1)));
    return { headers, rows: rows.slice(1).map(r => r.map(x => x.trim())) };
  }

  function guessIdCol(headers) {
    const i = headers.findIndex(h => /^id$/i.test(h.trim()));
    if (i >= 0) return i;
    const j = headers.findIndex(h => /id/i.test(h));
    return j >= 0 ? j : 0;
  }

  /* ---------- Numbers ---------- */
  const toNum = (s) => {
    if (s == null) return NaN;
    const t = String(s).trim().replace(/,(?=\d{3}\b)/g, "");
    return t === "" ? NaN : Number(t);
  };
  const fmt = (x) => Number.isInteger(x) ? String(x) : String(+x.toPrecision(10));

  /* ---------- Saved config ---------- */
  function loadConfig() {
    const out = { formulaSrc: store.get(KEYS.formula), formula: null, table: null,
                  csvName: store.get(KEYS.csvName), idCol: null, errors: [] };
    if (out.formulaSrc !== null) {
      try { out.formula = compileFormula(out.formulaSrc); }
      catch (e) { out.errors.push("הנוסחה השמורה לא תקינה: " + e.message); }
    }
    const csv = store.get(KEYS.csv);
    if (csv) {
      try { out.table = parseCSV(csv); }
      catch (e) { out.errors.push("הקובץ השמור לא תקין: " + e.message); }
    }
    if (out.table) {
      let idc = parseInt(store.get(KEYS.idCol), 10);
      if (!(idc >= 0 && idc < out.table.headers.length)) idc = guessIdCol(out.table.headers);
      out.idCol = idc;
    }
    return out;
  }

  /* ---------- Lookup: ID -> row, then the row before it ---------- */
  function findRow(table, idCol, id) {
    const tol = 1e-9 * Math.max(1, Math.abs(id));
    let idx = table.rows.findIndex(r => Math.abs(toNum(r[idCol]) - id) <= tol);
    if (idx < 0) idx = table.rows.findIndex(r => (r[idCol] || "").trim() === fmt(id));
    if (idx >= 0) return { idx };
    let best = -1, bd = Infinity;
    table.rows.forEach((r, i) => { const d = Math.abs(toNum(r[idCol]) - id); if (d < bd) { bd = d; best = i; } });
    return { idx: -1, closest: best >= 0 ? table.rows[best][idCol] : null };
  }

  /* ---------- Row table ---------- */
  function renderRow(tableEl, table, rIdx) {
    const row = table.rows[rIdx];
    tableEl.innerHTML = "";
    const trh = document.createElement("tr"), trd = document.createElement("tr");
    table.headers.forEach((h, i) => {
      const th = document.createElement("th"); th.textContent = h; trh.appendChild(th);
      const td = document.createElement("td"); td.textContent = row[i] ?? ""; trd.appendChild(td);
    });
    tableEl.appendChild(trh); tableEl.appendChild(trd);
  }

  global.IdFinder = { KEYS, store, $, setMsg, compileFormula, parseCSV, guessIdCol,
                      toNum, fmt, loadConfig, findRow, renderRow };
})(window);
