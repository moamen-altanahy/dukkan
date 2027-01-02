/* The dashboard's client script, in TypeScript.
 *
 * scripts/make_dashboard.py writes dashboard/dashboard.html from the star-schema CSV export and
 * inlines the build of this file (ui/dist/dashboard.js) into it. The data is injected by the
 * generator as `var D = {...}`, so D arrives as a global and is declared here, not re-exported.
 */

type Lang = "en" | "ar";

interface Bi { en: string; ar: string }
interface Point { k: string; v: number }
interface Kpi { label: Bi; value: number; fmt: string; hint: Bi }
interface Col { key: string; label: Bi }
type Cell = string | number;

interface DashData {
  slug: string;
  title: Bi;
  sub: Bi;
  measure_label: Bi;
  bars_label: Bi;
  slices_label: Bi;
  series_label: Bi;
  series: Point[];
  bars: Point[];
  slices: Point[];
  kpis: Kpi[];
  table: { cols: Col[]; rows: Cell[][] };
  counts: { fact: number; dims: unknown[] };
}

declare const D: DashData;

interface Strings {
  mark: string; series: string; slices: string; bars: string;
  table: string; lang: string; foot: string;
}

const T: Record<Lang, Strings> = {
  en: {mark: "Dashboard", series: "Over time", slices: "Where it comes from", bars: "Biggest contributors",
       table: "The rows behind it", lang: "العربية",
       foot: "Every figure on this page comes from the project's own database, exported to a star schema as CSV: " +
             D.counts.fact.toLocaleString("en") + " fact rows and " + D.counts.dims.length + " dimension tables. " +
             "No row on this page was written by hand."},
  ar: {mark: "لوحة تحكم", series: "على مدار الفترة", slices: "من فين بتيجي", bars: "أكبر المساهمين",
       table: "الصفوف اللي ورا الأرقام", lang: "English",
       foot: "كل رقم في الصفحة دي جاي من داتابيز المشروع نفسها، متصدّر كـstar schema في صورة CSV: " +
             D.counts.fact.toLocaleString("en") + " صف في الجدول الرئيسي و" + D.counts.dims.length + " جدول أبعاد. " +
             "مفيش صف واحد في الصفحة مكتوب بإيد."}
};

let lang: Lang = "en";
try {
  const s = localStorage.getItem("dash_lang");
  if (s === "ar" || s === "en") lang = s;
} catch (e) { /* storage can be blocked; the page still works in the default language */ }

const COLOURS: string[] = ["#43c2a8", "#eccf75", "#f47c2d", "#369b83", "#e2725b", "#8fb3ff", "#c9a0ff", "#7fe3c8"];

function byId<E extends HTMLElement = HTMLElement>(id: string): E {
  const el = document.getElementById(id);
  if (!el) throw new Error("missing element #" + id);
  return el as E;
}

