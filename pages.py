"""City, state and index pages, written as plain HTML so search engines can read them."""
import json, math, os, shutil
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

HERE = Path(__file__).parent
SITE = HERE / "site"
STATE = HERE / "state"
CITIES = json.loads((HERE / "cities.json").read_text())
PERIODS = ["Last 24 hours", "Last 7 days", "Last 30 days", "Year to date"]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FULL = ("January February March April May June July August September October "
        "November December").split()
# The public address, such as https://example.com. Needed for the sitemap only.
BASE = os.environ.get("SITE_URL", "").rstrip("/")
NOTES = {
    "AK": "Alaska totals often read too high. Checked against 19 gauges for 2026, the typical year total was about 30% above the gauge.",
    "HI": "Hawaii’s rain changes sharply over a few miles, and the wettest slopes can read far too low. In 2026 this estimate showed less than half of what Hilo’s airport gauge recorded.",
}
NOTE = "A gauge in your yard can differ. Checked against 636 rain gauges in the lower 48 for 2026, about half of the year totals were within 10% and three quarters within 20%."


def key(c):
    return c["st"] + "/" + c["slug"]


def spots(name, box, cell):
    """The region's cities with their row and column in its grid."""
    w, s, e, n = box
    return [(c, int((n - c["lat"]) / cell), int((c["lon"] - w) / cell))
            for c in CITIES if w <= c["lon"] < e and s < c["lat"] <= n]


