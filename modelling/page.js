"use strict";
/* Draws the charts of the modelling page from data.json (made by prepare.R). */
const DAY = 864e5, STEPS = 14;
const $ = id => document.getElementById(id);
const sum = a => a.reduce((x, y) => x + y, 0);
const mean = a => sum(a) / a.length;
const range = n => Array.from({ length: n }, (_, i) => i);
const fmt = (v, digits = 0) => v.toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const signed = (v, digits = 0) => (Number(v.toFixed(digits)) > 0 ? "+" : Number(v.toFixed(digits)) < 0 ? "−" : "") + fmt(Math.abs(v), digits);
const date = (t, o = { day: "numeric", month: "long", year: "numeric" }) => new Date(t).toLocaleDateString("en-GB", { ...o, timeZone: "UTC" });
const plural = (n, one, many = one + "s") => `${fmt(n)} ${n === 1 ? one : many}`;
const NAMES = { naive: "Same as last week", ets: "ETS", arima: "ARIMA + calendar", gam: "GAM", lightgbm: "LightGBM", chronos: "Chronos" };
const LIVE = {
  ...NAMES, average: "Average of Chronos, GAM and LightGBM", average_temperature: "Average, with temperature",
  lightgbm_temperature: "LightGBM + temperature", gam_temperature: "GAM + temperature",
  chronos_temperature: "Chronos + temperature", transformer_temperature: "Our small network + temperature",
};
const YEARS = { validation: "the year before", test: "the test year" };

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

/* ---- scoring ---- */
const LEVELS = [0.1, 0.5, 0.9];
const pinball = (y, p, q) => Math.max(q * (y - p), (q - 1) * (y - p));
const pointScore = (y, bands) => mean(LEVELS.map((q, i) => pinball(y, bands[i], q)));
/* forecast[origin][p10 | p50 | p90][day]. Returns one row per scored day. */
function rowsOf(D, forecast, origins) {
  return origins.flatMap(o => range(STEPS).filter(h => D.origins.actual[o][h] !== null).map(h => {
    const y = D.origins.actual[o][h], b = forecast[o].map(q => q[h]);
    return { o, h, y, i: D.originDay[o] + h, score: pointScore(y, b), error: Math.abs(b[1] - y) / y * 100, off: (b[1] - y) / y * 100, inside: y >= b[0] && y <= b[2] };
  }));
}
const summary = rows => ({
  score: 100 * sum(rows.map(r => r.score)) / sum(rows.map(r => r.y)), error: mean(rows.map(r => r.error)),
  off: mean(rows.map(r => r.off)), inside: 100 * mean(rows.map(r => r.inside ? 1 : 0)),
});
const gain = (s, base) => 100 * (1 - s.score / base.score);

/* ---- 1 and 2: collect and clean ---- */
function clean(D) {
  const F = D.facts, days = D.days, first = Date.parse(days.first), n = days.gwh.length;
  check("check-ingest", F.guessed.length === 0, `${fmt(F.days)} days in a row from ${date(first)} to ${date(Date.parse(F.snapshot))}. Of ${fmt(F.hours + F.missing_hours)} hours, ${F.missing_hours} are missing.`);
  const spikes = sum(F.spikes.filter(s => Number(s.year) >= 2023).map(s => s.hours)), before = sum(F.spikes.filter(s => Number(s.year) < 2023).map(s => s.hours));
  const list = [
    `Hours outside ${fmt(F.implausible[0])} to ${fmt(F.implausible[1])} MW are dropped on arrival. Values like that are reporting errors.`,
    `Gaps of up to 6 hours are filled with a straight line: ${plural(F.bridged_hours, "hour")} so far. Filled hours never count when we score a forecast by the hour.`,
    ...F.replaced.filter(r => r.added !== null && r.added !== undefined).map(r => `${date(Date.parse(r.day))}: our hours add up to ${r.added} GWh, the official total is ${r.official}. Replaced.`),
    `${plural(F.replaced.filter(r => r.added === null || r.added === undefined).length, "day")} without complete hours: filled with the official total.`,
    `Single hours that jump by more than 15% and come straight back: ${before} before 2023, ${spikes} since. Kept, because we have nothing better, but it tells us that the source got less reliable.`,
  ];
  list.forEach(t => htmlEl("li", "", $("treatments"), t));
  check("check-clean", true, "After these repairs, every day that has an official total is within 2% of it.");
  $("check-clean").append(" Days before December 2026 have no official total in our data, so for them this check says nothing.");

  const special = i => days.type[i] === 7 || D.yearend.has(i) || D.bridge.has(i);
  const kind = i => days.type[i] === 7 ? "public holiday" : D.yearend.has(i) ? "Christmas period" : D.bridge.has(i) ? "bridge day" : days.type[i] >= 5 ? "weekend" : "working day";
  let picked = days.first && Math.round((Date.parse("2024-12-05") - first) / DAY);
  function hoursOf() {
    const key = date.key(first + picked * DAY), [that, week] = D.shapes[key];
    const all = [...that, ...week].filter(v => v !== null);
    const f = chart($("clean-hours"), `Hours of ${date(first + picked * DAY)}`, [0, Math.max(that.length, 24)], [0, Math.max(...all) / 1000], { ticks: 4, xTicks: [0, 6, 12, 18].map(h => [h, `${h}:00`]) });
    const line = (v, c) => { let part = []; const flush = () => { if (part.length) steps(f, part, c); part = []; }; v.forEach((y, x) => y === null ? flush() : part.push([x, y / 1000])); flush(); };
    line(week, "var(--grey)"); line(that, "var(--series)");
    hover(f, 0, that.length, h => [`${h}:00`, [[that[h] === null ? "missing" : fmt(that[h] / 1000, 1) + " GW", "that day"], [week[h] === null || week[h] === undefined ? "missing" : fmt(week[h] / 1000, 1) + " GW", "a week earlier"]]]);
    $("clean-day-note").textContent = `${date(first + picked * DAY, { weekday: "long" })}, ${kind(picked)}: ${fmt(days.gwh[picked])} GWh. Power in GW.`;
  }
  live([$("clean-knows"), $("clean-limit")], () => {
    const limit = Number($("clean-limit").value), z = days[$("clean-knows").value];
    $("clean-limit-value").textContent = fmt(limit, 1);
    const flagged = range(n).filter(i => Math.abs(z[i]) > limit), odd = flagged.filter(special).length;
    $("clean-result").textContent = `${plural(flagged.length, "day")} flagged. ${flagged.length ? `${odd} of them ${odd === 1 ? "is a holiday, a bridge day or part" : "are holidays, bridge days or part"} of the Christmas period: unusual, but correct.` : ""}`;
    const years = range(12).map(k => 2015 + k).filter(y => $("clean-plot").clientWidth > 500 || y % 3 === 0);
    const f = chart($("clean-plot"), "Daily consumption since 2015, flagged days marked", [0, n], [80, 260], { exact: true, xTicks: years.map(y => [(Date.UTC(y, 6, 1) - first) / DAY, y]) });
    const isFlagged = new Set(flagged);
    svgEl("path", { d: range(n).filter(i => !isFlagged.has(i)).map(i => `M${f.x(i).toFixed(1)},${f.y(days.gwh[i]).toFixed(1)}h0`).join(""), stroke: "var(--grey)", "stroke-width": 2.5, "stroke-linecap": "round", opacity: .55 }, f.svg);
    const dots = flagged.map(i => {
      const c = svgEl("circle", { cx: f.x(i), cy: f.y(days.gwh[i]), r: 4.5, fill: "var(--forecast)", stroke: "#fff" }, f.svg);
      return { i, c };
    });
    const near = e => {
      const r = f.svg.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
      const best = flagged.map(i => [Math.hypot(f.x(i) - px, f.y(days.gwh[i]) - py), i]).sort((a, b) => a[0] - b[0])[0];
      return best && best[0] < 24 ? best[1] : null;
    };
    f.svg.addEventListener("pointermove", e => {
      const i = near(e);
      f.svg.style.cursor = i !== null && D.shapes[date.key(first + i * DAY)] ? "pointer" : "";
      if (i === null) { f.tip.hidden = true; return; }
      showTip(f, f.x(i), date(first + i * DAY), [[fmt(days.gwh[i]) + " GWh", kind(i)], [fmt(Math.abs(z[i]), 1) + " ×", "the typical miss"]]);
    });
    f.svg.addEventListener("pointerleave", () => { f.tip.hidden = true; });
    const known = flagged.filter(i => D.shapes[date.key(first + i * DAY)]);
    const ring = () => dots.forEach(d => { d.c.setAttribute("stroke", d.i === picked ? "var(--ink)" : "#fff"); d.c.setAttribute("stroke-width", d.i === picked ? 2 : 1); });
    const choose = i => { picked = i; $("clean-pick").value = i; ring(); hoursOf(); };
    f.svg.addEventListener("click", e => { const i = near(e); if (known.includes(i)) choose(i); });
    $("clean-day").hidden = !known.length;
    if (!known.length) return;
    options($("clean-pick"), known.map(i => [i, date(first + i * DAY)]));
    $("clean-pick").onchange = () => choose(Number($("clean-pick").value));
    choose(known.includes(picked) ? picked : known[0]);
  });
}
date.key = t => new Date(t).toISOString().slice(0, 10);

