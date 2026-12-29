# USA Rainfall Totals

`site/` is a plain web page. `update.py` fills `site/data/` with rainfall for the
last 24 hours, 7 days, 30 days and year to date, from NOAA's free MRMS archive
(https://registry.opendata.aws/noaa-mrms-pds/).

    pip install -r requirements.txt
    python update.py
    python -m http.server -d site

`state/` holds the running year total. Without it the next run re-reads the whole
year, which takes about four minutes. `.github/workflows/update.yml` runs the
update every hour and sends `site/` to the Cloudflare Pages project `usarainfalltotals`.
It needs two repository secrets: `CLOUDFLARE_API_TOKEN` (Account, Cloudflare Pages,
Edit) and `CLOUDFLARE_ACCOUNT_ID`.

Town and ZIP locations come from the `zipcodes` npm package (BSD). State outlines
in `states.json` come from the `us-atlas` npm package (ISC), built on Census data.

`pages.py` writes a page for each of the 500 cities in `cities.json`, one for each
state, and `cities/`. They are rebuilt on every run, so don't edit them by hand;
`pick_cities.py` chose the cities. Set `SITE_URL` (such as https://example.com)
when running `update.py` to also write `sitemap.xml`, `robots.txt` and canonical links.
City positions and populations come from GeoNames (CC BY 4.0) through `geonamescache`.

`normals.json` holds each city's normal monthly rain (NOAA 1991-2020), written by
`pick_normals.py`. Alaska, Hawaii and Puerto Rico are left out of the comparison;
the reason is in `pages.py`.

Each state page links to that state's river levels on usariverlevels.com, which links
back. Florida links to floridariverlevels.com until that site forwards to the new one;
then drop the "FL" entry in `river()` in `pages.py`.