def month_starts(t):
    """First days of the last 12 calendar months, oldest first."""
    today = (t - timedelta(hours=6)).date()
    i = today.year * 12 + today.month - 1
    return [date((i - k) // 12, (i - k) % 12 + 1, 1) for k in range(11, -1, -1)]


def daily(pool, job, name, places, t):
    """Rain per city per day (midnight to midnight Central), kept between runs."""
    ids = [key(c) for c, _, _ in places]
    file, have = STATE / f"daily-{name}.npz", {}
    if file.exists():
        z = np.load(file)
        if list(z["ids"]) == ids:
            have = dict(zip((str(d) for d in z["days"]), z["mm"]))
    first, last = month_starts(t)[0], (t - timedelta(hours=6)).date()
    days = [str(first + timedelta(days=i)) for i in range((last - first).days)]
    todo = [d for d in days if d not in have]
    cells = [(r, k) for _, r, k in places]
    ends = [datetime.fromisoformat(d).replace(tzinfo=timezone.utc) + timedelta(days=1, hours=6) for d in todo]
    for d, v in zip(todo, pool.map(job, [(name, 24, e, cells) for e in ends])):
        have[d] = v
    mm = np.array([have[d] for d in days], "float32").reshape(len(days), len(ids))
    tmp = STATE / f"daily-{name}.tmp.npz"
    np.savez_compressed(tmp, ids=ids, days=np.array(days), mm=mm)
    tmp.replace(file)
    return days, mm


def months(t, days, mm, ytd):
    """(label, year, mm, is it unfinished) for the last 12 months of one city."""
    starts, out = month_starts(t), []
    for m in starts:
        v = [x for d, x in zip(days, mm) if d.startswith(f"{m:%Y-%m}") and not math.isnan(x)]
        out.append([m.month - 1, m.year, sum(v), m == starts[-1]])
    # Today's rain so far is in the year total but not yet a whole day.
    this_year = str(starts[-1].year)
    whole = sum(x for d, x in zip(days, mm) if d.startswith(this_year) and not math.isnan(x))
    out[-1][2] += max(0, ytd - whole)
    return out


def inches(mm, unit=False):
    if mm is None:
        return "No data"
    v = mm / 25.4
    s = "0" if v <= 0 else "<0.01" if v < .01 else f"{v:.2f}" if v < 100 else f"{v:.1f}"
    return s + (" inches" if unit else "")


def clock(t, tz):
    d = t.astimezone(ZoneInfo(tz))
    return f"{FULL[d.month - 1]} {d.day}, {d.year} at {d.hour % 12 or 12} {'AM' if d.hour < 12 else 'PM'} {d:%Z}"


def miles(a, b):
    x = math.radians(a["lon"] - b["lon"]) * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return 3959 * math.hypot(x, math.radians(a["lat"] - b["lat"]))


def page(path, depth, title, about, body):
    up = "../" * depth
    canon = f'<link rel="canonical" href="{BASE}/{path}">\n' if BASE else ""
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{escape(title)} | USA Rainfall Totals</title>
<meta name="description" content="{escape(about)}">
<meta name="viewport" content="width=device-width,initial-scale=1">
{canon}<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Semi+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap">
<link rel="manifest" href="{up}manifest.webmanifest">
<link rel="icon" href="{up}favicon.png">
<link rel="apple-touch-icon" href="{up}icon-180.png">
<meta name="apple-mobile-web-app-title" content="Rainfall">
<meta name="theme-color" content="#ffd42e">
<link rel="stylesheet" href="{up}style.css">
</head><body>
{body.replace('{up}', up)}
</body></html>
"""
    out = SITE / path / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)


def tubes(mm):
    steps, out = (1, 2, 4, 10, 20, 40, 100, 200, 400, 800), []
    for label, v in zip(PERIODS, mm):
        inch = (v or 0) / 25.4
        top = next(s for s in steps if s * .95 >= inch)
        ticks = "".join(
            f'<span class="tick{" wet" if inch / top > f else ""}" style="bottom:{f * 100:g}%">{top * f:g}</span>'
            for f in (.25, .5, .75) if abs(inch / top - f) >= .05)
        out.append(
            f'<div class="tube"><div class="glass" aria-hidden="true"><div class="fill" style="height:{inch / top * 100:.1f}%"></div>{ticks}</div>'
            f'<div><p class="name">{label}</p><span class="num">{escape(inches(v))}</span>'
            f'<span class="unit">{"" if v is None else "inches"}</span></div></div>')
    return '<div class="tubes">' + "".join(out) + "</div>"


def table(rows, first):
    head = "".join(f'<th scope="col">{h}</th>' for h in (first, "24 hours", "7 days", "30 days", "This year"))
    body = "".join(f'<tr><th scope="row">{name}</th>' + "".join(f"<td>{escape(inches(v))}</td>" for v in mm) + "</tr>"
                   for name, mm in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def chart(ms, city):
    top = max(m[2] for m in ms) or 1
    cols = "".join(
        f'<li{" class=now" if now else ""}><span class="v">{v / 25.4:.1f}</span>'
        f'<i style="height:{v / top * 160:.0f}px"></i><span>{MONTHS[m]}</span></li>' for m, y, v, now in ms)
    return f'<ol class="months" aria-label="Inches of rain each month in {escape(city)}">{cols}</ol>'


def story(c, mm, ms, near):
    year = ms[-1][1]
    out = []
    done = [m for m in ms if m[1] == year and not m[3]]
    if mm[3] is not None:
        out.append(f"{c['name']} has had {inches(mm[3], True)} of rain and melted snow so far in {year}.")
    if len(done) >= 2:
        wet, dry = max(done, key=lambda m: m[2]), min(done, key=lambda m: m[2])
        out.append(f"The wettest full month was {FULL[wet[0]]}, with {inches(wet[2], True)}, and the driest was {FULL[dry[0]]}, with {inches(dry[2], True)}.")
    known = [n for n in near if n[1][3] is not None]
    if mm[3] is not None and known:
        less = sum(n[1][3] < mm[3] for n in known)
        n = len(known)
        if less + sum(o[1][3] > mm[3] for o in known) < n:
            pass                           # ties, as in a dry first week of January
        elif less in (0, n):
            out.append(f"All {n} nearby cities below have had {'less' if less else 'more'} this year.")
        else:
            out.append(f"{less} of the {n} nearby cities below {'has' if less == 1 else 'have'} had less this year.")
    return " ".join(out)


def build(t, data):
    """data maps a city's key to (its four totals in mm, its last 12 months)."""
    old = STATE / "page-folders.json"
    if old.exists():                       # folders written by the last run
        for d in json.loads(old.read_text()):
            shutil.rmtree(SITE / d, ignore_errors=True)
    states = defaultdict(list)
    for c in CITIES:
        states[c["state"]].append(c)
    foot = '<footer class="in"><p>{note} Snow counts as the water it melts to. Rainfall estimates are made from <a href="https://registry.opendata.aws/noaa-mrms-pds/">NOAA radar and gauge data</a>. NOAA does not endorse this site. City locations are from <a href="https://www.geonames.org/">GeoNames</a>. <a href="{up}privacy/">Privacy</a></p></footer>'
    urls = [""]
    for state, cities in states.items():
        slug, st = cities[0]["stateSlug"], cities[0]["st"]
        note = foot.replace("{note}", NOTES.get(st, NOTE if st != "PR" else "A gauge in your yard can differ, most of all after spotty storms and in mountains."))
        for c in cities:
            mm, ms = data[key(c)]
            near = [(o, data[key(o)][0], miles(c, o)) for o in
                    sorted((o for o in CITIES if o is not c), key=lambda o: miles(c, o))[:5]]
            rows = [(f"<b>{escape(c['name'])}</b>", mm)] + [
                (f'<a href="{{up}}{o["stateSlug"]}/{o["slug"]}/">{escape(o["name"])}, {o["st"]}</a> <small>{d:.0f} mi</small>', v)
                for o, v, d in near]
            years = sorted({m[1] for m in ms})
            when = str(years[0]) if len(years) == 1 else f"{MONTHS[ms[0][0]]} {years[0]} to {MONTHS[ms[-1][0]]} {years[1]}"
            body = f"""<header><div class="in">
<nav><a href="{{up}}">USA Rainfall Totals</a> / <a href="{{up}}cities/">Cities</a> / <a href="../">{state}</a></nav>
<h1>Rain in {escape(c['name'])}, {st}</h1>
<p class="when">Totals run through {clock(t, c['tz'])}.</p>
{tubes(mm)}
</div></header>
<main><section class="in"><h2>Rain by month, {when}</h2>
<p>{escape(story(c, mm, ms, near))}</p>
{chart(ms, c['name'])}
<p class="small">Inches. {FULL[ms[-1][0]]} is still under way.</p></section>
<section class="in"><h2>{escape(c['name'])} and nearby cities</h2>
{table(rows, "Inches")}</section></main>
{note}"""
            page(f"{slug}/{c['slug']}/", 2, f"{c['name']}, {st} rainfall totals: 24 hours, 7 days, 30 days, year to date",
                 f"Rain in {c['name']}, {state}: {inches(mm[0], True)} in the last 24 hours, {inches(mm[1])} in 7 days, {inches(mm[2])} in 30 days and {inches(mm[3])} so far this year.", body)
            urls.append(f"{slug}/{c['slug']}/")
        rows = [(f'<a href="{c["slug"]}/">{escape(c["name"])}</a>', data[key(c)][0]) for c in cities]
        known = [c for c in cities if data[key(c)][0][3] is not None]
        lead = ""
        if len(known) > 1:
            wet, dry = (f(known, key=lambda c: data[key(c)][0][3]) for f in (max, min))
            lead = (f"<p>Of these {len(known)} cities, {escape(wet['name'])} has had the most rain this year, {inches(data[key(wet)][0][3], True)}, "
                    f"and {escape(dry['name'])} the least, {inches(data[key(dry)][0][3], True)}.</p>")
        body = f"""<header><div class="in">
<nav><a href="{{up}}">USA Rainfall Totals</a> / <a href="{{up}}cities/">Cities</a></nav>
<h1>Rain in {state}</h1>
<p class="when">Totals run through {clock(t, cities[0]['tz'])}.</p>
</div></header>
<main><section class="in">{lead}
{table(rows, "Inches")}</section></main>
{note}"""
        page(f"{slug}/", 1, f"{state} rainfall totals by city", f"Rain in the last 24 hours, 7 days, 30 days and year to date for {len(cities)} {'place' if len(cities) == 1 else 'places'} in {state}.", body)
        urls.append(f"{slug}/")
    groups = "".join(
        f'<div><h2><a href="{{up}}{cs[0]["stateSlug"]}/">{s}</a></h2><p>' +
        ", ".join(f'<a href="{{up}}{c["stateSlug"]}/{c["slug"]}/">{escape(c["name"])}</a>' for c in cs) + "</p></div>"
        for s, cs in states.items())
    page("cities/", 1, "Rainfall totals by city and state", f"Rainfall pages for {len(CITIES)} US cities, grouped by state.",
         f"""<header><div class="in"><nav><a href="{{up}}">USA Rainfall Totals</a></nav>
<h1>Rain by city</h1><p class="when">{len(CITIES)} cities. For any other town or ZIP code, <a href="{{up}}">search here</a>.</p></div></header>
<main class="in groups">{groups}</main>
<footer class="in"><p>City locations are from <a href="https://www.geonames.org/">GeoNames</a>. <a href="{{up}}privacy/">Privacy</a></p></footer>""")
    page("privacy/", 1, "Privacy", "What USA Rainfall Totals does and does not collect.", (HERE / "privacy.html").read_text())
    urls.append("privacy/")
    urls.append("cities/")
    (SITE / "cities.json").write_text(json.dumps(
        [[c["name"] + ", " + c["st"], c["lat"], c["lon"], f"{c['stateSlug']}/{c['slug']}/"] for c in CITIES],
        ensure_ascii=False).replace("], [", "],\n["))
    if BASE:
        (SITE / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "".join(f"<url><loc>{BASE}/{u}</loc><lastmod>{t:%Y-%m-%d}</lastmod></url>\n" for u in urls) + "</urlset>\n")
        (SITE / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {BASE}/sitemap.xml\n")
    old.write_text(json.dumps(sorted({c["stateSlug"] for c in CITIES} | {"cities", "privacy"})))
    print(len(urls), "page addresses")
