"""Finds normal monthly rain for each city and writes normals.json.

Uses NOAA's 1991-2020 US Climate Normals from the closest weather station within
15 miles that has all 12 months. Run again only if cities.json changes.
"""
import csv, io, json, math, re, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
BUCKET = "https://noaa-normals-pds.s3.amazonaws.com"
FOLDER = "normals-monthly/1991-2020/access/"
STATIONS = "https://noaa-ghcn-pds.s3.amazonaws.com/ghcnd-stations.txt"
REACH = 15


def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read().decode()


def miles(a, b):
    x = math.radians(a[1] - b[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 3959 * math.hypot(x, math.radians(a[0] - b[0]))


def listing():
    ids, after = set(), ""
    while True:
        page = get(f"{BUCKET}/?list-type=2&prefix={FOLDER}&start-after={after}")
        keys = re.findall(r"<Key>([^<]+)", page)
        ids |= {k[len(FOLDER):-4] for k in keys if k.endswith(".csv")}
        if "<IsTruncated>true" not in page:
            return ids
        after = keys[-1]


def monthly(station):
    """Twelve monthly normals in inches, or None if any is missing."""
    rows = list(csv.DictReader(io.StringIO(get(f"{BUCKET}/{FOLDER}{station}.csv"))))
    try:
        v = {int(r["DATE"]): float(r["MLY-PRCP-NORMAL"]) for r in rows}
    except (KeyError, ValueError):
        return None
    v = [v.get(m, -1) for m in range(1, 13)]
    return v if min(v) >= 0 else None


def nearest(city):
    here = (city["lat"], city["lon"])
    near = sorted((miles(here, p), s) for s, (p, _) in places.items()
                  if abs(p[0] - here[0]) < .3 and miles(here, p) <= REACH)
    for d, s in near:
        v = monthly(s)
        if v:
            return dict(station=s, name=places[s][1], miles=round(d, 1), inches=v)


have = listing()
places = {l[:11]: ((float(l[12:20]), float(l[21:30])), l[41:71].strip())
          for l in get(STATIONS).splitlines() if l[:11] in have}
cities = json.loads((HERE / "cities.json").read_text())
with ThreadPoolExecutor(16) as pool:
    found = {f"{c['st']}/{c['slug']}": n for c, n in zip(cities, pool.map(nearest, cities)) if n}
(HERE / "normals.json").write_text(
    "{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in found.items()) + "\n}\n")
print(len(have), "stations;", len(found), "of", len(cities), "cities matched; none for",
      [c["name"] + " " + c["st"] for c in cities if f"{c['st']}/{c['slug']}" not in found])