/* ---- 3: explore ---- */
const quantile = (sorted, q) => { const k = (sorted.length - 1) * q, i = Math.floor(k); return sorted[i] + (k - i) * ((sorted[i + 1] ?? sorted[i]) - sorted[i]); };
const SEASON = m => m < 2 || m === 11 ? "winter" : m > 4 && m < 8 ? "summer" : "between";
const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function patterns(D) {
  const days = D.days, n = days.gwh.length, first = Date.parse(days.first), dates = range(n).map(i => new Date(first + i * DAY));
  const plain = range(n).filter(i => days.type[i] < 7 && !D.yearend.has(i)), season = dates.map(d => SEASON(d.getUTCMonth()));
  const middle = list => quantile(list.map(i => days.gwh[i]).sort((a, b) => a - b), .5);
  /* Size. Days that stand out even with calendar and weather are probably faulty: no records from them. */
  const sound = range(n).filter(i => Math.abs(days.z_weather[i]) <= 4), sorted = [...sound].sort((a, b) => days.gwh[a] - days.gwh[b]);
  const [low, high] = [sorted[0], sorted.at(-1)], winter = middle(range(n).filter(i => season[i] === "winter")), summer = middle(range(n).filter(i => season[i] === "summer"));
  const short = i => date(first + i * DAY, { day: "numeric", month: "short", year: "numeric" });
  [
    [`${fmt(mean(days.gwh))} GWh`, "on an average day"], [`${fmt(mean(days.gwh) / 24, 1)} GW`, "average power at any moment"],
    [`${fmt(mean(days.gwh) * 365.25 / 1000)} TWh`, "in an average year"], [`${signed(100 * (winter / summer - 1))}%`, "typical winter day against a summer day"],
    [`${fmt(days.gwh[high])} GWh`, `highest day, ${short(high)}`], [`${fmt(days.gwh[low])} GWh`, `lowest day, ${short(low)}`],
  ].forEach(([v, t]) => { const d = htmlEl("div", "", $("facts")); htmlEl("strong", "", d, v); htmlEl("span", "", d, t); });
  const skipped = n - sound.length;
  $("facts").insertAdjacentElement("afterend", htmlEl("p", "muted", null, `The records leave out ${plural(skipped, "day")} that ${skipped === 1 ? "looks" : "look"} faulty: more than 4 times the typical miss away, even when the check knows the calendar and the temperature. All numbers are from our hourly source, which runs above the official ones.`));

  live([], () => {
    const v = D.duration.map(x => x / 1000), f = chart($("duration-plot"), "Load duration curve", [0, 100], [0, Math.max(...v)], { ticks: 4, bottom: 40, xTicks: [0, 25, 50, 75, 100].map(k => [k, k + "%"]) });
    svgEl("text", { x: f.right, y: f.h - 4, "text-anchor": "end" }, f.svg, "Share of all hours since 2015");
    path(f, v.map((y, k) => [k, y]), "var(--series)");
    hover(f, 1, 99, i => [`${i + 1}% of hours`, [[fmt(v[i + 1], 1) + " GW", "or more"]]], 1.0000001);
    $("duration-result").textContent = `Half of the time the load is above ${fmt(v[50], 1)} GW. In 1% of hours it is above ${fmt(v[1], 1)} GW, and in 99% above ${fmt(v[99], 1)} GW. So more than half of the rare peak is needed around the clock.`;
  });

  const kinds = [["work", "var(--series)", "working day"], ["Sat", "#1b8a5a", "Saturday"], ["Sun", "#4a3aa7", "Sunday"]];
  live([$("day-season")], () => {
    const P = D.profile[$("day-season").value], every = Object.values(D.profile).flatMap(p => Object.values(p).flat()).map(v => v / 1000);
    const f = chart($("day-plot"), "Typical load by hour of the day", [0, 24], [Math.min(...every), Math.max(...every)], { xTicks: [0, 6, 12, 18, 24].map(h => [h, `${h}:00`]) });
    kinds.forEach(([k, c]) => steps(f, P[k].map((v, h) => [h, v / 1000]), c));
    hover(f, 0, 24, h => [`${h}:00 to ${h + 1}:00`, kinds.map(([k, , name]) => [fmt(P[k][h] / 1000, 1) + " GW", name])]);
    const top = P.work.indexOf(Math.max(...P.work)), bottom = P.work.indexOf(Math.min(...P.work));
    $("day-result").textContent = `On a working day the load is highest from ${top}:00 to ${top + 1}:00 (${fmt(P.work[top] / 1000, 1)} GW) and lowest from ${bottom}:00 to ${bottom + 1}:00 (${fmt(P.work[bottom] / 1000, 1)} GW), a difference of ${fmt(100 * (P.work[top] / P.work[bottom] - 1))}%.`;
  });

  live([$("week-season")], () => {
    const s = $("week-season").value, f = chart($("week-plot"), "Daily consumption by weekday", [0, 7], [130, 240], { exact: true, xTicks: WEEK.map((d, k) => [k + .5, d]) });
    const stats = WEEK.map((_, k) => { const v = plain.filter(i => days.type[i] === k && (s === "all" || season[i] === s)).map(i => days.gwh[i]).sort((a, b) => a - b); return [.05, .25, .5, .75, .95].map(q => quantile(v, q)); });
    const w = Math.min(56, (f.x(1) - f.x(0)) * .6);
    stats.forEach((q, k) => {
      const x = f.x(k + .5);
      svgEl("line", { x1: x, x2: x, y1: f.y(q[0]), y2: f.y(q[4]), stroke: "var(--series)", "stroke-width": 1.5 }, f.svg);
      svgEl("rect", { x: x - w / 2, width: w, y: f.y(q[3]), height: f.y(q[1]) - f.y(q[3]), rx: 3, fill: "#d6e6fa", stroke: "var(--series)" }, f.svg);
      svgEl("line", { x1: x - w / 2, x2: x + w / 2, y1: f.y(q[2]), y2: f.y(q[2]), stroke: "var(--series)", "stroke-width": 3 }, f.svg);
    });
    hover(f, 0, 7, k => [date(Date.UTC(2024, 0, 1 + k), { weekday: "long" }), [[fmt(stats[k][2]) + " GWh", "middle day"], [`${fmt(stats[k][1])} to ${fmt(stats[k][3])}`, "half of all days"], [`${fmt(stats[k][0])} to ${fmt(stats[k][4])}`, "90% of all days"]]]);
    const work = mean(stats.slice(0, 5).map(q => q[2])), off = k => fmt(100 * (1 - stats[k][2] / work));
    $("week-result").textContent = `Tuesday to Thursday are almost the same. A typical Saturday is ${off(5)}% below the working days, a Sunday ${off(6)}%. On a typical Tuesday, half of all days lie within ${fmt(stats[1][3] - stats[1][1])} GWh.`;
  });

  const years = [...new Set(dates.map(d => d.getUTCFullYear()))], smooth = days.gwh.map((_, i) => i < 3 || i > n - 4 ? null : mean(days.gwh.slice(i - 3, i + 4)));
  const lines = Object.fromEntries(years.map(y => [y, Array(365).fill(null)]));
  dates.forEach((d, i) => { const y = d.getUTCFullYear(), k = Math.round((Date.UTC(2023, d.getUTCMonth(), d.getUTCDate()) - Date.UTC(2023, 0, 1)) / DAY); if (!(d.getUTCMonth() === 1 && d.getUTCDate() === 29)) lines[y][k] = smooth[i]; });
  options($("year-pick"), [...years].reverse().map(y => [y, y]));
  live([$("year-pick")], () => {
    const y = Number($("year-pick").value), f = chart($("year-plot"), `Daily consumption in ${y} against other years`, [0, 365], [130, 245], { exact: true, xTicks: MONTHS.map((m, k) => [(Date.UTC(2023, k, 15) - Date.UTC(2023, 0, 1)) / DAY, m]).filter((_, k) => $("year-plot").clientWidth > 500 || k % 2 === 0) });
    const per = range(365).map(k => years.map(o => lines[o][k]).filter(v => v !== null).sort((a, b) => a - b)), rest = range(365).map(k => years.filter(o => o !== y).map(o => lines[o][k]).filter(v => v !== null));
    svgEl("path", { d: "M" + [...rest.map((v, k) => [k + .5, Math.max(...v)]), ...rest.map((v, k) => [k + .5, Math.min(...v)]).reverse()].map(([a, b]) => `${f.x(a).toFixed(1)},${f.y(b).toFixed(1)}`).join("L") + "Z", fill: "#ececea" }, f.back);
    path(f, per.map((v, k) => [k + .5, quantile(v, .5)]), "var(--grey)", 1.5);
    path(f, lines[y].map((v, k) => [k + .5, v]).filter(p => p[1] !== null), "var(--series)");
    $("year-name").textContent = y;
    hover(f, 0, 365, k => [date(Date.UTC(2023, 0, 1 + k), { day: "numeric", month: "long" }), [[lines[y][k] === null ? "no data" : fmt(lines[y][k]) + " GWh", String(y)], [fmt(quantile(per[k], .5)) + " GWh", "middle of all years"]]]);
    const mid = per.map(v => quantile(v, .5)), month = k => MONTHS_LONG[new Date(Date.UTC(2023, 0, 1 + k)).getUTCMonth()], hi = mid.indexOf(Math.max(...mid)), lo = mid.indexOf(Math.min(...mid));
    const above = lines[y].filter((v, k) => v !== null && v > mid[k]).length, known = lines[y].filter(v => v !== null).length;
    $("year-result").textContent = `In a typical year consumption peaks in ${month(hi)} (${fmt(mid[hi])} GWh) and is lowest in ${month(lo)} (${fmt(mid[lo])} GWh). ${y} was above the middle of all years on ${fmt(100 * above / known)}% of days.`;
  });

  live([], () => {
    const last = date(Date.parse(D.facts.snapshot), { day: "numeric", month: "long" });
    const v = years.map(y => mean(range(n).filter(i => dates[i].getUTCFullYear() === y).map(i => days.gwh[i]))), t = years.map(y => mean(range(n).filter(i => dates[i].getUTCFullYear() === y).map(i => days.celsius[i])));
    const f = chart($("trend-plot"), "Average consumption per day by year", [0, years.length], [0, Math.max(...v)], { ticks: 4, xTicks: years.map((y, k) => [k + .5, $("trend-plot").clientWidth > 500 ? y : "’" + String(y).slice(2)]) });
    const w = (f.x(1) - f.x(0)) * .65;
    v.forEach((a, k) => svgEl("rect", { x: f.x(k + .5) - w / 2, width: w, y: f.y(a), height: f.y(0) - f.y(a), rx: 2, fill: "var(--series)" }, f.svg));
    hover(f, 0, years.length, k => [String(years[k]), [[fmt(v[k]) + " GWh", "per day"], [fmt(t[k], 1) + " °C", "average temperature"]]]);
    const lo = v.indexOf(Math.min(...v)), hi = v.indexOf(Math.max(...v));
    $("trend-result").textContent = `The lowest year is ${years[lo]} with ${fmt(v[lo])} GWh per day, the highest ${years[hi]} with ${fmt(v[hi])}. ${years.at(-1)} runs to ${last}.`;
  });
}
const MONTHS_LONG = range(12).map(k => new Date(Date.UTC(2023, k, 1)).toLocaleDateString("en-GB", { month: "long", timeZone: "UTC" }));
function explore(D) {
  const days = D.days, F = D.facts, n = days.gwh.length;
  const groups = {
    work: ["working days", i => days.type[i] < 5 && !D.bridge.has(i) && !D.yearend.has(i)],
    weekend: ["weekend days", i => days.type[i] === 5 || days.type[i] === 6],
    holiday: ["public holidays", i => days.type[i] === 7], yearend: ["days", i => D.yearend.has(i)], bridge: ["bridge days", i => D.bridge.has(i)],
  };
  const work = range(n).filter(groups.work[1]);
  live([$("explore-group")], () => {
    const [name, belongs] = groups[$("explore-group").value], chosen = range(n).filter(belongs);
    const f = chart($("explore-plot"), "Consumption by temperature", [-12, 30], [80, 260], { exact: true, bottom: 40, xTicks: [-10, 0, 10, 20, 30].map(v => [v, v]) });
    svgEl("text", { x: f.right, y: f.h - 4, "text-anchor": "end" }, f.svg, "Average temperature of the day, °C");
    const dots = (list, color, opacity, size) => svgEl("path", { d: list.map(i => `M${f.x(days.celsius[i]).toFixed(1)},${f.y(days.gwh[i]).toFixed(1)}h0`).join(""), stroke: color, "stroke-width": size, "stroke-linecap": "round", opacity }, f.svg);
    dots(range(n).filter(i => !belongs(i)), "var(--grey)", .25, 3);
    dots(chosen, "var(--series)", chosen.length > 1000 ? .3 : .75, chosen.length > 1000 ? 3 : 5);
    const line = range(14).map(k => -12 + 3 * k).map(lo => [lo + 1.5, chosen.filter(i => days.celsius[i] >= lo && days.celsius[i] < lo + 3)]).filter(([, l]) => l.length >= 5).map(([x, l]) => [x, mean(l.map(i => days.gwh[i]))]);
    if (line.length > 1) { path(f, line, "#fff", 6); path(f, line, "var(--ink)", 2.5); }
    /* Compare with working days of the same temperature, so that cold days do not mislead. */
    const alike = chosen.map(i => { const l = work.filter(j => Math.abs(days.celsius[j] - days.celsius[i]) < 1); return l.length ? days.gwh[i] / mean(l.map(j => days.gwh[j])) : null; }).filter(v => v !== null);
    $("explore-result").textContent = `${fmt(chosen.length)} ${name}, on average ${fmt(mean(chosen.map(i => days.gwh[i])))} GWh.` + ($("explore-group").value === "work" ? "" : ` That is ${signed(100 * (mean(alike) - 1))}% compared with working days of the same temperature.`);
  });
  $("explore-effects").textContent = `With everything else equal, a Saturday is ${fmt(-F.weekend[0])}% below a Monday, a Sunday ${fmt(-F.weekend[1])}%, a public holiday ${fmt(-F.holiday)}% and a bridge day ${fmt(-F.bridge)}%. In the cold, one degree less means about ${fmt(-F.cold)}% more. On hot days, one degree more means about ${fmt(F.hot)}% more. The season alone explains ${F.explained[0]}% of the ups and downs. With the calendar it is ${F.explained[1]}%, with temperature ${F.explained[2]}%.`;
  live([$("memory-kind")], () => {
    const m = D.memory[$("memory-kind").value];
    const f = chart($("memory-plot"), "Similarity of a day to the days before", [0.5, 28.5], [0, 1], { bottom: 40, digits: 1, xTicks: [1, 7, 14, 21, 28].map(v => [v, v]) });
    svgEl("text", { x: f.right, y: f.h - 4, "text-anchor": "end" }, f.svg, "Days earlier");
    const w = Math.min(16, (f.x(2) - f.x(1)) - 2);
    m.forEach((v, k) => svgEl("rect", { x: f.x(k + 1) - w / 2, width: w, y: f.y(Math.max(v, 0)), height: Math.max(0, f.y(0) - f.y(Math.max(v, 0))), rx: 2, fill: (k + 1) % 7 ? "var(--grey)" : "var(--series)" }, f.svg));
    hover(f, 0.5, 28, k => [plural(k + 1, "day") + " earlier", [[fmt(m[k], 2), "similarity"]]]);
    $("memory-result").textContent = `Yesterday: ${fmt(m[0], 2)}. Same weekday last week: ${fmt(m[6], 2)}. Same weekday four weeks ago: ${fmt(m[27], 2)}.`;
  });
  const right = F.cold < 0 && F.hot > 0 && F.holiday < 0 && F.bridge < 0 && F.weekend.every(v => v < 0);
  check("check-explore", right, "Cold and heat raise consumption. Weekends, holidays and bridge days lower it. An effect in the wrong direction would be a sign of a mistake in the data or the model.");
}

