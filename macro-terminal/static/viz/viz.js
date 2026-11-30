// Macro Terminal replays. Draws the frames the refresh job writes to data/*.json; nothing is calculated here.
import { token, ramp, player, profile, series, heatmap, surface, bars } from "./components.js";

const root = document.getElementById("viz");
const view = new URLSearchParams(location.search).get("view");
const TAG = "Historical replay · not a forecast.";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const month = (m) => MONTHS[+m.slice(5, 7) - 1] + " " + m.slice(0, 4);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const signed = (v, dp = 2) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(dp);
// The benchmarks replay is gone: clear the return history it kept in this browser.
try { localStorage.removeItem("mtviz.series"); localStorage.removeItem("mtviz.choice"); } catch { /* storage blocked: nothing kept */ }
const players = [];

async function data(name) {
  const res = await fetch("data/" + name, { cache: "no-cache" });
  if (!res.ok) throw new Error(name);
  return res.json();
}

function missing(el, what) {
  el.innerHTML = `<section class="v-section"><h2>${what}</h2><p class="v-muted">The replay data has not been built yet. The terminal writes it after its next scheduled refresh.</p></section>`;
}

const cats = () => [1, 2, 3, 4, 5].map((n) => token("v-cat-" + n));
const seq = () => ramp([token("v-seq-lo"), token("v-seq-hi")]);
const diverging = () => ramp([token("v-neg"), token("v-mid"), token("v-pos")]);

// ---------- Part A: the yield curve ----------