function ar(n: string): string {
  return String(n).replace(/[0-9]/g, function (d) { return "٠١٢٣٤٥٦٧٨٩"[+d]; });
}
function nf(v: number): string {
  const a = Math.abs(v);
  let out: string;
  if (a >= 1000) out = Math.round(v).toLocaleString("en");
  else if (a >= 100) out = (Math.round(v * 100) / 100).toFixed(2);
  else out = (Math.round(v * 100) / 100).toString();
  return lang === "ar" ? ar(out) : out;
}
function cell(v: Cell | null): string {
  const s = String(v == null ? "" : v);
  if (/^-?[0-9]+\.[0-9]+$/.test(s)) {
    const d = parseFloat(s).toLocaleString("en", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    return lang === "ar" ? ar(d) : d;
  }
  if (/^-?[0-9]+$/.test(s)) return nf(parseFloat(s));
  if (/^[0-9-]{4,}$/.test(s) && lang === "ar") return ar(s);
  return s;
}
function pick(o: Bi | null | undefined): string {
  return (o && (o[lang] || o.en)) || "";
}

function kpis(): void {
  const box = byId("kpis");
  box.innerHTML = "";
  D.kpis.forEach(function (k, i) {
    const d = document.createElement("div");
    d.className = "kpi";
    d.style.animationDelay = (i * 70) + "ms";
    const b = document.createElement("b");
    b.textContent = k.fmt === "pct" ? nf(k.value) + "%" : nf(k.value);
    const s = document.createElement("span");
    s.textContent = pick(k.label) + (pick(k.hint) ? " · " + pick(k.hint) : "");
    d.appendChild(b);
    d.appendChild(s);
    box.appendChild(d);
  });
}

function series(): void {
  const svg = byId("line"), ax = byId("axis");
  svg.innerHTML = "";
  ax.innerHTML = "";
  if (!D.series.length) { byId("h-series").textContent = ""; return; }
  const vals = D.series.map(function (p) { return p.v; });
  const max = Math.max.apply(null, vals), min = 0, n = D.series.length;
  const W = 640, H = 210, pad = 10;
  function X(i: number): number { return n === 1 ? W / 2 : pad + i * (W - pad * 2) / (n - 1); }
  function Y(v: number): number { return H - pad - (v - min) / (max - min || 1) * (H - pad * 2); }
  const pts = D.series.map(function (p, i) { return X(i) + "," + Y(p.v); });
  const defs = '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
    + '<stop offset="0" stop-color="#eccf75" stop-opacity=".32"/><stop offset="1" stop-color="#eccf75" stop-opacity="0"/></linearGradient></defs>';
  const area = defs + '<path class="a" d="M' + pts.join(" L") + " L" + X(n - 1) + "," + H + " L" + X(0) + "," + H + ' Z"/>';
  const path = '<path class="p" d="M' + pts.join(" L") + '"/>';
  const dots = D.series.map(function (p, i) {
    return '<circle cx="' + X(i) + '" cy="' + Y(p.v) + '" r="3" style="animation-delay:' + (600 + i * 40) + 'ms"><title>'
      + p.k + ": " + nf(p.v) + "</title></circle>";
  }).join("");
  svg.innerHTML = area + path + dots;
  const wide = window.innerWidth > 620;
  const step = Math.max(1, Math.round(n / (wide ? 6 : 3)));
  D.series.forEach(function (p, i) {
    const last = i === n - 1, first = i === 0, mid = i % step === 0;
    if (!(first || last || (mid && (wide || i === Math.round((n - 1) / 2))))) return;
    const sp = document.createElement("span");
    if (!wide && !first && !last) sp.className = "mid";
    sp.textContent = p.k;
    ax.appendChild(sp);
  });
}

function slices(): void {
  const box = byId("slices");
  box.innerHTML = "";
  const tot = D.slices.reduce(function (a, b) { return a + b.v; }, 0) || 1;
  D.slices.forEach(function (s, i) {
    const row = document.createElement("div");
    row.className = "slice";
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = COLOURS[i % COLOURS.length];
    const nm = document.createElement("span");
    nm.textContent = s.k;
    const v = document.createElement("span");
    v.className = "v";
    v.textContent = nf(s.v) + " · " + Math.round(s.v / tot * 100) + "%";
    row.appendChild(dot);
    row.appendChild(nm);
    row.appendChild(v);
    box.appendChild(row);
  });
}

function bars(): void {
  const box = byId("bars");
  box.innerHTML = "";
  const max = Math.max.apply(null, D.bars.map(function (b) { return b.v; })) || 1;
  D.bars.forEach(function (b, i) {
    const row = document.createElement("div");
    row.className = "bar";
    const nm = document.createElement("span");
    nm.className = "nm";
    nm.textContent = b.k;
    nm.title = b.k;
    const tr = document.createElement("span");
    tr.className = "track";
    const fl = document.createElement("span");
    fl.className = "fill";
    fl.style.background = "linear-gradient(90deg," + COLOURS[i % COLOURS.length] + ",rgba(255,255,255,.35))";
    tr.appendChild(fl);
    const val = document.createElement("span");
    val.className = "val";
    val.textContent = nf(b.v);
    row.appendChild(nm);
    row.appendChild(tr);
    row.appendChild(val);
    box.appendChild(row);
    setTimeout(function () { fl.style.width = Math.max(3, b.v / max * 100) + "%"; }, 60 + i * 70);
  });
}

function table(): void {
  const th = byId("thead"), tb = byId("tbody");
  th.innerHTML = "";
  tb.innerHTML = "";
  D.table.cols.forEach(function (c) {
    const e = document.createElement("th");
    e.textContent = pick(c.label);
    th.appendChild(e);
  });
  D.table.rows.forEach(function (r, i) {
    const tr = document.createElement("tr");
    tr.style.animationDelay = (i * 40) + "ms";
    r.forEach(function (c) {
      const td = document.createElement("td");
      td.textContent = cell(c);
      tr.appendChild(td);
    });
    tb.appendChild(tr);
  });
}

function apply(): void {
  const two = byId("two"), one = byId("one");
  byId("c-series").style.display = D.series.length < 2 ? "none" : "";
  byId("c-slices").style.display = D.slices.length ? "" : "none";
  two.style.gridTemplateColumns = (D.series.length < 2 || !D.slices.length) ? "1fr" : "";
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  byId("lang").textContent = T[lang].lang;
  byId("mark").textContent = T[lang].mark;
  byId("title").textContent = lang === "ar" ? ar(pick(D.title)) : pick(D.title);
  byId("sub").textContent = lang === "ar" ? ar(pick(D.sub)) : pick(D.sub);
  byId("h-series").innerHTML = T[lang].series + "<em>" + pick(D.measure_label) + "</em>";
  byId("h-slices").textContent = T[lang].slices;
  byId("h-bars").innerHTML = T[lang].bars + "<em>" + pick(D.bars_label) + "</em>";
  byId("h-table").textContent = T[lang].table;
  byId("foot").innerHTML = T[lang].foot;
  kpis(); series(); slices(); bars(); table();
}

byId("lang").addEventListener("click", function () {
  lang = lang === "ar" ? "en" : "ar";
  try { localStorage.setItem("dash_lang", lang); } catch (e) { /* storage can be blocked */ }
  apply();
});
apply();