/* ---- the cantons ---- */
const CANTON = { ZH: "Zurich", BE: "Bern", LU: "Lucerne", UR: "Uri", SZ: "Schwyz", OW: "Obwalden", NW: "Nidwalden", GL: "Glarus", ZG: "Zug", FR: "Fribourg", SO: "Solothurn", BS: "Basel-Stadt", BL: "Basel-Landschaft", SH: "Schaffhausen", AR: "Appenzell Ausserrhoden", AI: "Appenzell Innerrhoden", SG: "St. Gallen", GR: "Graubünden", AG: "Aargau", TG: "Thurgau", TI: "Ticino", VD: "Vaud", VS: "Valais", NE: "Neuchâtel", GE: "Geneva", JU: "Jura" };
/* Correlation of two lists */
const link = (a, b) => { const p = mean(a), q = mean(b); return sum(a.map((v, i) => (v - p) * (b[i] - q))) / Math.sqrt(sum(a.map(v => (v - p) ** 2)) * sum(b.map(v => (v - q) ** 2))); };
function cantons(C) {
  const areas = C.areas.map(a => {
    const names = a.id.split("+").map(c => CANTON[c]);
    return { ...a, name: names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names.at(-1) : names[0], per: a.gwh * 1e6 / a.residents, density: a.residents / a.km2, factory: 100 * a.industry / a.residents, hungry: 100 * a.heavy / a.residents, daily: a.gwh / 365, change: 100 * (a.gwh / 365 / a.before - 1) };
  });
  const find = id => areas.find(a => a.id === id), all = areas.map(a => a.per);
  const total = { residents: sum(areas.map(a => a.residents)), gwh: sum(areas.map(a => a.gwh)) };
  /* limits: where one colour ends and the next begins */
  const M = {
    per: { name: "Consumption per resident", unit: "kWh a year", limits: [5000, 6000, 7000, 10000], digits: 0 },
    daily: { name: "Total consumption", unit: "GWh a day", limits: [3, 6, 10, 20], digits: 1 },
    density: { name: "Population density", unit: "residents per km²", limits: [100, 200, 300, 500], digits: 0 },
    factory: { name: "Jobs in industry", unit: "per 100 residents", limits: [5, 7, 8, 10], digits: 1 },
    hungry: { name: "Jobs in energy-intensive industry", unit: "per 100 residents", limits: [0.4, 0.6, 0.8, 1], digits: 2 },
    change: { name: `Change in consumption, 2015 to ${C.year}`, unit: "%", limits: [-10, -4, 4, 10], digits: 0, colors: ["#d4581a", "#f6b795", "#e8e8e5", "#a9cbf3", "#1c65b8"] },
  };
  const BLUES = ["#dceafb", "#a9cbf3", "#6ba4e8", "#2f77cc", "#134a8a"];
  const show = (k, v) => k === "change" ? signed(v) + "%" : `${fmt(v, M[k].digits)} ${M[k].unit}`;
  const color = (k, v) => (M[k].colors ?? BLUES)[M[k].limits.filter(l => v >= l).length];
  options($("map-measure"), Object.entries(M).map(([k, m]) => [k, m.name]));
  options($("map-area"), [...areas].sort((a, b) => a.name.localeCompare(b.name)).map(a => [a.id, a.name]), "GL");
  options($("relation-measure"), ["density", "factory", "hungry"].map(k => [k, M[k].name.toLowerCase()]));

  const svg = svgEl("svg", { viewBox: `-4 -4 ${C.size[0] + 8} ${C.size[1] + 8}`, role: "group", "aria-label": "Map of Switzerland with 18 areas" }, $("canton-map"));
  const tip = htmlEl("div", "tip", $("canton-map")); tip.hidden = true;
  const shapes = Object.fromEntries(areas.map(a => [a.id, svgEl("path", { d: a.path, tabindex: 0, role: "button", "fill-rule": "evenodd" }, svg)]));
  const choose = id => { $("map-area").value = id; $("map-area").dispatchEvent(new Event("input")); };
  areas.forEach(a => {
    const p = shapes[a.id];
    p.addEventListener("click", () => choose(a.id));
    p.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(a.id); } });
    p.addEventListener("pointermove", e => {
      const box = $("canton-map").getBoundingClientRect();
      showTip({ tip, w: box.width }, e.clientX - box.left, a.name, [[show($("map-measure").value, a[$("map-measure").value]), ""]]);
      tip.style.top = Math.max(0, e.clientY - box.top - 64) + "px";
    });
    p.addEventListener("pointerleave", () => { tip.hidden = true; });
  });
  live([$("map-measure"), $("map-area")], () => {
    const k = $("map-measure").value, m = M[k], chosen = find($("map-area").value), L = m.limits, unit = v => fmt(v, v % 1 ? 1 : 0).replace("-", "−");
    $("map-legend").replaceChildren(...range(5).map(i => {
      const s = htmlEl("span"), key = htmlEl("i", "key fill", s);
      key.style.background = (m.colors ?? BLUES)[i];
      s.append(i === 0 ? `below ${unit(L[0])}` : i === 4 ? `${unit(L[3])} or more` : `${unit(L[i - 1])} to ${unit(L[i])}`);
      return s;
    }), htmlEl("span", "", null, m.unit));
    areas.forEach(a => {
      shapes[a.id].setAttribute("fill", color(k, a[k]));
      shapes[a.id].setAttribute("aria-label", `${a.name}: ${show(k, a[k])}`);
      shapes[a.id].classList.toggle("chosen", a === chosen);
    });
    svg.append(shapes[chosen.id]); /* its outline on top */
    const place = [...areas].sort((a, b) => b[k] - a[k]).indexOf(chosen) + 1;
    $("map-result").replaceChildren(htmlEl("strong", "", null, `${chosen.name}: ${show(k, chosen[k])}. `), `Place ${place} of 18. ${fmt(chosen.residents)} residents use ${fmt(chosen.gwh)} GWh a year, ${fmt(100 * chosen.gwh / total.gwh, 1)}% of the country with ${fmt(100 * chosen.residents / total.residents, 1)}% of its people.`);
    $("history-title").textContent = `${chosen.name}, GWh per day by month`;
    const start = Number(C.first_month.slice(0, 4)), v = chosen.months, years = range(12).filter(i => i * 12 < v.length && ($("history-plot").clientWidth > 500 || i % 3 === 0));
    const f = chart($("history-plot"), `Consumption of ${chosen.name} by month`, [0, v.length], [0, Math.max(...v)], { ticks: 4, xTicks: years.map(i => [i * 12 + 6, start + i]) });
    steps(f, v.map((y, i) => [i, y]), "var(--series)");
    hover(f, 0, v.length, i => [date(Date.UTC(start, i, 1), { month: "long", year: "numeric" }), [[fmt(v[i], 1) + " GWh", "per day"]]]);
  });
  const TOP = 14000;
  live([$("relation-measure"), $("map-area")], () => {
    const k = $("relation-measure").value, log = k === "density", at = a => log ? Math.log10(a[k]) : a[k], x = areas.map(at), chosen = $("map-area").value;
    const ends = log ? [Math.log10(20), 3.02] : [0, Math.max(...x) * 1.06];
    const f = chart($("relation-plot"), `Consumption per resident against ${M[k].name.toLowerCase()}`, ends, [2000, TOP], { exact: true, left: 52, bottom: 40, xTicks: log ? [30, 100, 300, 1000].map(v => [Math.log10(v), fmt(v)]) : range(6).map(i => i * (k === "hungry" ? .5 : 4)).filter(v => v < ends[1]).map(v => [v, v]) });
    svgEl("text", { x: f.right, y: f.h - 4, "text-anchor": "end" }, f.svg, `${M[k].name}, ${M[k].unit}`);
    svgEl("text", { x: f.left, y: 10 }, f.svg, "kWh per resident");
    areas.forEach((a, i) => {
      const out = a.per > TOP, cx = f.x(x[i]), cy = out ? f.top + 12 : f.y(a.per), mine = a.id === chosen;
      const c = svgEl("circle", { cx, cy, r: 4 + 14 * Math.sqrt(a.residents / total.residents), fill: mine ? "var(--forecast)" : "var(--series)", "fill-opacity": .75, stroke: "#fff" }, f.svg);
      if (mine || out || a.per > 10000 || a.per < 4000) svgEl("text", { x: cx + (cx > f.w - 130 ? -14 : 14), y: cy + 4, "text-anchor": cx > f.w - 130 ? "end" : "start" }, f.svg, out ? `${a.name}: ${fmt(a.per)} ↑` : a.name.split(/,| and /)[0] + (a.id.includes("+") ? " +" : ""));
      c.addEventListener("click", () => choose(a.id));
      c.addEventListener("pointerenter", () => showTip(f, cx, a.name, [[fmt(a.per), "kWh per resident"], [show(k, a[k]), ""]]));
      c.addEventListener("pointerleave", () => { f.tip.hidden = true; });
    });
    /* The two areas with big pumped storage plants would decide the result alone. */
    const rest = areas.filter(a => !["GL", "VS"].includes(a.id)), without = rest.filter(a => a.id !== "NE"), r = link(rest.map(at), rest.map(a => a.per));
    $("relation-result").textContent = `Without Glarus and Valais, the link is ${fmt(r, 2).replace("-", "−")} (−1 or 1 is perfect, 0 is none): ${Math.abs(r) < .3 ? "practically none" : Math.abs(r) < .6 ? "moderate" : "strong"}. ${r < -.3 && k === "density" ? "Where people live closer together, each of them uses less." : ""}${k === "factory" ? `More industry, but less consumption? That comes mostly from one area: Neuchâtel has by far the most jobs in industry, about half of them make watches, which needs little power, and its consumption looks too low anyway. Without it, the link is only ${fmt(link(without.map(at), without.map(a => a.per)), 2).replace("-", "−")}.` : ""}${k === "hungry" ? "Jobs are a poor measure here: a modern paper mill or steelworks needs a lot of power, but few people." : ""} The size of a dot shows the number of residents.`;
  });
  const [gl, vs, so, bj, ne] = ["GL", "VS", "SO", "BE+JU", "NE"].map(find), year = (a, y) => mean(a.months.slice((y - Number(C.first_month.slice(0, 4))) * 12).slice(0, 12));
  [
    `Total consumption mostly shows where people live. That is why maps of totals are rarely interesting: divide by something first. Per resident, the country uses ${fmt(total.gwh * 1e6 / total.residents)} kWh a year, for everything: homes, offices, factories and trains.`,
    `Then look at what stands out, and be suspicious. In Glarus each resident seems to use ${fmt(gl.per)} kWh. The likely reason is not the people but a large pumped storage plant, Limmern, which uses power to pump water uphill. But look at the dates: it started in steps in 2016 and 2017, and the numbers jump only in autumn 2018. So something is still missing in this explanation. Valais rises in 2022, the year when another such plant, Nant de Drance, opened. Solothurn falls from ${fmt(year(so, 2021), 1)} to ${fmt(year(so, 2022), 1)} GWh a day exactly at New Year 2022, while Bern and Jura rise from ${fmt(year(bj, 2021), 1)} to ${fmt(year(bj, 2022), 1)}. That looks like a change in how the grid is divided up, not like people saving power. And ${fmt(ne.per)} kWh in Neuchâtel is so low that part of its consumption may be counted elsewhere.`,
    "These are our best guesses. We have not found a source that confirms them. In a real project, this is the moment to call the people who make the data.",
  ].forEach(t => htmlEl("p", "", $("canton-lesson"), t));
}

