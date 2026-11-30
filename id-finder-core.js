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

  /* ---------- Plot ---------- */
  function drawRow(svg, tableEl, table, rIdx, idc) {
    const row = table.rows[rIdx];
    const pts = [];
    table.headers.forEach((h, i) => {
      if (i === idc) return;
      const v = toNum(row[i]);
      if (isFinite(v)) pts.push({ label: h, v });
    });

    tableEl.innerHTML = "";
    const trh = document.createElement("tr"), trd = document.createElement("tr");
    table.headers.forEach((h, i) => {
      const th = document.createElement("th"); th.textContent = h; trh.appendChild(th);
      const td = document.createElement("td"); td.textContent = row[i] ?? ""; trd.appendChild(td);
    });
    tableEl.appendChild(trh); tableEl.appendChild(trd);

    const NS = "http://www.w3.org/2000/svg";
    svg.innerHTML = "";
    const el = (name, attrs, text) => {
      const n = document.createElementNS(NS, name);
      for (const k in attrs) n.setAttribute(k, attrs[k]);
      if (text != null) n.textContent = text;
      svg.appendChild(n); return n;
    };
    const W = 900, H = 420, L = 70, R = 20, T = 30, B = 70;
    const css = getComputedStyle(document.documentElement);
    const cText = css.getPropertyValue("--muted").trim(), cGrid = css.getPropertyValue("--grid").trim(),
          cLine = css.getPropertyValue("--line").trim(), cMain = css.getPropertyValue("--text").trim();

    el("text", { x: W / 2, y: 18, "text-anchor": "middle", fill: cMain, "font-size": 15, "font-weight": 700 },
      "שורה " + (rIdx + 2) + " (ID = " + row[idc] + ")");

    if (!pts.length) {
      el("text", { x: W / 2, y: H / 2, "text-anchor": "middle", fill: cText, "font-size": 14 }, "אין ערכים מספריים בשורה זו");
      return;
    }
    let lo = Math.min(...pts.map(p => p.v)), hi = Math.max(...pts.map(p => p.v));
    if (lo === hi) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    const x = (i) => pts.length === 1 ? (L + (W - L - R) / 2) : L + i * (W - L - R) / (pts.length - 1);
    const y = (v) => T + (hi - v) * (H - T - B) / (hi - lo);

    for (let k = 0; k <= 6; k++) {
      const v = lo + (hi - lo) * k / 6, yy = y(v);
      el("line", { x1: L, x2: W - R, y1: yy, y2: yy, stroke: cGrid, "stroke-width": 1 });
      el("text", { x: L - 8, y: yy + 4, "text-anchor": "end", fill: cText, "font-size": 11 }, +v.toPrecision(4));
    }
    const step = Math.max(1, Math.ceil(pts.length / 20));
    pts.forEach((p, i) => {
      if (i % step) return;
      const xx = x(i), yy = H - B + 14;
      el("text", { x: xx, y: yy, "text-anchor": "end", fill: cText, "font-size": 11,
        transform: "rotate(-40 " + xx + " " + yy + ")" }, p.label.length > 14 ? p.label.slice(0, 13) + "…" : p.label);
    });
    el("polyline", { points: pts.map((p, i) => x(i) + "," + y(p.v)).join(" "), fill: "none",
      stroke: cLine, "stroke-width": 2, "stroke-linejoin": "round" });
    pts.forEach((p, i) => {
      const c = el("circle", { cx: x(i), cy: y(p.v), r: pts.length > 60 ? 2 : 4, fill: cLine });
      const tt = document.createElementNS(NS, "title"); tt.textContent = p.label + ": " + p.v; c.appendChild(tt);
    });
  }

  global.IdFinder = { KEYS, store, $, setMsg, compileFormula, parseCSV, guessIdCol,
                      toNum, fmt, loadConfig, findRow, drawRow };
})(window);
