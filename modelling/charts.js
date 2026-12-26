"use strict";
/* Small chart helpers, shared by the modelling guide and the energy page. */
const $ = id => document.getElementById(id);
const sum = a => a.reduce((x, y) => x + y, 0);
const mean = a => sum(a) / a.length;
const range = n => Array.from({ length: n }, (_, i) => i);
const fmt = (v, digits = 0) => v.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const signed = (v, digits = 0) => (Number(v.toFixed(digits)) > 0 ? "+" : Number(v.toFixed(digits)) < 0 ? "−" : "") + fmt(Math.abs(v), digits);
const date = (t, o = { day: "numeric", month: "long", year: "numeric" }) => new Date(t).toLocaleDateString("en-GB", { ...o, timeZone: "UTC" });
const plural = (n, one, many = one + "s") => `${fmt(n)} ${n === 1 ? one : many}`;

/* ---- drawing ---- */
function svgEl(tag, attrs, parent, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== undefined) e.textContent = text;
  if (parent) parent.append(e);
  return e;
}
function htmlEl(tag, cls, parent, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  if (parent) parent.append(e);
  return e;
}
/* An empty chart with axes. x and y are [min, max]; the y axis ends on round numbers. */
function chart(host, label, xs, ys, { left = 44, ticks = 5, digits, xTicks = [], bottom = 24, exact = false } = {}) {
  host.replaceChildren();
  const w = host.clientWidth, h = host.clientHeight;
  const svg = svgEl("svg", { viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": label }, host);
  const f = { host, svg, w, h, left, right: w - 14, top: 14, bottom: h - bottom };
  const raw = (ys[1] - ys[0]) / ticks, p = 10 ** Math.floor(Math.log10(raw));
  const step = p * [1, 2, 5, 10].find(m => m * p >= raw * 0.999);
  const start = exact ? Math.ceil(ys[0] / step) * step : Math.floor(ys[0] / step + 1e-9) * step, end = exact ? Math.floor(ys[1] / step) * step : Math.ceil(ys[1] / step - 1e-9) * step;
  const [lo, hi] = exact ? ys : [start, end];
  f.x = v => f.left + (v - xs[0]) / (xs[1] - xs[0]) * (f.right - f.left);
  f.y = v => f.bottom - (v - lo) / (hi - lo) * (f.bottom - f.top);
  f.back = svgEl("g", {}, svg);
  range(Math.round((end - start) / step) + 1).forEach(i => {
    const v = start + i * step;
    svgEl("line", { x1: f.left, x2: f.right, y1: f.y(v), y2: f.y(v), stroke: i || exact ? "var(--grid)" : "var(--axis)" }, svg);
    svgEl("text", { x: f.left - 8, y: f.y(v) + 4, "text-anchor": "end" }, svg, fmt(v, digits ?? Math.max(0, -Math.floor(Math.log10(step) + 1e-9))));
  });
  for (const [v, text] of xTicks) svgEl("text", { x: f.x(v), y: f.bottom + 17, "text-anchor": f.x(v) > f.right - 20 ? "end" : "middle" }, svg, text);
  f.tip = htmlEl("div", "tip", host);
  f.tip.hidden = true;
  return f;
}
const path = (f, points, color, weight = 2) => svgEl("path", { d: "M" + points.map(([x, y]) => `${f.x(x).toFixed(1)},${f.y(y).toFixed(1)}`).join("L"), fill: "none", stroke: color, "stroke-width": weight, "stroke-linejoin": "round" }, f.svg);
/* Each value fills its whole period. */
const steps = (f, points, color, weight = 2) => path(f, points.flatMap(([x, y]) => [[x, y], [x + 1, y]]), color, weight);
function band(f, points) {
  const up = points.flatMap(([x, , hi]) => [[x, hi], [x + 1, hi]]), down = points.flatMap(([x, lo]) => [[x, lo], [x + 1, lo]]).reverse();
  svgEl("path", { d: "M" + [...up, ...down].map(([x, y]) => `${f.x(x).toFixed(1)},${f.y(y).toFixed(1)}`).join("L") + "Z", fill: "var(--forecast-band)" }, f.svg);
}
/* rows: [value, label] */
function showTip(f, x, title, rows) {
  f.tip.replaceChildren();
  htmlEl("div", "muted", f.tip, title);
  for (const [value, name] of rows) {
    const row = htmlEl("div", "", f.tip);
    htmlEl("strong", "", row, value);
    htmlEl("span", "muted", row, name);
  }
  f.tip.hidden = false;
  const tw = f.tip.offsetWidth, left = x + 12 + tw > f.w ? x - 12 - tw : x + 12;
  f.tip.style.left = Math.max(0, Math.min(left, f.w - tw)) + "px";
}
/* Show the values of period 0 to n - 1 under the pointer, or with the arrow keys. */
function hover(f, first, n, rows, wide = 1) {
  const mark = svgEl("line", { y1: f.top, y2: f.bottom, stroke: "var(--ink-2)", "stroke-width": 1, visibility: "hidden" }, f.svg);
  let i = 0;
  const show = k => {
    i = Math.max(0, Math.min(n - 1, k));
    const x = f.x(first + i * wide + (wide === 1 ? 0.5 : 0)), [title, list] = rows(i);
    mark.setAttribute("x1", x); mark.setAttribute("x2", x); mark.setAttribute("visibility", "visible");
    showTip(f, x, title, list);
  };
  const hide = () => { mark.setAttribute("visibility", "hidden"); f.tip.hidden = true; };
  const unit = (f.x(first + wide) - f.x(first));
  const at = e => { const x = e.clientX - f.svg.getBoundingClientRect().left - f.x(first); show(wide === 1 ? Math.floor(x / unit) : Math.round(x / unit)); };
  f.svg.setAttribute("tabindex", 0);
  f.svg.addEventListener("pointermove", at);
  f.svg.addEventListener("pointerdown", at);
  f.svg.addEventListener("pointerleave", hide);
  f.svg.addEventListener("blur", hide);
  f.svg.addEventListener("focus", () => { if (f.svg.matches(":focus-visible")) show(i); });
  f.svg.addEventListener("keydown", e => {
    const to = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: n - 1 }[e.key];
    if (to !== undefined) { e.preventDefault(); show(to); }
  });
}
function table(host, head, rows) {
  host.replaceChildren();
  const hr = htmlEl("tr", "", htmlEl("thead", "", host)), body = htmlEl("tbody", "", host);
  head.forEach(h => { htmlEl("th", "", hr, h).scope = "col"; });
  rows.forEach(r => {
    const tr = htmlEl("tr", "", body);
    r.forEach(c => { const td = htmlEl("td", "", tr); if (c instanceof Node) td.append(c); else td.textContent = c; });
  });
}
function check(id, passed, text) {
  const p = $(id);
  p.classList.toggle("failed", !passed);
  p.replaceChildren(htmlEl("strong", "", null, passed ? "Check passed. " : "Check failed. "), text);
}
function options(select, pairs, chosen) {
  select.replaceChildren(...pairs.map(([value, text]) => { const o = htmlEl("option", "", null, text); o.value = value; return o; }));
  if (chosen !== undefined) select.value = chosen;
}
const redraws = [];
/* Draw now, whenever an input changes, and when the page gets a new width. */
function live(inputs, draw) {
  inputs.forEach(i => i.addEventListener("input", draw));
  redraws.push(draw);
  draw();
}