/* ---- 4: build ---- */
function build(D) {
  const boxes = [...$("build-parts").querySelectorAll("input")], names = ["day of the week", "season", "holidays", "temperature", "recent errors"];
  const all = range(D.origins.day.length), days = D.days;
  const base = summary(rowsOf(D, D.forecasts.naive, all));
  const results = D.built.map(b => summary(rowsOf(D, b, all)));
  const axis = [120, 260];
  [1, 2, 16].forEach(v => { boxes.find(b => Number(b.value) === v).checked = true; });
  live([...boxes, $("build-origin")], () => {
    const mix = sum(boxes.filter(b => b.checked).map(b => Number(b.value))), s = results[mix], o = Number($("build-origin").value);
    const g = gain(s, base), rank = results.filter(r => r.score < s.score - 1e-9).length + 1;
    $("build-result").replaceChildren(htmlEl("strong", "", null, `${fmt(Math.abs(g))}% ${g >= 0 ? "better" : "worse"} than repeating last week. `), `Average error ${fmt(s.error, 1)}%, ${fmt(s.inside)}% of days inside the 80% range. Place ${rank} of the 32 possible models.`);
    const i0 = D.originDay[o], before = 14, first = Date.parse(days.first) + i0 * DAY, bands = D.built[mix][o], actual = D.origins.actual[o];
    $("build-date").textContent = date(first);
    const f = chart($("build-plot"), "Your forecast against what happened", [-before, STEPS], axis, { exact: true, xTicks: [-14, -7, 0, 7].map(v => [v + .5, date(first + v * DAY, { day: "numeric", month: "short" })]) });
    range(before + STEPS).map(k => k - before).forEach(k => {
      const t = days.type[i0 + k], color = t === 7 ? "var(--holiday)" : t >= 5 ? "var(--weekend)" : null;
      if (color) svgEl("rect", { x: f.x(k), width: f.x(k + 1) - f.x(k), y: f.top, height: f.bottom - f.top, fill: color }, f.back);
    });
    const clip = v => Math.max(axis[0], Math.min(axis[1], v));
    band(f, range(STEPS).map(h => [h, clip(bands[0][h]), clip(bands[2][h])]));
    svgEl("line", { x1: f.x(0), x2: f.x(0), y1: f.top, y2: f.bottom, stroke: "var(--ink-2)", "stroke-dasharray": "4 4" }, f.svg);
    const truth = [...range(before).map(k => [k - before, days.gwh[i0 + k - before]]), ...range(STEPS).filter(h => actual[h] !== null).map(h => [h, actual[h]])];
    steps(f, truth.map(([x, y]) => [x, clip(y)]), "var(--series)");
    steps(f, range(STEPS).map(h => [h, clip(bands[1][h])]), "var(--forecast)");
    hover(f, -before, before + STEPS, k => {
      const x = k - before, y = truth.find(t => t[0] === x), list = [];
      if (y) list.push([fmt(y[1]) + " GWh", "actual"]);
      if (x >= 0) list.push([fmt(bands[1][x]) + " GWh", "forecast"], [`${fmt(bands[0][x])} to ${fmt(bands[2][x])}`, "80% range"]);
      return [date(first + x * DAY, { weekday: "short", day: "numeric", month: "long" }), list];
    });
    const one = summary(rowsOf(D, D.built[mix], [o])), last = summary(rowsOf(D, D.forecasts.naive, [o]));
    $("build-one").textContent = `This forecast missed by ${fmt(one.error, 1)}% on average. Repeating last week missed by ${fmt(last.error, 1)}%.`;
  });
  /* What each ingredient adds to the full model, and to nothing. */
  const full = results[31], drop = [1, 2, 4, 8, 16].map((v, k) => [names[k], 100 * (results[31 - v].score / full.score - 1), v]).sort((a, b) => b[1] - a[1]);
  const best = results.map((r, k) => [r.score, k]).sort((a, b) => a[0] - b[0])[0][1];
  const label = k => k ? names.filter((_, i) => k & (1 << i)).join(", ") : "nothing";
  $("build-lesson").replaceChildren(
    htmlEl("p", "", null, `Which ingredient matters most? Take one away from the full model and see how much worse it gets: ${drop.map(([name, v]) => `${name} ${signed(v)}%`).join(", ")}. The order depends on what else is in the model. Without “recent errors”, for example, even the full model is ${gain(results[15], base) >= 0 ? `only ${fmt(gain(results[15], base))}% better` : `${fmt(-gain(results[15], base))}% worse`} than repeating last week.`),
    htmlEl("p", "", null, best === 31 ? "The full model has the best score of all 32." : `The best of the 32 uses ${label(best)}. The full model is ${fmt(100 * (full.score / results[best].score - 1), 1)}% behind it.`));
  const split = [r => r.h < 7, r => r.h >= 7].map(part => 100 * (summary(rowsOf(D, D.built[31], all).filter(part)).score / summary(rowsOf(D, D.built[23], all).filter(part)).score - 1));
  const change = v => `${fmt(Math.abs(v))}% ${v < 0 ? "better" : "worse"}`;
  const bad = drop.filter(d => d[1] < 1).map(d => d[0]);
  check("check-build", !bad.length, bad.length ? `An ingredient should improve the score by at least 1%. This one does not: ${bad.join(", ")}.` : "Every ingredient improves the score by at least 1%.");
  if (bad.includes("temperature")) $("check-build").insertAdjacentElement("afterend", htmlEl("p", "", null, `Is temperature useless, then? Look closer before you throw it out. With temperature, the score is ${change(split[0])} in days 1 to 7 and ${change(split[1])} in days 8 to 14, so the two cancel out. Where the weather is known, it helps. Where the model only gets the normal temperature, it does harm. The fix is to use two models: one with temperature for the first week, and one without for the second. Our live GAM does exactly that.`));
  D.results = results; D.label = label;
}

