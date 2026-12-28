"""Chooses the cities that get their own page and writes cities.json.

Takes the largest US cities, skipping any within 7 miles of a larger one (its
page would show nearly the same rain), with at least five in every state and
Puerto Rico. Run once: pip install geonamescache && python pick_cities.py
"""
import json, math, re, unicodedata
from collections import defaultdict
from pathlib import Path

import geonamescache

HERE = Path(__file__).parent
TOTAL, PER_STATE, APART = 500, 5, 7


def plain(s):
    s = unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s.replace("'", "").replace(".", "")).strip()
    return re.sub(r"^(st|ft|mt) ", lambda m: {"st": "saint ", "ft": "fort ", "mt": "mount "}[m[1]], s)


def miles(a, b):
    x = math.radians(a["lon"] - b["lon"]) * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return 3959 * math.hypot(x, math.radians(a["lat"] - b["lat"]))


gc = geonamescache.GeonamesCache(min_city_population=5000)
states = {k: v["name"] for k, v in gc.get_us_states().items()}
states["PR"] = "Puerto Rico"
postal = {(plain(r.split(",")[1]), r.split(",")[2])
          for r in (HERE / "site" / "places.csv").read_text().splitlines()[1:]}
pool = []
for c in gc.get_cities().values():
    st = "PR" if c["countrycode"] == "PR" else c["admin1code"]
    if c["countrycode"] not in ("US", "PR") or st not in states:
        continue
    name = "New York" if c["name"] == "New York City" else c["name"]
    if (plain(name), st) not in postal or (st == "DC" and name != "Washington"):
        continue
    pool.append(dict(name=name, st=st, state=states[st], slug=plain(name).replace(" ", "-"),
                     stateSlug=plain(states[st]).replace(" ", "-"), lat=round(c["latitude"], 4),
                     lon=round(c["longitude"], 4), tz=c["timezone"], pop=c["population"]))
pool.sort(key=lambda c: -c["pop"])
spaced = []
for c in pool:
    if all(miles(c, o) >= APART for o in spaced):
        spaced.append(c)
count, chosen = defaultdict(int), []
for c in spaced:                        # each state's five largest first
    if count[c["st"]] < PER_STATE:
        count[c["st"]] += 1
        chosen.append(c)
for c in spaced:                        # then the largest left anywhere
    if len(chosen) < TOTAL and c not in chosen:
        count[c["st"]] += 1
        chosen.append(c)
chosen.sort(key=lambda c: (c["state"], c["name"]))
assert len({(c["st"], c["slug"]) for c in chosen}) == len(chosen)
(HERE / "cities.json").write_text(json.dumps(chosen, indent=0, ensure_ascii=False))
print(len(chosen), "cities;", {s: n for s, n in count.items() if n < 5}, "smallest", min(c["pop"] for c in chosen))
