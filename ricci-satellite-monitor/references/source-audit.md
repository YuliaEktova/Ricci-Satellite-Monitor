# Mandatory source audit (after the main pair)

## Run available API routes automatically

`satellite_monitor.py` runs `source_audit.py` after the primary image and alternate selection. Re-run just the audit if necessary:

```bash
python3 scripts/source_audit.py --main-report PATH/report.json --out PATH/source_audit.json
```

The audit requests the exact selected UTC acquisition days and the user AOI. Read both `report.json` and `source_audit.json`. Every API result must be distinguished from actual imagery, and every pending browser task must be resolved by a live attempt, or marked as blocked with the specific reason. Do not allow the Python process's exit code to substitute for completing the browser phase.

| Source | Automatic action | Follow-up when available |
|---|---|---|
| Earth Search, CDSE, Microsoft | Sentinel-2 catalog/eligible RGB from previous workflow; Landsat 8/9 via Earth Search/Microsoft | Verify actual crops; CDSE catalog only unless authorized asset access |
| USGS EarthExplorer | Landsat via above catalogs | Check official EarthExplorer search and browse; if account wall, report |
| Sentinel-1 | Exact-day CDSE GRD and Microsoft RTC catalog | If an authorized suitable radar raster exists, preview separately with polarization and resolution; no optical claim |
| Esri World Imagery Wayback | Public version list, capture metadata for target coordinate (bounded 24 releases; partial errors recorded) | Check local changes, capture date and source at zoom. Release date is not acquisition date. Show only permitted attributed previews |
| Google Earth | Browser follow-up required | Historical imagery; choose dates and zoom; single date vs date range/mosaic; no extraction beyond permitted display |
| Yandex Maps | Browser follow-up required | Satellite layer, zoom and look for capture date. Undated imagery is a context reference only |
| PlanetScope / SkySat | Separate exact-day Data API search, authorized thumbnails when available | Use Planet Explorer / Insights preview, select scene and zoom to requested site, check actual acquisition date, item type, origin, entitlement |
| Vantor (Maxar) | Discovery API with authorized key if present | Official archive/discovery preview; verify entitlement, actual capture date and source |
| Airbus OneAtlas | Living Library OpenSearch, token when authorized | Public workspace/catalog preview; unauthenticated empty result is inconclusive; verify account coverage |
| BlackSky | Browser follow-up required | Official Spectra access; search archive/previews if permitted; report observed sign-in or entitlement barrier |
| Roscosmos / SCANEX | Browser follow-up required | Official permitted imagery catalog/preview; report access barriers |

Use current official docs if an API changes. The script does not use passwords or issue orders. Existing authorized credentials, if genuinely available, can be supplied securely as environment variables `PLANET_API_KEY`, `MAXAR_API_KEY`, `AIRBUS_ACCESS_TOKEN`; do not ask users to paste secrets in chat or publish them. Unauthenticated requests are allowed where supported; record a 401/403 as an observed access barrier. A commercial catalog match does not imply a downloadable raster. Planet whole-scene thumbnails are downloaded only from the documented advertised endpoint with authorized credentials, maximum 3 per product/date, and remain unverified site crops. Do not confuse display zoom with native resolution.

## Browser phase and evidence

For every pending source, try the relevant official page or approved API route with the AOI and exact dates. Open the map/scene where possible, zoom to the AOI, read date/attribution, inspect data coverage and accessible preview. Search/preview first, not order or purchase. If the site supports free legitimate preview, use it under the provider terms; use existing authenticated account or request legitimate signup when necessary and authorized. Never create fictitious identities or cycle trials. The 30-day Planet trial docs limit custom AOI orders; the actual accessible preview must be tested separately.

Record per source and date: method, evidence URL (without credentials or signed parameters), status, actual capture date or unknown, provider/platform, resolution if verified, preview or local asset access, and error/reason. Use status categories: exact image obtained; exact catalog match only; dated preview; other-date or undated reference; no exact match in checked catalog; partial result; auth required; access denied; unavailable browser/network; error. A homepage is not an AOI check. If a browser isn't provided, mark pending checks explicitly as unavailable rather than fabricating. Continue across all sources even when one fails. Before finalizing, reconcile every browser task in the audit; no silently skipped rows.

Save the observed rows as a local JSON array (fields `source`, `date`, `status`, `evidence`, plus `capture_date` for exact-date matches). Merge/check the ledger before delivery:
```bash
python3 scripts/source_audit.py --out PATH/source_audit.json --browser-results PATH/browser_results.json
```
The merge validates every source/date, rejects duplicate or unsupported statuses and mismatched exact dates, and leaves incomplete coverage pending. A documented access blocker is not a successful search. Use status codes from `BROWSER_STATUSES` in the script. Save the browser results locally, not in the repository.

Compare by actual image origin. Different mirrors of ESA Sentinel-2 are one source; physical acquisition duplicates never qualify. Same-origin independent overpass qualifies only for a separate cloud-quality comparison with measured local difference. A different imagery origin qualifies only if the actual site/date and rights are verified. Undated or out-of-date images can be displayed only as clearly separate reference context. Radar is supplementary and not a color photograph. Attribute all images and keep commercial previews private unless authorized to distribute.

## Primary references
- Planet [Search and Preview](https://docs.planet.com/platform/get-started/access-data/search-and-preview/), [Items and Assets](https://docs.planet.com/develop/apis/data/items/), [Trial](https://docs.planet.com/guides/create-a-trial-account/)
- [Esri Wayback metadata](https://github.com/Esri/wayback-core)
- [Vantor Discovery search](https://developers.maxar.com/docs/discovery/guides/VantorCatalogSearchTutorial)
- [Airbus OneAtlas search](https://api.oneatlas.airbus.com/guides/oneatlas-data/g-search/index.html)
- [Google Earth acquisition dates](https://support.google.com/earth/answer/6327779)