/* ---- 5: select ---- */
function explainScore() {
  const middle = 185;
  live([$("score-actual"), $("score-width")], () => {
    const y = Number($("score-actual").value), w = Number($("score-width").value), bands = [middle - w / 2, middle, middle + w / 2];
    $("score-actual-value").textContent = `${y} GWh`; $("score-width-value").textContent = `${w} GWh`;
    const host = $("score-plot"); host.replaceChildren();
    const W = host.clientWidth, svg = svgEl("svg", { viewBox: `0 0 ${W} 96`, role: "img", "aria-label": "A forecast with its range, and what happened" }, host);
    const x = v => 16 + (v - 145) / 80 * (W - 32);
    svgEl("line", { x1: x(145), x2: x(225), y1: 70, y2: 70, stroke: "var(--axis)" }, svg);
    [150, 170, 190, 210].forEach(v => svgEl("text", { x: x(v), y: 88, "text-anchor": "middle" }, svg, v));
    svgEl("rect", { x: x(bands[0]), width: Math.max(1, x(bands[2]) - x(bands[0])), y: 34, height: 32, fill: "var(--forecast-band)", rx: 3 }, svg);
    svgEl("line", { x1: x(middle), x2: x(middle), y1: 30, y2: 70, stroke: "var(--forecast)", "stroke-width": 3 }, svg);
    svgEl("line", { x1: x(y), x2: x(y), y1: 22, y2: 70, stroke: "var(--series)", "stroke-width": 3 }, svg);
    svgEl("text", { x: x(y), y: 14, "text-anchor": "middle" }, svg, "what happened");
    const parts = LEVELS.map((q, i) => pinball(y, bands[i], q) / 3), inside = y >= bands[0] && y <= bands[2];
    $("score-result").replaceChildren(htmlEl("strong", "", null, `Penalty ${fmt(sum(parts), 1)}. `), `${fmt(parts[1], 1)} for the middle value being ${Math.abs(y - middle)} GWh off, ${fmt(parts[0] + parts[2], 1)} for the range. ${inside ? "The value is inside, so a narrower range would have cost less." : "The value is outside, so the range costs much more."}`);
  });
}
function seeded(seed) { return () => { seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
/* 95% interval for the difference in score, from drawing test dates again in blocks of three. */
function interval(a, b) {
  const next = seeded(1), n = a.length, draws = range(2000).map(() => {
    let x = 0, y = 0, k = 0;
    while (k < n) { const s = Math.floor(next() * n); for (let j = 0; j < 3 && k < n; j++, k++) { x += a[(s + j) % n]; y += b[(s + j) % n]; } }
    return 100 * (x / y - 1);
  }).sort((p, q) => p - q);
  return [100 * (sum(a) / sum(b) - 1), draws[50], draws[1949]];
}
function select(D) {
  const models = Object.keys(NAMES), others = models.filter(m => m !== "chronos");
  const perOrigin = (m, year) => D.years[year].map(o => sum(D.rows[m].filter(r => r.o === o).map(r => r.score)));
  const gaps = {};
  for (const year in YEARS) gaps[year] = others.map(m => [m, ...interval(perOrigin(m, year), perOrigin("chronos", year))]);
  live([$("select-year")], () => {
    const year = $("select-year").value, S = D.summaries[year], order = [...models].sort((a, b) => S[a].score - S[b].score);
    table($("select-table"), ["Model", "Better than last week", "Average error", "Inside 80% range"], order.map(m => [NAMES[m], m === "naive" ? "" : signed(gain(S[m], S.naive)) + "%", fmt(S[m].error, 1) + "%", fmt(S[m].inside) + "%"]));
    const list = [...gaps[year]].sort((a, b) => a[1] - b[1]), all = Object.values(gaps).flat().flatMap(g => g.slice(2));
    const host = $("select-plot"); host.replaceChildren();
    const W = host.clientWidth, H = host.clientHeight, left = 130, lo = Math.min(...all, 0), hi = Math.max(...all, 0);
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Difference in score to Chronos: " + list.map(g => `${NAMES[g[0]]} ${signed(g[1])}%`).join(", ") }, host);
    const x = v => left + (v - lo) / (hi - lo) * (W - left - 16), row = (H - 28) / list.length;
    [-25, 0, 25, 50, 75, 100].filter(v => v >= lo && v <= hi).forEach(v => {
      svgEl("line", { x1: x(v), x2: x(v), y1: 4, y2: H - 24, stroke: v ? "var(--grid)" : "var(--ink-2)" }, svg);
      svgEl("text", { x: x(v), y: H - 7, "text-anchor": "middle" }, svg, signed(v) + "%");
    });
    list.forEach(([m, d, a, b], k) => {
      const y = 4 + row * (k + .5);
      svgEl("text", { x: left - 12, y: y + 4, "text-anchor": "end" }, svg, NAMES[m]);
      svgEl("line", { x1: x(a), x2: x(b), y1: y, y2: y, stroke: "var(--series)", "stroke-width": 2 }, svg);
      svgEl("circle", { cx: x(d), cy: y, r: 5, fill: "var(--series)" }, svg);
    });
    const unclear = list.filter(g => g[2] < 0 && g[3] > 0).map(g => NAMES[g[0]]);
    const lead = order[0];
    $("select-result").textContent = `${NAMES[lead]} has the best score in ${YEARS[year]}. ${unclear.length ? `Too close to Chronos to call: ${unclear.join(", ")}.` : "All others differ clearly from Chronos."}`;
  });
  const better = models.filter(m => m !== "naive" && Object.keys(YEARS).every(y => D.summaries[y][m].score < D.summaries[y].naive.score));
  const failed = models.filter(m => m !== "naive" && !better.includes(m));
  check("check-select", !failed.length, failed.length ? `Not better than repeating last week in both years: ${failed.map(m => NAMES[m]).join(", ")}.` : "All five models beat repeating last week in both years. Which of the top models is best, two years cannot tell.");

  const real = models.filter(m => m !== "naive");
  options($("mix-a"), real.map(m => [m, NAMES[m]]), "chronos");
  options($("mix-b"), real.map(m => [m, NAMES[m]]), "lightgbm");
  const mixed = (a, b, w) => D.forecasts[a].map((o, k) => o.map((q, i) => q.map((v, h) => w * v + (1 - w) * D.forecasts[b][k][i][h])));
  const curves = {};
  const curve = (a, b) => curves[a + b] ??= Object.fromEntries(Object.keys(YEARS).map(y => [y, range(21).map(k => summary(rowsOf(D, mixed(a, b, k / 20), D.years[y])).score)]));
  D.curve = curve;
  live([$("mix-a"), $("mix-b"), $("mix-weight")], () => {
    const a = $("mix-a").value, b = $("mix-b").value, c = curve(a, b), k = Number($("mix-weight").value) / 5;
    $("mix-name").textContent = NAMES[a]; $("mix-value").textContent = `${k * 5}%`;
    const every = [...c.test, ...c.validation], pad = (Math.max(...every) - Math.min(...every)) * .1 || .1;
    const f = chart($("mix-plot"), "Score by share of the first model, lower is better", [0, 100], [Math.min(...every) - pad, Math.max(...every) + pad], { ticks: 4, bottom: 40, xTicks: [0, 25, 50, 75, 100].map(v => [v, v + "%"]) });
    svgEl("text", { x: f.right, y: f.h - 4, "text-anchor": "end" }, f.svg, `Share of ${NAMES[a]}. Lower is better`);
    for (const [y, color] of [["validation", "var(--grey)"], ["test", "var(--series)"]]) {
      path(f, c[y].map((v, i) => [i * 5, v]), color);
      const best = c[y].indexOf(Math.min(...c[y]));
      svgEl("circle", { cx: f.x(best * 5), cy: f.y(c[y][best]), r: 5, fill: color, stroke: "#fff", "stroke-width": 2 }, f.svg);
    }
    svgEl("line", { x1: f.x(k * 5), x2: f.x(k * 5), y1: f.top, y2: f.bottom, stroke: "var(--ink-2)", "stroke-dasharray": "4 4" }, f.svg);
    hover(f, 0, 21, i => [`${i * 5}% ${NAMES[a]}`, [[fmt(c.test[i], 2), "test year"], [fmt(c.validation[i], 2), "year before"]]], 5);
    const best = y => c[y].indexOf(Math.min(...c[y])) * 5, single = Math.min(c.test[0], c.test[20]);
    $("mix-result").textContent = a === b ? "Choose two different models." : `At ${k * 5}%, the mix is ${fmt(Math.abs(100 * (c.test[k] / single - 1)), 1)}% ${c.test[k] <= single ? "better" : "worse"} than the better of the two in the test year. The best share was ${best("test")}% in the test year and ${best("validation")}% in the year before.`;
  });
}

/* ---- 6: diagnose ---- */
const LIMITS = { inside: [75, 85], off: 1, holiday: 2 };
function judge(D, m) {
  const rows = D.rows[m].filter(r => D.origins.period[r.o] === "test"), S = summary(rows), base = D.summaries.test.naive;
  const special = r => D.days.type[r.i] === 7 || D.yearend.has(r.i), split = [rows.filter(special), rows.filter(r => !special(r))].map(l => mean(l.map(r => r.error)));
  const near = summary(rows.filter(r => r.h < 7)).inside, far = summary(rows.filter(r => r.h >= 7)).inside, ok = v => v >= LIMITS.inside[0] && v <= LIMITS.inside[1];
  return { rows, special: rows.filter(special).length, tests: [
    ["Better than repeating last week", signed(gain(S, base)) + "%", "above 0%", gain(S, base) > 0],
    ["Days inside the 80% range", fmt(S.inside) + "%", "75 to 85%", ok(S.inside)],
    ["The same, days 1 to 7", fmt(near) + "%", "75 to 85%", ok(near)],
    ["The same, days 8 to 14", fmt(far) + "%", "75 to 85%", ok(far)],
    ["Too high or too low on average", signed(S.off, 1) + "%", "within ±1%", Math.abs(S.off) <= LIMITS.off],
    ["Error on holidays, compared with other days", fmt(split[0] / split[1], 1) + " ×", "at most 2 ×", split[0] / split[1] <= LIMITS.holiday],
  ] };
}
function diagnose(D) {
  const real = Object.keys(NAMES).filter(m => m !== "naive");
  options($("diagnose-model"), real.map(m => [m, NAMES[m]]), "chronos");
  const byDay = m => range(STEPS).map(h => mean(D.rows[m].filter(r => r.h === h && D.origins.period[r.o] === "test").map(r => r.error)));
  const top = Math.max(...Object.keys(NAMES).flatMap(byDay));
  live([$("diagnose-model")], () => {
    const m = $("diagnose-model").value, J = judge(D, m);
    table($("diagnose-table"), ["Check, on the test year", "Result", "Limit", ""], J.tests.map(([a, b, c, ok]) => [a, b, c, htmlEl("span", ok ? "pass" : "fail", null, ok ? "✓ passed" : "✗ failed")]));
    $("diagnose-name").textContent = NAMES[m];
    const f = chart($("diagnose-plot"), `Average error of ${NAMES[m]} by days ahead`, [0, 14], [0, top], { ticks: 4, xTicks: [1, 7, 14].map(v => [v - .5, v]) });
    const own = byDay(m), last = byDay("naive");
    steps(f, last.map((v, h) => [h, v]), "var(--grey)"); steps(f, own.map((v, h) => [h, v]), "var(--forecast)");
    hover(f, 0, 14, h => [`${plural(h + 1, "day")} ahead`, [[fmt(own[h], 1) + "%", NAMES[m]], [fmt(last[h], 1) + "%", "same as last week"]]]);
  });
  const all = real.map(m => [m, judge(D, m)]), clean = all.filter(([, j]) => j.tests.every(t => t[3])).map(([m]) => NAMES[m]);
  htmlEl("p", "", $("diagnose-lesson"), `${clean.length ? `Passing everything: ${clean.join(", ")}.` : "No model passes everything."} The holiday check rests on only ${all[0][1].special} forecast days, so read it as a hint.`);
  D.judged = Object.fromEntries(all);
}

/* ---- 7 and the end ---- */
function finish(D) {
  const L = D.leaderboard, F = D.facts;
  $("board-title").textContent = `Leaderboard, ${date(Date.parse(L.from))} to ${date(Date.parse(L.to))}`;
  table($("board-table"), ["Model", "Better than last week", "Average error", "Inside 80% range"], L.table.map(r => [LIVE[r.model] ?? r.model, r.model === "naive" ? "" : signed(r.gain) + "%", fmt(r.error, 1) + "%", r.inside + "%"]));
  $("board-note").replaceChildren(`The last ${L.mornings} days, of which ${L.live} were forecast live. The others are simulated: forecasts for past days, made with only the data of that time. Live days replace them one by one. This table is a copy, the `, Object.assign(htmlEl("a", "", null, "current one"), { href: "../" }), " is on the main page.");
  check("check-run", true, "The program only saves forecasts for days that have not started, and never changes a saved line. Anyone can verify this in the history of the repository.");
  const pairs = range(32).filter(k => range(5).filter(b => k & (1 << b)).length === 2).sort((a, b) => D.results[a].score - D.results[b].score)[0];
  const first = Date.parse(D.days.first), dec = Math.round((Date.parse("2024-12-05") - first) / DAY), hol = range(D.days.gwh.length).filter(i => D.days.type[i] === 7);
  const worst = key => Math.max(...hol.map(i => Math.abs(D.days[key][i])));
  const real = Object.keys(NAMES).filter(m => m !== "naive"), both = [];
  real.forEach((a, i) => real.slice(i + 1).forEach(b => { const c = D.curve(a, b); if (Object.keys(YEARS).every(y => c[y][10] < Math.min(c[y][0], c[y][20]))) both.push(`${NAMES[a]} with ${NAMES[b]}`); }));
  const width = real.map(m => [NAMES[m], D.judged[m].tests[1]]).filter(([, t]) => !t[3]).map(([m, t]) => `${m} (${t[1]}, too ${parseFloat(t[1]) < 80 ? "narrow" : "wide"})`);
  const answer = key => { const z = Math.abs(D.days[key][dec]), w = worst(key); return Math.floor(w * 2 + 1e-9) / 2 + (w % .5 === 0 ? 0 : .5) < Math.min(z, 10.01) ? `any limit from ${fmt(Math.ceil(w * 2) / 2, 1)} works` : "no limit on the slider works"; };
  [
    `That day is ${fmt(Math.abs(D.days.z_season[dec]), 1)} times the typical miss away if the check knows only the season, and ${fmt(Math.abs(D.days.z_calendar[dec]), 1)} times if it also knows the calendar. With the season only, ${answer("z_season")}. With the calendar, ${answer("z_calendar")}. Knowing more gives a clearer line between unusual and wrong.`,
    `${D.label(pairs)[0].toUpperCase() + D.label(pairs).slice(1)}. Recent errors keep the model at the right level, and because they also look back one week, they carry some of the weekly pattern. The other ingredient adds what the last days cannot show.`,
    both.length ? `With half of each: ${both.join("; ")}.` : "With half of each, no pair manages it in both years.",
    `${width.join(" and ")}. Too narrow means the model is too sure of itself: make its range wider, as we did for LightGBM. Too wide is safer, but tells you less than it could.`,
  ].forEach(t => htmlEl("li", "", $("answers"), t));
  $("snapshot").textContent = `All numbers on this page were computed from data up to ${date(Date.parse(F.snapshot))}. The page does not update by itself.`;
}
/* Show the parts of prepare.R that the page talks about. */
async function code() {
  const text = await (await fetch("prepare.R")).text(), parts = {};
  text.split(/^# ---- (\w+) ----\n/m).slice(1).forEach((t, i, a) => { if (i % 2 === 0) parts[t] = a[i + 1].trim(); });
  document.querySelectorAll("pre[data-code]").forEach(p => { p.textContent = p.dataset.code.split(" ").map(k => parts[k]).join("\n\n"); });
}

async function start() {
  try {
    const [D, C] = await Promise.all(["data.json", "cantons.json"].map(async file => {
      const answer = await fetch(file);
      if (!answer.ok) throw new Error(`${file}: ${answer.status}`);
      return answer.json();
    }));
    const first = Date.parse(D.days.first);
    D.bridge = new Set(D.days.bridge); D.yearend = new Set(D.days.yearend);
    D.originDay = D.origins.day.map(d => Math.round((Date.parse(d) - first) / DAY));
    D.years = Object.fromEntries(Object.keys(YEARS).map(y => [y, range(D.origins.day.length).filter(o => D.origins.period[o] === y)]));
    D.rows = Object.fromEntries(Object.keys(NAMES).map(m => [m, rowsOf(D, D.forecasts[m], range(D.origins.day.length))]));
    D.summaries = Object.fromEntries(Object.keys(YEARS).map(y => [y, Object.fromEntries(Object.keys(NAMES).map(m => [m, summary(D.rows[m].filter(r => D.origins.period[r.o] === y))]))]));
    $("status").hidden = true;
    clean(D); patterns(D); cantons(C); explore(D); build(D); explainScore(); select(D); diagnose(D); finish(D);
    let width = innerWidth, wait;
    addEventListener("resize", () => { if (innerWidth === width) return; width = innerWidth; clearTimeout(wait); wait = setTimeout(() => redraws.forEach(d => d()), 100); });
    if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
  } catch (error) {
    console.error(error);
    $("status").hidden = false;
    $("status").textContent = "The data could not be loaded. Please reload the page.";
  }
  code().catch(console.error);
}
start();
