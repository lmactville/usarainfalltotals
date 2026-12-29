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
NORMALS = json.loads((HERE / "normals.json").read_text())
# No "above or below normal" here: the estimates run too far from the gauges in
# Alaska and Hawaii, and too few gauges were available to check Puerto Rico.
UNCOMPARED = {"AK", "HI", "PR"}
# Within this share of normal counts as near normal. Against 2026 gauges, a page
# that said more than this above or below was on the right side 98% of the time.
NEAR = .15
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



def river(st, state, slug):
    """A link to the state's river levels. Puerto Rico has no river page. Florida's is still on its own site."""
    if st == "PR":
        return ""
    url = {"FL": "https://floridariverlevels.com/", "DC": "https://usariverlevels.com/washington-dc"}.get(st, f"https://usariverlevels.com/{slug}")
    name = "Washington, D.C." if st == "DC" else state
    return f'\n<section class="in"><h2>Rivers in {name}</h2>\n<p>See how high the water is now, and which gauges are flooding: <a href="{url}">{name} river levels</a>.</p></section>'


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


def versus(c, t, mm):
    """This year against normal: (normal so far in mm, "above" | "below" | "near"), or None."""
    n = NORMALS.get(key(c))
    if c["st"] in UNCOMPARED or not n or mm[3] is None:
        return None
    d = t - timedelta(hours=6)
    length = ((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
    part = (d.day - 1 + d.hour / 24) / length
    normal = (sum(n["inches"][:d.month - 1]) + n["inches"][d.month - 1] * part) * 25.4
    if normal < 2 * 25.4:                  # too early in the year, or too dry, to judge
        return None
    gap = mm[3] / normal - 1
    return normal, "near" if abs(gap) <= NEAR else "above" if gap > 0 else "below"


def apart(mm):
    """A difference from normal, no more exact than the estimate deserves."""
    v = abs(mm) / 25.4
    s = f"{v:.0f}" if v >= 3 else f"{v:.1f}"
    return f"about {s} inch{'' if s == '1' else 'es'}"


def judged(c, mm, vs):
    normal, side = vs
    if side == "near":
        return f"close to normal, which is {inches(normal, True)} by this date"
    return f"{apart(mm[3] - normal)} {side} normal, which is {inches(normal, True)} by this date"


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


def crumbs(trail):
    """Labels for search engines: where this page sits in the site."""
    if not BASE:
        return ""
    items = [{"@type": "ListItem", "position": i, "name": n, "item": f"{BASE}/{p}"} for i, (n, p) in enumerate(trail, 1)]
    data = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items}
    return f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>\n'


def page(path, depth, title, about, body, trail=()):
    up = "../" * depth
    canon = f"""<link rel="canonical" href="{BASE}/{path}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="USA Rainfall Totals">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(about)}">
<meta property="og:url" content="{BASE}/{path}">
<meta property="og:image" content="{BASE}/share.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
{crumbs((("USA Rainfall Totals", ""), *trail)) if trail else ""}""" if BASE else ""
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


def versus_cell(mm, vs):
    if not vs:
        return "–"
    gap = (mm[3] - vs[0]) / 25.4
    return "near" if vs[1] == "near" else f"{'+' if gap > 0 else '−'}{abs(gap):.{0 if abs(gap) >= 3 else 1}f}"


def table(rows, first, extra=None):
    names = (first, "24 hours", "7 days", "30 days", "This year") + (("From normal",) if extra else ())
    head = "".join(f'<th scope="col">{h}</th>' for h in names)
    body = "".join(f'<tr><th scope="row">{name}</th>' + "".join(f"<td>{escape(inches(v))}</td>" for v in mm)
                   + (f"<td>{extra[i]}</td>" if extra else "") + "</tr>" for i, (name, mm) in enumerate(rows))
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def chart(ms, c):
    normal = None if c["st"] in UNCOMPARED else NORMALS.get(key(c), {}).get("inches")
    top = max([m[2] for m in ms] + [n * 25.4 for n in normal or []]) or 1
    cols = "".join(
        f'<li{" class=now" if now else ""}><div class="bar1">'
        f'<i style="height:{v / top * 160:.0f}px"></i>'
        + (f'<b style="bottom:{normal[m] * 25.4 / top * 160:.0f}px"></b>' if normal else "")
        + f'</div><span>{MONTHS[m]}</span><span class="v">{v / 25.4:.1f}</span>' + (f'<span class="n">{normal[m]:.1f}</span>' if normal else "") + "</li>"
        for m, y, v, now in ms)
    note = "The bar and bold number are what fell. The line and lighter number are normal for the full month." if normal else ""
    return (f'<ol class="months" aria-label="Inches of rain each month in {escape(c["name"])}{", then the normal amount" if normal else ""}">{cols}</ol>'
            f'<p class="small">Inches. {note} {FULL[ms[-1][0]]} is still under way.</p>')


def station(name):
    """NOAA writes station names in capitals; states and directions stay that way."""
    return " ".join(w if len(w) <= 3 and w not in ("FT", "ST", "NEW", "LOS", "SAN", "OAK", "BAY", "LAS", "DES", "RED", "EL", "LA") else w.title() for w in name.split())


def story(c, mm, ms, near, vs):
    year = ms[-1][1]
    out = []
    done = [m for m in ms if m[1] == year and not m[3]]
    if mm[3] is not None:
        out.append(f"{c['name']} has had {inches(mm[3], True)} of rain and melted snow so far in {year}."
                   + (f" That is {judged(c, mm, vs)}." if vs else ""))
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
                    sorted((o for o in CITIES if o is not c and miles(c, o) < 300), key=lambda o: miles(c, o))[:5]]
            rows = [(f"<b>{escape(c['name'])}</b>", mm)] + [
                (f'<a href="{{up}}{o["stateSlug"]}/{o["slug"]}/">{escape(o["name"])}, {o["st"]}</a> <small>{d:.0f} mi</small>', v)
                for o, v, d in near]
            vs = versus(c, t, mm)
            n = NORMALS.get(key(c))
            source = (f'<p class="small">We don’t compare {state} with normal, because we couldn’t confirm that these estimates are close enough to its rain gauges.</p>'
                      if st in UNCOMPARED else
                      f'<p class="small">Normal is the 1991–2020 average from NOAA’s station {escape(station(n["name"]))}, {n["miles"]:g} miles from the city center.</p>'
                      if n else "")
            years = sorted({m[1] for m in ms})
            when = str(years[0]) if len(years) == 1 else f"{MONTHS[ms[0][0]]} {years[0]} to {MONTHS[ms[-1][0]]} {years[1]}"
            body = f"""<header><div class="in">
<nav><a href="{{up}}">USA Rainfall Totals</a> / <a href="{{up}}cities/">Cities</a> / <a href="../">{state}</a></nav>
<h1>Rain in {escape(c['name'])}, {st}</h1>
<p class="when">Totals run through {clock(t, c['tz'])}.</p>
{tubes(mm)}
</div></header>
<main><section class="in"><h2>Rain by month, {when}</h2>
<p>{escape(story(c, mm, ms, near, vs))}</p>
{chart(ms, c)}
{source}</section>
<section class="in"><h2>{escape(c['name'])} and nearby cities</h2>
{table(rows, "Inches")}</section></main>
{note}"""
            year = ms[-1][1]
            page(f"{slug}/{c['slug']}/", 2, f"{c['name']}, {st} rainfall {year}: last 24 hours, 30 days and " + ("vs normal" if vs else "year to date"),
                 f"{c['name']}, {state} has had {inches(mm[3], True)} of rain so far in {year}" + (f", {judged(c, mm, vs)}" if vs else "")
                 + f". Last 24 hours: {inches(mm[0])}. 7 days: {inches(mm[1])}. 30 days: {inches(mm[2])}.", body,
                 (("Cities", "cities/"), (state, f"{slug}/"), (c["name"], f"{slug}/{c['slug']}/")))
            urls.append(f"{slug}/{c['slug']}/")
        rows = [(f'<a href="{c["slug"]}/">{escape(c["name"])}</a>', data[key(c)][0]) for c in cities]
        sides = {c["slug"]: versus(c, t, data[key(c)][0]) for c in cities}
        extra = [versus_cell(data[key(c)][0], sides[c["slug"]]) for c in cities] if any(sides.values()) else None
        known = [c for c in cities if data[key(c)][0][3] is not None]
        lead = ""
        if len(known) > 1:
            wet, dry = (f(known, key=lambda c: data[key(c)][0][3]) for f in (max, min))
            lead = (f"<p>Of these {len(known)} cities, {escape(wet['name'])} has had the most rain this year, {inches(data[key(wet)][0][3], True)}, "
                    f"and {escape(dry['name'])} the least, {inches(data[key(dry)][0][3], True)}.</p>")
        judgedcount = [v[1] for v in sides.values() if v]
        if len(judgedcount) > 1:
            tally = [f"{judgedcount.count(k)} {'is' if judgedcount.count(k) == 1 else 'are'} {w}" for k, w in (("above", "above normal"), ("near", "close to normal"), ("below", "below normal")) if judgedcount.count(k)]
            lead += (f"<p>Compared with a normal year to this date, {', '.join(tally[:-1]) + ' and ' if len(tally) > 1 else ''}{tally[-1]}. "
                     "Close to normal means within 15%.</p>")
        body = f"""<header><div class="in">
<nav><a href="{{up}}">USA Rainfall Totals</a> / <a href="{{up}}cities/">Cities</a></nav>
<h1>Rain in {state}</h1>
<p class="when">Totals run through {clock(t, cities[0]['tz'])}.</p>
</div></header>
<main><section class="in">{lead}
{table(rows, "Inches", extra)}</section>{river(st, state, slug)}</main>
{note}"""
        page(f"{slug}/", 1, f"{state} rainfall totals by city, {(t - timedelta(hours=6)).year}", f"Rain in the last 24 hours, 7 days, 30 days and year to date for {len(cities)} {'place' if len(cities) == 1 else 'places'} in {state}" + (", compared with normal." if extra else "."), body,
             (("Cities", "cities/"), (state, f"{slug}/")))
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