async function curve(el) {
  let d;
  try { d = await data("yield_curve.json"); } catch { return missing(el, "Treasury yield curve"); }
  const n = d.months.length, x = d.maturities.map((m) => m.label);
  const labels = d.months.map((m, i) => month(m) + (d.partial && i === n - 1 ? ", month to date" : ""));
  const c = cats(), colors = { current: token("v-current"), ghost: token("v-current"), reference: token("v-reference") };
  let mode = "curve", ref = 12, scale = "all", chart;
  el.innerHTML = `<section class="v-section" aria-labelledby="v-curve-h">
    <div class="v-head"><h2 id="v-curve-h">Treasury yield curve</h2><p class="v-tag">${TAG}</p></div>
    <div class="v-controls">
      <div data-player></div>
      <div class="v-seg" role="group" aria-label="Chart type">
        <button type="button" class="v-btn" data-mode="curve" aria-pressed="true">Curve</button>
        <button type="button" class="v-btn" data-mode="surface" aria-pressed="false">3D surface</button>
        <button type="button" class="v-btn" data-mode="heat" aria-pressed="false">Heatmap</button>
      </div>
      <label class="v-field" data-refbox>Compare with <select data-ref>
        ${[3, 6, 12, 24, 60, 120].map((k) => `<option value="${k}" ${k === 12 ? "selected" : ""}>${k < 24 ? k + " months" : k / 12 + " years"} ago</option>`).join("")}
        <option value="0">nothing</option></select></label>
      <label class="v-field" data-scalebox>Scale <select data-scale><option value="all">1982 to now</option><option value="recent">Last 10 years</option></select></label>
    </div>
    <div class="v-chart" data-main></div>
    <p class="v-legend" data-legend></p>
    <p class="v-note" data-note></p>
    <p class="v-readout" data-readout></p>
    <h3>Spreads</h3>
    <div class="v-chart" data-spreads></div>
    <p class="v-legend"><span><i class="v-key" style="--key:${c[0]}"></i>10-year minus 2-year</span><span><i class="v-key" style="--key:${c[1]}"></i>10-year minus 3-month</span><span><i class="v-key v-key--band"></i>shaded where that spread was below zero (inverted)</span></p>
    <p class="v-source">Monthly averages of FRED's daily constant-maturity yields (DGS1MO to DGS30), January 1982 on; the latest month averages the days so far and is marked month to date. A maturity with no published value is left out of that month, never filled in; so is the 30-year from February 2002 to February 2006, when Treasury published only an estimate of it.</p>
  </section>`;
  const q = (s) => el.querySelector(s), main = q("[data-main]");
  const legends = {
    curve: () => `<span><i class="v-key" style="--key:${colors.current}"></i>the month shown</span><span><i class="v-key v-key--ghost" style="--key:${colors.current}"></i>the six months before it</span>${ref ? `<span><i class="v-key v-key--dash" style="--key:${colors.reference}"></i>${ref < 24 ? ref + " months" : ref / 12 + " years"} earlier</span>` : ""}`,
    surface: () => `<span>The last ten years up to the month shown, oldest at the back. Line colour follows the average yield, darker is lower.</span>`,
    heat: () => `<span>Each column is a month, each row a maturity. Darker is a lower yield; the outlined column is the month shown. Gaps are left dark.</span>`,
  };
  const build = () => {
    main.innerHTML = "";
    q("[data-refbox]").hidden = q("[data-scalebox]").hidden = mode !== "curve";
    q("[data-legend]").innerHTML = legends[mode]();
    if (mode === "curve") chart = profile(main, { label: "Animated Treasury yield curve", x, frames: d.frames, unit: "%", ghosts: 6, colors, include: [0], refLabel: (r) => labels[r], domain: scale === "recent" ? d.frames.slice(-120).flat() : null });
    else if (mode === "surface") { const color = seq(); chart = surface(main, { label: "Yield surface: maturity across, time in depth, yield up", x, frames: d.frames, dates: labels, window: 120, unit: "%", color: (v) => color(v / 10), current: colors.current }); }
    else {
      const top = Math.max(...d.frames.flat().filter((v) => v != null)), color = seq();
      chart = heatmap(main, { label: "Heatmap of Treasury yields by maturity and month", rows: x, cols: labels, rowH: 20, left: 44, value: (r, k) => d.frames[k][r], color: (v) => color(v / top), fmt: (v) => (v == null ? "not published" : v.toFixed(2) + "%"), tick: (k) => d.months[k].slice(0, 4) });
    }
  };
  const runs = (ranges, color) => ranges.map(([a, b]) => [d.months.indexOf(a), d.months.indexOf(b), color]);
  const spreads = series(q("[data-spreads]"), {
    label: "10-year minus 2-year and 10-year minus 3-month spreads over time", dates: labels, unit: "%", zero: true, dp: 2,
    tick: (i) => d.months[i].slice(0, 4),
    series: [{ label: "10Y − 2Y", values: d.spreads["10Y-2Y"], color: c[0] }, { label: "10Y − 3M", values: d.spreads["10Y-3M"], color: c[1] }],
    shade: [...runs(d.inversions["10Y-2Y"], token("v-band-1")), ...runs(d.inversions["10Y-3M"], token("v-band-2"))],
  });
  const frame = (i, f) => {
    chart.show(i, f, ref && i - ref >= 0 ? i - ref : null);
    spreads.show(i, f);
    const gone = d.notes.filter((g) => g.start <= d.months[i] && d.months[i] <= g.end);
    q("[data-note]").textContent = gone.length ? "Left out this month: " + gone.map((g) => `${g.maturity} (${g.why})`).join("; ") + "." : "";
    const v = d.frames[i], at = (t) => v[x.indexOf(t)];
    q("[data-readout]").textContent = `${labels[i]}: ` + ["3M", "2Y", "10Y", "30Y"].map((t) => `${t} ${at(t) == null ? "n/a" : at(t).toFixed(2) + "%"}`).join(", ")
      + ["10Y-2Y", "10Y-3M"].map((k) => d.spreads[k][i] == null ? "" : `; ${k.replace("-", " minus ")} ${signed(d.spreads[k][i])} pts`).join("") + ".";
  };
  build();
  const p = player(q("[data-player]"), { labels, onFrame: frame, fps: 8, name: "month" });
  players.push(p);
  el.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => {
    mode = b.dataset.mode;
    el.querySelectorAll("[data-mode]").forEach((o) => o.setAttribute("aria-pressed", o === b));
    build(); p.redraw();
  }));
  q("[data-scale]").addEventListener("change", (e) => { scale = e.target.value; build(); p.redraw(); });
  q("[data-ref]").addEventListener("change", (e) => { ref = +e.target.value; q("[data-legend]").innerHTML = legends[mode](); p.redraw(); });
}

// ---------- Part B: why the bias moved ----------

