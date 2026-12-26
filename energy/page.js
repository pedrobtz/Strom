"use strict";
/* Draws the energy page from data.json (made by prepare.py). All values there are GWh. */
const COLORS = ["#1c5cab", "#7fb5f0", "#e2553f", "#f0b429", "#8a8982"];
const MADE = ["River hydro", "Storage hydro", "Nuclear", "Solar", "Other"];
const SECTOR = { households: "Households", industry: "Industry", services: "Services", transport: "Transport", other: "Other" };
const CARRIER = { electricity: "Electricity", oil: "Oil products", gas: "Gas", wood: "Wood", heat: "District heat", other: "Other" };
const MONTH = range(12).map(k => new Date(Date.UTC(2023, k, 1)).toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" }));
const twh = (v, digits = 1) => fmt(v / 1000, digits);
const share = (a, b) => `${fmt(100 * a / b)}%`;
/* National consumption (with grid losses) and what the storage pumps take: the same basis as production. */
const need = r => r.rest[3] + r.rest[0];
const imports = r => r.rest[1] - r.rest[2];

function legend(host, names, line) {
  host.replaceChildren();
  names.forEach((n, i) => { const s = htmlEl("span", "", host); htmlEl("i", "key fill", s).style.background = COLORS[i]; s.append(n); });
  if (line) { const s = htmlEl("span", "", host); htmlEl("i", "key", s).style.background = "var(--ink)"; s.append(line); }
}
/* stacks: one list of parts per period */
function stacked(host, label, first, stacks, line, xTicks, titles, names) {
  const top = Math.max(...stacks.map(sum), ...(line || [])) / 1000;
  const f = chart(host, label, [first, first + stacks.length], [0, top], { xTicks });
  const width = f.x(first + 1) - f.x(first), gap = Math.min(3, width * 0.2);
  stacks.forEach((parts, i) => {
    let below = 0;
    parts.forEach((v, k) => {
      const y0 = f.y(below / 1000), y1 = f.y((below + v) / 1000);
      below += v;
      if (y0 - y1 > 0.2) svgEl("rect", { x: f.x(first + i) + gap / 2, width: width - gap, y: y1, height: Math.max(0.2, y0 - y1 - (y0 - y1 > 3 ? 1 : 0)), fill: COLORS[k] }, f.svg);
    });
  });
  if (line) steps(f, line.map((v, i) => [first + i, v / 1000]), "var(--ink)", 1.75);
  hover(f, first, stacks.length, i => [titles[i], [
    ...stacks[i].map((v, k) => [twh(v), names[k]]).reverse(), [twh(sum(stacks[i])), "together"], ...(line ? [[twh(line[i]), "consumption, with pumps"]] : [])]]);
}
const yearTicks = (from, to, host) => { const every = host.clientWidth < 480 ? 10 : 5; return range(to - from + 1).map(i => from + i).filter(y => y % every === 0).map(y => [y + 0.5, String(y)]); };

function facts(D) {
  const y = D.years.at(-1), all = sum(y.made), e = D.energy.at(-1), used = sum(e.use.map(sum));
  [[`${twh(all, 0)} TWh`, `electricity produced in ${y.year}`], [share(y.made[0] + y.made[1], all), "of it from hydropower"],
    [share(y.made[3], all), `from solar, ${share(D.years.find(r => r.year === y.year - 5).made[3], sum(D.years.find(r => r.year === y.year - 5).made))} five years earlier`],
    [share(sum(e.use.map(u => u[0])), used), "of all energy used is electricity"]]
    .forEach(([a, b]) => { const d = htmlEl("div", "", $("facts")); htmlEl("strong", "", d, a); htmlEl("span", "", d, b); });
}
function production(D) {
  legend($("years-legend"), MADE, "Consumption, with pumps and grid losses");
  const Y = D.years, first = Y[0].year, last = Y.at(-1);
  live([], () => stacked($("years-plot"), "Electricity production by source and year", first, Y.map(r => r.made), Y.map(need), yearTicks(first, last.year, $("years-plot")), Y.map(r => String(r.year)), MADE));
  const best = Y.reduce((a, b) => sum(b.made) > sum(a.made) ? b : a), short = Y.filter(r => imports(r) > 0);
  $("years-result").textContent = `Where the bars end below the black line, the country imported more than it exported. That happened in ${short.length} of ${Y.length} years. The record year for production is ${best.year}, with ${twh(sum(best.made))} TWh. In ${last.year} it was ${twh(sum(last.made))} TWh: ${twh(best.made[0] + best.made[1] - last.made[0] - last.made[1])} TWh less from hydropower and ${twh(best.made[2] - last.made[2])} TWh less from nuclear, but ${twh(last.made[3] - best.made[3])} TWh more from solar. Rain, snow and long repairs matter a lot from one year to the next.`;
}
function seasons(D) {
  const of = Object.groupBy(D.months, m => m.month.slice(0, 4)), names = Object.keys(of).reverse();
  options($("months-year"), names.map(y => [y, of[y].length < 12 ? `${y}, to ${MONTH[of[y].length - 1]}` : y]), names.find(y => of[y].length === 12));
  legend($("months-legend"), MADE, "Consumption, with pumps and grid losses");
  live([$("months-year")], () => {
    const y = $("months-year").value, M = of[y], narrow = $("months-plot").clientWidth < 480;
    stacked($("months-plot"), `Electricity production and consumption by month, ${y}`, 0, M.map(m => m.made), M.map(need), M.map((_, i) => [i + 0.5, narrow ? MONTH[i][0] : MONTH[i]]), M.map((_, i) => `${MONTH[i]} ${y}`), MADE);
    const buying = M.filter(m => imports(m) > 0), net = sum(M.map(imports));
    let text = `In ${buying.length} of ${M.length} months the country imported more than it exported. Over ${M.length < 12 ? "these months" : "the year"} ${Math.abs(net) < 50 ? "imports and exports were almost equal" : `it ${net > 0 ? "imported" : "exported"} ${twh(Math.abs(net))} TWh more than it ${net > 0 ? "exported" : "imported"}`}.`;
    if (Number(y) >= 2020) {
      const sun = M.map(m => m.made[3] / sum(m.made)), hi = sun.indexOf(Math.max(...sun)), lo = sun.indexOf(Math.min(...sun));
      text += ` Solar made ${fmt(100 * sun[hi])}% of the electricity in ${MONTH[hi]} and ${fmt(100 * sun[lo])}% in ${MONTH[lo]}.`;
    } else text += " Before 2020, the monthly figures count solar under “Other”.";
    if (M.length < 12) text += " The figures of this year are provisional.";
    $("months-result").textContent = text;
  });
  const by = Object.fromEntries(D.months.map(m => [m.month, m])), key = (y, k) => by[`${y + (k > 12)}-${String(k > 12 ? k - 12 : k).padStart(2, "0")}`];
  const halves = { winter: range(6).map(i => 10 + i), summer: range(6).map(i => 4 + i) };
  live([$("half")], () => {
    const kind = $("half").value, from = Number(D.months[0].month.slice(0, 4));
    const rows = range(40).map(i => ({ year: from + i, parts: halves[kind].map(k => key(from + i, k)) })).filter(r => r.parts.every(Boolean)).map(r => ({ year: r.year, net: sum(r.parts.map(imports)) }));
    const v = rows.map(r => r.net / 1000), host = $("half-plot"), name = r => kind === "winter" ? `Winter ${r.year}/${String(r.year + 1).slice(2)}` : `Summer ${r.year}`;
    const f = chart(host, `Imports minus exports, ${kind}`, [from, from + rows.length], [Math.min(0, ...v), Math.max(0, ...v)], { xTicks: yearTicks(from, from + rows.length - 1, host) });
    const w = f.x(from + 1) - f.x(from);
    v.forEach((a, i) => svgEl("rect", { x: f.x(from + i) + 1.5, width: w - 3, y: f.y(Math.max(a, 0)), height: Math.max(1, Math.abs(f.y(a) - f.y(0))), fill: a > 0 ? "var(--series)" : "var(--forecast)" }, f.svg));
    svgEl("line", { x1: f.left, x2: f.right, y1: f.y(0), y2: f.y(0), stroke: "var(--axis)" }, f.svg);
    hover(f, from, rows.length, i => [name(rows[i]), [[twh(Math.abs(rows[i].net)), rows[i].net > 0 ? "TWh more imports" : "TWh more exports"]]]);
    const buying = rows.filter(r => r.net > 0), most = rows.reduce((a, b) => b.net > a.net ? b : a), least = rows.reduce((a, b) => b.net < a.net ? b : a);
    $("half-result").textContent = `More imports than exports in ${buying.length} of ${rows.length} ${kind}s. ` + (kind === "winter"
      ? `The most was ${twh(most.net)} TWh in ${name(most).toLowerCase()}. The gap depends on how much water is in the lakes, on the nuclear plants and on how cold it is. It also depends on prices, so imports do not always mean that Switzerland could not produce enough itself.`
      : `The most exports were ${twh(-least.net)} TWh in ${name(least).toLowerCase()}. In summer there is usually more water and sun than the country needs.`);
  });
}
function sectors(D) {
  const names = D.sectors.map(s => SECTOR[s]), first = D.energy[0].year, last = D.energy.at(-1);
  options($("carrier"), [["all", "All energy"], ...D.carriers.map((c, i) => [i, CARRIER[c]])], 0);
  legend($("sectors-legend"), names);
  live([$("carrier")], () => {
    const c = $("carrier").value, pick = row => c === "all" ? sum(row) : row[c], rows = D.energy.map(e => e.use.map(pick));
    stacked($("sectors-plot"), "Energy consumption by sector and year", first, rows, null, yearTicks(first, last.year, $("sectors-plot")), D.energy.map(e => String(e.year)), names);
    const now = rows.at(-1), old = rows[2000 - first], rank = range(4).sort((a, b) => now[b] - now[a]), change = 100 * (sum(now) / sum(old) - 1);
    $("sectors-result").textContent = `${last.year}: ${twh(sum(now))} TWh, ${Math.abs(change) < 0.5 ? "about the same as" : `${fmt(Math.abs(change))}% ${change > 0 ? "more" : "less"} than`} in 2000. ` + rank.map(i => `${names[i]} ${share(now[i], sum(now))}`).join(", ") + `, other ${share(now[4], sum(now))}.`;
  });
  const total = sum(last.use.map(sum));
  $("mix-title").textContent = `All energy used in ${last.year}, TWh`;
  table($("mix"), ["Sector", ...D.carriers.map(c => CARRIER[c]), "Together"], [...last.use.map((row, i) => [names[i], ...row.map(v => twh(v)), twh(sum(row))]), ["Together", ...D.carriers.map((_, k) => twh(sum(last.use.map(r => r[k])))), twh(total)]]);
  const t = last.use[D.sectors.indexOf("transport")], h = last.use[0], power = last.use.map(r => r[0]), old = D.energy[2000 - first].use;
  $("sectors-lesson").textContent = `Transport uses the most energy of all sectors (${share(sum(t), total)}), but only ${share(t[0], sum(power))} of the electricity, because it runs on oil. Oil and gas together still cover ${share(sum(last.use.map(r => r[1] + r[2])), total)} of all energy. Since 2000, households use ${share(h[0] - old[0][0], old[0][0])} more electricity, while industry uses ${share(old[1][0] - power[1], old[1][0])} less. Heat pumps and electric cars replace oil and gas with electricity. That matters for our forecasts: more electric heating makes consumption depend more on the temperature.`;
}

async function start() {
  try {
    const answer = await fetch("data.json");
    if (!answer.ok) throw new Error(`data.json: ${answer.status}`);
    const D = await answer.json();
    $("status").hidden = true;
    facts(D); production(D); seasons(D); sectors(D);
    $("snapshot").textContent = `The figures go up to ${D.years.at(-1).year} by year and up to ${date(Date.parse(D.months.at(-1).month), { month: "long", year: "numeric" })} by month. This page is not updated automatically.`;
    let width = innerWidth, wait;
    addEventListener("resize", () => { if (innerWidth === width) return; width = innerWidth; clearTimeout(wait); wait = setTimeout(() => redraws.forEach(d => d()), 100); });
  } catch (error) {
    console.error(error);
    $("status").hidden = false;
    $("status").textContent = "The data could not be loaded. Please reload the page.";
  }
}
start();
