#!/usr/bin/env python3
"""Build a one-file dashboard from a project's own star-schema export.

Every figure on the page comes from data/star/*.csv, which scripts/export_star.py wrote out of the
project's database. Nothing is typed in by hand: the counts printed in the footer are counted from
the same files, and tests/test_dashboard.py fails if the page and the CSVs disagree.

    python3 scripts/make_dashboard.py            # writes dashboard/dashboard.html

The page is a single file with no CDN and no build step, so the same file is the live route and the
static mirror on GitHub Pages.
"""
import csv, json, os, sys
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAR = os.path.join(ROOT, "data", "star")
SPEC = os.path.join(ROOT, "dashboard", "spec.json")
OUT = os.path.join(ROOT, "dashboard", "dashboard.html")


def rows(name):
    with open(os.path.join(STAR, name), newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _cell(v, col, money_scale):
    """A timestamp is shown as its day; the time of day is noise in a table of figures."""
    if isinstance(v, str) and len(v) >= 19 and v[10:11] in ("T", " "):
        return v[:10]
    """A money column is shown in pounds with two decimals; everything else is left as stored."""
    if money_scale != 1 and str(col).endswith("_cents"):
        try:
            return "%.2f" % (float(v) * money_scale)
        except (TypeError, ValueError):
            return v
    return v


def label_for(spec, key, lang):
    return (spec.get("labels", {}).get(key) or {}).get(lang) or key


def joiner(spec_part):
    """{file, on, label} -> {key: label}. Lets a bar be 'Arsenal' instead of club_id 33."""
    j = (spec_part or {}).get("join")
    if not j:
        return None
    return {r[j["on"]]: r[j["label"]] for r in rows(j["file"])}


def build(spec):
    fact = rows(spec["fact"])
    money_scale = float(spec.get("scale", 1))

    count_mode = spec.get("measure") == "__count__"

    def val(r, col):
        """A table with no money column still has a shape: count its rows."""
        if count_mode or col == "__count__":
            return 1.0
        return num(r.get(col))

    def scaled(col, v):
        """Cents in the database become pounds on the page, for every money column, not just one."""
        return v * money_scale if money_scale != 1 and str(col).endswith("_cents") else v
    measure = spec["measure"]
    scale = float(spec.get("scale", 1))
    date_key = spec.get("date_key")
    months = rows("dim_date.csv") if date_key and os.path.exists(os.path.join(STAR, "dim_date.csv")) else []
    month_of = {r["date_key"]: "%s-%02d" % (r.get("year", ""), int(num(r.get("month_num", 0)))) for r in months}

    series = OrderedDict()
    by_date = spec.get("series_by") == "date"
    for r in fact:
        if by_date:
            k = str(r.get(date_key, "") or "")
            if len(k) >= 10 and (k[10:11] == "T" or k[10:11] == " "):
                k = k[:10]
        else:
            k = month_of.get(r.get(date_key), "") if date_key else ""
        if k:
            series[k] = series.get(k, 0.0) + scaled(measure, val(r, measure))
    series = [{"k": k, "v": v} for k, v in sorted(series.items())]

    bars_spec = spec.get("bars") or {}
    bars = []
    if bars_spec:
        bmap = joiner(bars_spec) or {}
        agg = {}
        for r in fact:
            key = bmap.get(r.get(bars_spec["dim"]), r.get(bars_spec["dim"], ""))
            agg[key] = agg.get(key, 0.0) + scaled(bars_spec.get("value", measure), val(r, bars_spec.get("value", measure)))
        top = sorted(agg.items(), key=lambda kv: -kv[1])[: int(bars_spec.get("top", 8))]
        bars = [{"k": k, "v": v} for k, v in top]

    slices_spec = spec.get("slices") or {}
    slices = []
    if slices_spec:
        smap = joiner(slices_spec) or {}
        agg = {}
        for r in fact:
            key = smap.get(r.get(slices_spec["col"]), r.get(slices_spec["col"], ""))
            agg[key] = agg.get(key, 0.0) + scaled(slices_spec.get("value", measure), val(r, slices_spec.get("value", measure)))
        slices = [{"k": k, "v": v} for k, v in sorted(agg.items(), key=lambda kv: -kv[1])]

    table_spec = spec.get("table") or {}
    table = {"cols": [], "rows": []}
    if table_spec:
        cols = table_spec["cols"]
        table["cols"] = [{"key": c, "label": {lang: label_for(spec, c, lang) for lang in ("en", "ar")}} for c in cols]
        sort_col = table_spec.get("sort", measure)
        if any(r.get(sort_col) for r in fact) and all(num(r.get(sort_col)) == 0 for r in fact if r.get(sort_col)):
            ordered = sorted(fact, key=lambda r: str(r.get(sort_col) or ""), reverse=True)
        else:
            ordered = sorted(fact, key=lambda r: -num(r.get(sort_col)))
        distinct = table_spec.get("distinct_by")
        if distinct:
            seen, uniq = set(), []
            for r in ordered:
                k = r.get(distinct)
                if k in seen:
                    continue
                seen.add(k)
                uniq.append(r)
            ordered = uniq[: int(table_spec.get("n", 8))]
        tjoins = {c: {r2[j["on"]]: r2[j["label"]] for r2 in rows(j["file"])}
                  for c, j in (table_spec.get("joins") or {}).items()}
        ordered = ordered[: int(table_spec.get("n", 8))]
        table["rows"] = [[_cell(r.get(c, ""), c, money_scale) if c not in tjoins
                          else tjoins[c].get(r.get(c, ""), r.get(c, "")) for c in cols] for r in ordered]

    total = sum(scaled(measure, val(r, measure)) for r in fact)
    kpis = []
    for k in spec["kpis"]:
        if k["kind"] == "count":
            v = len(fact) if k.get("of") in (None, "fact") else len({r.get(k["of"]) for r in fact})
        elif k["kind"] == "sum":
            v = sum(scaled(k.get("col", measure), val(r, k.get("col", measure))) for r in fact)
        elif k["kind"] == "mean":
            vals = [scaled(k.get("col", measure), val(r, k.get("col", measure))) for r in fact]
            v = sum(vals) / len(vals) if vals else 0
        elif k["kind"] == "pctmean":
            vals = [num(r.get(k.get("col", measure))) for r in fact]
            v = (sum(vals) / len(vals) * 100) if vals else 0
        elif k["kind"] == "ratio":
            n = sum(1 for r in fact if num(r.get(k["col"])) > 0)
            v = (n / len(fact) * 100) if fact else 0
        else:
            v = 0
        kpis.append({"label": {lang: (k.get("label") or {}).get(lang, k["kind"]) for lang in ("en", "ar")},
                     "value": v, "fmt": k.get("fmt", "num"), "hint": {lang: (k.get("hint") or {}).get(lang, "") for lang in ("en", "ar")}})

    data = {
        "slug": spec["slug"], "title": spec["title"], "sub": spec["sub"],
        "measure_label": spec["measure_label"],
        "series": series, "bars": bars, "slices": slices, "kpis": kpis, "table": table,
        "bars_label": spec.get("bars_label", {}), "slices_label": spec.get("slices_label", {}),
        "series_label": spec.get("series_label", {}),
        "foot": spec["foot"],
        "counts": {"fact": len(fact), "dims": sorted(f[:-4] for f in os.listdir(STAR) if f.startswith("dim_"))},
    }
    return data


def fmt_js():
    return ""


def render(data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return HTML.replace("__DATA__", payload)


HTML = r"""<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<meta name="description" content="A dashboard built from this project's own database export.">
<style>
  :root{
    --bg:#001419; --panel:#001c22; --panel2:#03292b; --card:#0b2f30;
    --line:rgba(54,155,131,.26); --ink:#f4fbf9; --muted:#93a8a2;
    --gold:#eccf75; --teal:#369b83; --teal2:#43c2a8; --orange:#f47c2d; --red:#e2725b;
  }
  *{box-sizing:border-box}
  body{margin:0;background:
      radial-gradient(900px 520px at 10% 6%, rgba(0,52,55,.85), transparent 62%),
      radial-gradient(800px 520px at 94% 92%, rgba(0,44,47,.6), transparent 60%), var(--bg);
    color:var(--ink);font-family:"Segoe UI",Tahoma,"Noto Naskh Arabic",system-ui,-apple-system,sans-serif;
    font-variant-numeric:tabular-nums;min-height:100vh}
  .wrap{max-width:1280px;margin:0 auto;padding:22px 18px 34px}
  header{display:flex;gap:16px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;margin-bottom:16px}
  .mark{font-weight:800;letter-spacing:.14em;font-size:12px;color:var(--gold);text-transform:uppercase}
  h1{font-size:clamp(20px,2.6vw,29px);margin:4px 0 4px;letter-spacing:-.3px}
  .sub{color:var(--muted);font-size:13px;max-width:62ch;line-height:1.5}
  .btn{background:var(--panel2);color:var(--ink);border:1px solid var(--line);border-radius:9px;
    padding:8px 13px;font:inherit;font-size:13px;cursor:pointer;transition:.18s}
  .btn:hover{border-color:var(--gold);color:var(--gold)}
  .grid{display:grid;gap:14px}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-bottom:14px}
  .kpi{background:linear-gradient(160deg,var(--panel2),var(--panel));border:1px solid var(--line);
    border-radius:14px;padding:13px 15px;opacity:0;transform:translateY(8px);animation:in .5s forwards}
  .kpi b{display:block;font-size:clamp(19px,2.4vw,26px);letter-spacing:-.5px;color:var(--gold)}
  .kpi span{display:block;font-size:11.5px;color:var(--muted);margin-top:5px;line-height:1.35}
  @keyframes in{to{opacity:1;transform:none}}
  .two{grid-template-columns:1.45fr 1fr}
  .one{grid-template-columns:1fr}
  @media(max-width:900px){.two{grid-template-columns:1fr}}
  .card{background:linear-gradient(165deg,var(--panel2),var(--panel));border:1px solid var(--line);
    border-radius:16px;padding:15px 16px 18px}
  .card h2{font-size:13px;margin:0 0 12px;color:var(--ink);font-weight:700;letter-spacing:.02em}
  .card h2 em{font-style:normal;color:var(--muted);font-weight:500;font-size:11.5px;margin-inline-start:8px}
  .bars{display:grid;gap:9px}
  .bar{display:grid;grid-template-columns:minmax(84px,28%) 1fr auto;gap:10px;align-items:center;font-size:12.5px}
  .bar .nm{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .bar .track,.bar .fill{display:block}
  .bar .track{height:11px;background:rgba(255,255,255,.035);border-radius:6px;overflow:hidden}
  .bar .fill{height:100%;width:0;border-radius:6px;background:linear-gradient(90deg,var(--teal),var(--teal2));
    transition:width .9s cubic-bezier(.22,.9,.24,1)}
  .bar .val{color:var(--ink);font-weight:600}
  .line{width:100%;height:210px;display:block}
  .line path.p{fill:none;stroke:var(--gold);stroke-width:2.2;stroke-linecap:round;
    stroke-dasharray:2400;stroke-dashoffset:2400;animation:draw 1.5s .15s forwards}
  .line path.a{fill:url(#g);opacity:0;animation:fade .9s .5s forwards}
  .line circle{fill:var(--gold);opacity:0;animation:fade .5s forwards}
  @keyframes draw{to{stroke-dashoffset:0}}
  @keyframes fade{to{opacity:1}}
  .axis{display:flex;justify-content:space-between;color:var(--muted);font-size:10.5px;margin-top:6px;gap:6px}
  .axis span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  @media(max-width:620px){
    .axis span{font-size:9.5px}
    .axis span.mid{display:none}
  }
  .slice{display:flex;gap:10px;align-items:center;font-size:12.5px;margin-bottom:8px}
  .dot{width:10px;height:10px;border-radius:3px;flex:none}
  .slice .v{margin-inline-start:auto;font-weight:600}
  table{width:100%;border-collapse:collapse;font-size:12px}
  th{text-align:start;color:var(--muted);font-weight:600;padding:6px 8px;border-bottom:1px solid var(--line);font-size:11px;text-transform:uppercase;letter-spacing:.05em}
  td{padding:7px 8px;border-bottom:1px solid rgba(54,155,131,.12);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:220px}
  tbody tr{opacity:0;animation:in .45s forwards}
  footer{margin-top:18px;color:var(--muted);font-size:11.5px;line-height:1.6}
  footer a{color:var(--teal2)}
  html[dir=rtl] .bar .fill{background:linear-gradient(270deg,var(--teal),var(--teal2))}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <div class="mark" id="mark">Dashboard</div>
      <h1 id="title"></h1>
      <p class="sub" id="sub"></p>
    </div>
    <button class="btn" id="lang" type="button">العربية</button>
  </header>

  <div class="grid kpis" id="kpis"></div>

  <div class="grid two" id="two" style="margin-bottom:14px">
    <section class="card" id="c-series">
      <h2 id="h-series"></h2>
      <svg class="line" id="line" viewBox="0 0 640 210" preserveAspectRatio="none"></svg>
      <div class="axis" id="axis"></div>
    </section>
    <section class="card" id="c-slices">
      <h2 id="h-slices"></h2>
      <div id="slices"></div>
    </section>
  </div>

  <div class="grid one" style="margin-bottom:14px">
    <section class="card">
      <h2 id="h-bars"></h2>
      <div class="bars" id="bars"></div>
    </section>
  </div>

  <div class="grid one">
    <section class="card">
      <h2 id="h-table"></h2>
      <div style="overflow-x:auto"><table><thead><tr id="thead"></tr></thead><tbody id="tbody"></tbody></table></div>
    </section>
  </div>

  <footer id="foot"></footer>
</div>
<script>
var D = __DATA__;
/*__DASHBOARD_JS__*/
</script>
</body>
</html>
"""


# The dashboard's client script is TypeScript: ui/src/dashboard.ts, compiled to
# ui/dist/dashboard.js by `npm run build` in ui/. CI typechecks it, rebuilds it and fails if
# either the build or this generated page drifts from the source. A missing build is a loud
# error, not a page with no script in it.
UI_DIST = os.path.join(ROOT, "ui", "dist", "dashboard.js")


def _dashboard_js() -> str:
    try:
        with open(UI_DIST, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError as exc:  # pragma: no cover - CI builds before it generates
        raise SystemExit(
            "ui/dist/dashboard.js is missing: run `npm ci && npm run build` in ui/ first"
        ) from exc


def main():
    spec = json.load(open(SPEC, encoding="utf-8"))
    data = build(spec)
    html = render(data).replace("__TITLE__", data["title"]["en"]).replace("/*__DASHBOARD_JS__*/", _dashboard_js())
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(html)
    print("wrote %s: %d fact rows, %d months, %d bars" % (os.path.relpath(OUT, ROOT), data["counts"]["fact"], len(data["series"]), len(data["bars"])))


if __name__ == "__main__":
    main()