async function bias(el) {
  let d;
  try { d = await data("bias_history.json"); } catch { return missing(el, "Why the bias moved"); }
  const c = cats(), div = diverging();
  const rows = d.markets.map((m) => m.label), parts = d.groups.map((g, k) => ({ label: g.label, color: c[k] }));
  const labels = d.frames.map((f, i) => (i === d.frames.length - 1 ? "Today" : month(f.date.slice(0, 7))));
  const word = (s) => (d.thresholds.find(([t]) => s >= t) || [null, "very bearish"])[1];
  el.innerHTML = `<section class="v-section" aria-labelledby="v-bias-h">
    <div class="v-head"><h2 id="v-bias-h">Why the bias moved</h2><p class="v-tag">${TAG}</p></div>
    <p class="v-muted">Each bar is a market's score split into what each group added. The tick is the total, from −1 to +1, the same number the board shows. Hover a market for its parts; click it to open what drives it on the Board.</p>
    <div class="v-controls"><div data-player></div></div>
    <div class="v-chart" data-bars></div>
    <p class="v-legend">${parts.map((p) => `<span><i class="v-key" style="--key:${p.color}"></i>${p.label}</span>`).join("")}<span><i class="v-key v-key--tick"></i>total score</span></p>
    <p class="v-readout" data-why></p>
    <h3>Every market, every month</h3>
    <div class="v-chart" data-heat></div>
    <p class="v-legend"><span><i class="v-key" style="--key:${token("v-neg")}"></i>bearish</span><span><i class="v-key" style="--key:${token("v-mid")}"></i>neutral</span><span><i class="v-key" style="--key:${token("v-pos")}"></i>bullish</span><span>Colour is full from ±0.6. The outlined column is the month shown.</span></p>
    <p class="v-source">${esc(d.note)}</p>
  </section>`;
  const q = (s) => el.querySelector(s);
  const chart = bars(q("[data-bars]"), {
    label: "Factor contributions to each market's bias score", rows, parts, domain: [-1, 1],
    frames: d.frames.map((f) => d.markets.map((m) => d.groups.map((g) => f.contrib[m.id][g.id] ?? null))),
    totals: d.frames.map((f) => d.markets.map((m) => f.scores[m.id])),
    // A market picked here opens on the Board, at what is driving it today.
    onPick: parent !== window ? (ri) => parent.postMessage({ mtviz: "market", id: d.markets[ri].id }, location.origin) : null,
  });
  const heat = heatmap(q("[data-heat]"), {
    label: "Bias score by market and month", rows, cols: labels, rowH: 22,
    value: (r, k) => d.frames[k].scores[d.markets[r].id], color: (v) => div((Math.max(-0.6, Math.min(0.6, v)) / 0.6 + 1) / 2),  // full colour from ±0.6, past the very bullish/bearish line
    fmt: (v) => `${signed(v)} (${word(v)})`, tick: (k) => labels[k],
  });
  const frame = (i, f) => {
    chart.show(i, f); heat.show(i);
    if (!i) { q("[data-why]").textContent = `${labels[i]}: the first month in this replay.`; return; }
    const now = d.frames[i], before = d.frames[i - 1];
    const moves = d.markets.map((m) => {
      const delta = now.scores[m.id] - before.scores[m.id];
      const by = d.groups.map((g) => [g.label, (now.contrib[m.id][g.id] || 0) - (before.contrib[m.id][g.id] || 0)])
        .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))[0];
      return { m, delta, by };
    }).filter((x) => Math.abs(x.delta) >= 0.005).sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta)).slice(0, 3);
    q("[data-why]").textContent = moves.length
      ? `${labels[i]}, against ${labels[i - 1]}: ` + moves.map(({ m, delta, by }) => `${m.label} ${signed(delta)} to ${word(now.scores[m.id])}, mostly ${by[0].toLowerCase()} (${signed(by[1])})`).join("; ") + "."
      : `${labels[i]}: no market's score changed from ${labels[i - 1]}.`;
  };
  players.push(player(q("[data-player]"), { labels, onFrame: frame, fps: 3, name: "month" }));
}

// ---------- boot ----------

// The terminal says when it has new data; reload once the frames built for that data are in place.
addEventListener("message", (e) => {
  if (e.source !== parent || e.origin !== location.origin || e.data?.mtviz !== "refresh") return;
  const file = view === "bias" ? "bias_history.json" : "yield_curve.json";
  let tries = 0;
  const check = async () => {
    try { if ((await data(file)).built_for === e.data.for) return location.reload(); } catch { /* not there yet */ }
    if (++tries < 36) setTimeout(check, 5000);  // locally the frames build a little after the snapshot; give it three minutes
  };
  check();
});

(async () => {
  await ({ curve, bias }[view] || curve)(root);
  // Tell the terminal how tall this page is, so its frame shows everything without a second scrollbar.
  const tell = () => parent !== window && parent.postMessage({ mtviz: "height", h: Math.ceil(document.body.getBoundingClientRect().height) }, location.origin);
  new ResizeObserver(tell).observe(document.body);
  tell();
})();
