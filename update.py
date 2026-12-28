"""Builds the rainfall site's data from NOAA's MRMS radar-and-gauge archive.

Every run reads the newest hourly analysis and writes four totals for each
~2 km square of the US into site/data/. The running year-to-date sum is kept in
state/, so only the first run of a year (or a run after a long gap) is slow.

    python update.py            # newest data
    python update.py --at 2026-12-28T18   # a given UTC hour
"""
import argparse, base64, gzip, json, math, os, time, urllib.error, urllib.request, zlib
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import eccodes
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import pages

HERE = Path(__file__).parent
OUT = HERE / "site" / "data"
STATE = HERE / "state"
BUCKET = "https://noaa-mrms-pds.s3.amazonaws.com"

# `box` is the output area: west, south, east, north. `cell` is the output
# square in degrees; it must be a multiple of the source grid's square.
REGIONS = {
    "conus": dict(src="CONUS", box=(-125, 24, -66, 50), cell=0.02),
    "alaska": dict(src="ALASKA", box=(-176, 51, -129, 72), cell=0.04),
    "hawaii": dict(src="HAWAII", box=(-160.6, 18.6, -154.6, 22.6), cell=0.02),
    "pr": dict(src="CARIB", box=(-68, 17.4, -64.4, 18.8), cell=0.02),
}
TILE = 250                       # cells per tile side
UNITS = (0.1, 0.1, 0.1, 0.2)     # mm per stored step, for each period
NODATA = 65535
YEAR_START_HOUR = 6              # 06 UTC is midnight Central time
# Upper edges of the map colours, in inches; the last colour is open-ended.
BINS = [(.01, .1, .25, .5, 1, 2, 3), (.01, .25, .5, 1, 2, 4, 6),
        (.01, 1, 2, 4, 6, 8, 12), (.01, 10, 20, 30, 40, 50, 60)]
COLORS = ["#cfe3f5", "#a5cbec", "#76aee0", "#4a8fd0", "#2a6fb8", "#17508f", "#0b3163"]


def url(src, hours, when):
    p = f"MultiSensor_QPE_{hours:02d}H_Pass2_00.00"
    return f"{BUCKET}/{src}/{p}/{when:%Y%m%d}/MRMS_{p}_{when:%Y%m%d-%H}0000.grib2.gz"


def download(link):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(link, timeout=60) as r:
                return gzip.decompress(r.read())
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
        except (OSError, EOFError, zlib.error):
            pass
        time.sleep(2 ** attempt)
    raise RuntimeError(f"could not download {link}")


def grid(job):
    """One rainfall grid in mm, cut and averaged to the region's output cells.

    Returns None if NOAA has no such file. Cells without data are NaN.
    """
    name, hours, when = job
    reg = REGIONS[name]
    raw = download(url(reg["src"], hours, when))
    if raw is None and hours == 24:        # a missing file: the nearest hour is close enough
        for shift in (-1, 1, -2, 2, -3, 3):
            raw = raw or download(url(reg["src"], hours, when + timedelta(hours=shift)))
    if raw is None:
        return None
    g = eccodes.codes_new_from_message(raw)
    get = lambda k: eccodes.codes_get(g, k)
    ni, nj = get("Ni"), get("Nj")
    step = get("iDirectionIncrementInDegrees")
    lat0 = get("latitudeOfFirstGridPointInDegrees") + step / 2
    lon0 = get("longitudeOfFirstGridPointInDegrees") - 360 - step / 2
    v = eccodes.codes_get_values(g).reshape(nj, ni).astype("float32")
    eccodes.codes_release(g)
    w, s, e, n = reg["box"]
    k = round(reg["cell"] / step)
    rows, cols = shape(name)
    y, x = round((lat0 - n) / step), round((w - lon0) / step)
    if y < 0 or x < 0 or y + rows * k > nj or x + cols * k > ni:
        raise ValueError(f"{name}: output area is outside NOAA's grid")
    v = v[y:y + rows * k, x:x + cols * k]
    ok = v >= 0
    blocks = lambda a: a.reshape(rows, k, cols, k).sum((1, 3), dtype="float32")
    count = blocks(ok)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(count > 0, blocks(np.where(ok, v, 0)) / count, np.nan).astype("float32")


def at_cells(job):
    """One rainfall grid's values at a few (row, column) cells."""
    name, hours, when, cells = job
    g = grid((name, hours, when))
    return [float("nan") if g is None else float(g[c]) for c in cells]


def shape(name):
    w, s, e, n = REGIONS[name]["box"]
    c = REGIONS[name]["cell"]
    return round((n - s) / c), round((e - w) / c)


class Total:
    """A running sum that remembers how many hours each cell really had."""

    def __init__(self, name):
        self.sum = np.zeros(shape(name), "float32")
        self.hours = np.zeros(shape(name), "float32")
        self.span = 0
        self.gaps = []

    def add(self, g, hours, when):
        self.span += hours
        if g is None:
            self.gaps.append(f"{when:%Y-%m-%dT%H}")
            return
        ok = ~np.isnan(g)
        self.sum[ok] += g[ok]
        self.hours += ok * np.float32(hours)

    def result(self):
        """The sum, or NaN where over 10% of the hours are missing."""
        return np.where(self.hours >= 0.9 * self.span, self.sum, np.nan)


def newest_hour(now):
    for back in range(48):
        t = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=back)
        if all(exists(url(r["src"], 24, t)) for r in REGIONS.values()):
            return t
    raise SystemExit("NOAA has published nothing in the last 48 hours")


def exists(link):
    try:
        with urllib.request.urlopen(urllib.request.Request(link, method="HEAD"), timeout=30):
            return True
    except urllib.error.HTTPError as err:
        if err.code in (403, 404):
            return False
        raise


def year_start(t):
    s = datetime(t.year, 1, 1, YEAR_START_HOUR, tzinfo=timezone.utc)
    return s if t > s else s.replace(year=t.year - 1)


def year_to_date(pool, name, t):
    start = year_start(t)
    total, done = Total(name), start
    file = STATE / f"{name}.npz"
    if file.exists():
        z = np.load(file)
        saved = datetime.fromisoformat(str(z["through"]))
        if int(z["year"]) == start.year and saved <= t:
            total.sum, total.hours, total.span = z["sum"], z["hours"], int(z["span"])
            total.gaps, done = [str(x) for x in z["gaps"]], saved
    days = []
    d = done + timedelta(days=1)
    while d <= t:
        days.append(d)
        d += timedelta(days=1)
    for d, g in zip(days, pool.map(grid, [(name, 24, d) for d in days])):
        total.add(g, 24, d)
        done = d
    STATE.mkdir(exist_ok=True)
    tmp = STATE / f"{name}.tmp.npz"
    np.savez_compressed(tmp, year=start.year, through=done.isoformat(), sum=total.sum,
                        hours=total.hours, span=total.span, gaps=np.array(total.gaps, "U13"))
    tmp.replace(file)
    # The hours since the last whole day, from the longest pieces that fit.
    end, left, jobs = t, int((t - done).total_seconds() // 3600), []
    for h in (12, 6, 3, 1):
        while left >= h:
            jobs.append((name, h, end))
            end -= timedelta(hours=h)
            left -= h
    for (_, h, when), g in zip(jobs, pool.map(grid, jobs)):
        total.add(g, h, when)
    return total, start


def recent(pool, name, t):
    """Totals for the last 1, 7 and 30 days, all ending at hour t."""
    days = [t - timedelta(days=i) for i in range(30)]
    total, out = Total(name), []
    for i, (d, g) in enumerate(zip(days, pool.map(grid, [(name, 24, d) for d in days])), 1):
        total.add(g, 24, d)
        if i in (1, 7, 30):
            out.append((total.result(), list(total.gaps)))
    return out


def rings(name):
    """US state outlines that touch the region, as lists of (lon, lat)."""
    w, s, e, n = REGIONS[name]["box"]
    for ring in json.loads((HERE / "states.json").read_text()):
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        if max(xs) > w and min(xs) < e and max(ys) > s and min(ys) < n:
            yield ring


def land(name):
    """True for cells in the US, plus a margin of a few cells at the edges."""
    w, s, e, n = REGIONS[name]["box"]
    c = REGIONS[name]["cell"]
    rows, cols = shape(name)
    im = Image.new("L", (cols, rows))
    draw = ImageDraw.Draw(im)
    for ring in rings(name):
        draw.polygon([((x - w) / c, (n - y) / c) for x, y in ring], fill=255)
    return np.asarray(im) > 0, np.asarray(im.filter(ImageFilter.MaxFilter(7))) > 0


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_tiles(name, layers, near):
    rows, cols = near.shape
    packed = []
    for a, unit in zip(layers, UNITS):
        with np.errstate(invalid="ignore"):
            q = np.clip(np.rint(a / unit), 0, NODATA - 1)
        packed.append(np.where(near & ~np.isnan(a), q, NODATA).astype("<u2"))
    names = []
    for r in range(math.ceil(rows / TILE)):
        for c in range(math.ceil(cols / TILE)):
            cut = (slice(r * TILE, (r + 1) * TILE), slice(c * TILE, (c + 1) * TILE))
            if not near[cut].any():
                continue
            tile = np.full((len(packed), TILE, TILE), NODATA, "<u2")
            for i, a in enumerate(packed):
                part = a[cut]
                tile[i, :part.shape[0], :part.shape[1]] = part
            z = base64.b64encode(zlib.compress(tile.tobytes(), 9)).decode()
            write(OUT / f"{name}-{r}-{c}.json", json.dumps({"z": z}).encode())
            names.append(f"{r}-{c}")
    return names


def write_maps(name, layers, land_mask):
    palette = [0, 0, 0] + [int(c[i:i + 2], 16) for c in COLORS for i in (1, 3, 5)]
    k = max(1, math.ceil(land_mask.shape[1] / 1500))
    for i, a in enumerate(layers):
        with np.errstate(invalid="ignore"):
            idx = np.digitize(np.nan_to_num(a) / 25.4, BINS[i])
        idx = np.where(land_mask, idx, 0).astype("uint8")[::k, ::k]
        im = Image.frombytes("P", idx.shape[::-1], idx.tobytes())
        im.putpalette(palette)
        tmp = OUT / f"map-{name}-{i}.tmp"
        im.save(tmp, "PNG", transparency=0)
        tmp.replace(OUT / f"map-{name}-{i}.png")


def outline(name):
    w, s, e, n = REGIONS[name]["box"]
    size = (e - w) / 700
    parts = []
    for ring in rings(name):
        pts, last = [], None
        for x, y in ring:
            p = (round((x - w) / size, 1), round((n - y) / size, 1))
            if p != last:
                pts.append(p)
            last = p
        if len(pts) > 3:
            parts.append("M" + "L".join(f"{x:g} {y:g}" for x, y in pts))
    return {"w": 700, "h": round((n - s) / size, 1), "d": "".join(parts)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--at", help="UTC hour to build for, such as 2026-12-28T18")
    args = ap.parse_args()
    t = (datetime.fromisoformat(args.at).replace(tzinfo=timezone.utc) if args.at
         else newest_hour(datetime.now(timezone.utc)))
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"through": t.isoformat(), "yearStart": year_start(t).isoformat(),
            "units": UNITS, "nodata": NODATA, "tile": TILE, "bins": BINS,
            "colors": COLORS, "regions": {}}
    cities = {}
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        for name, reg in REGIONS.items():
            began = time.time()
            ytd, _ = year_to_date(pool, name, t)
            parts = recent(pool, name, t) + [(ytd.result(), ytd.gaps)]
            layers = [p[0] for p in parts]
            inside, near = land(name)
            tiles = write_tiles(name, layers, near)
            write_maps(name, layers, inside)
            places = pages.spots(name, reg["box"], reg["cell"])
            days, mm = pages.daily(pool, at_cells, name, places, t)
            for i, (c, row, col) in enumerate(places):
                # Rounded as in the tiles, so a page and the search box agree.
                v = [None if np.isnan(a[row, col]) else float(np.rint(a[row, col] / u)) * u
                     for a, u in zip(layers, UNITS)]
                cities[pages.key(c)] = v, pages.months(t, days, mm[:, i], v[3] or 0)
            meta["regions"][name] = dict(box=reg["box"], cell=reg["cell"], tiles=tiles,
                                         gaps=[p[1] for p in parts], outline=outline(name))
            print(f"{name}: {len(tiles)} tiles, gaps {[len(p[1]) for p in parts]}, "
                  f"{time.time() - began:.0f}s", flush=True)
    write(OUT / "meta.json", json.dumps(meta, separators=(",", ":")).encode())
    pages.build(t, cities)
    print("built for", t.isoformat())


if __name__ == "__main__":
    main()
