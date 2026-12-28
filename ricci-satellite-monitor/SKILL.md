---
name: ricci-satellite-monitor
description: Find dated satellite imagery for a property, warehouse, development site, land parcel or coordinates and compare the latest usable acquisition with a roughly six-month-old acquisition. Use for checking construction progress, historical imagery, fresh satellite photographs, Planet or Copernicus errors, or requests to search satellite archives automatically.
---

# Ricci Satellite Monitor

## Required deliverable

By default, return **two actual satellite image crops**, not a map baselayer or thumbnail:

1. **LEFT — АРХИВНЫЙ СНИМОК (~6 МЕСЯЦЕВ НАЗАД)**: nearest usable acquisition to six calendar months before the selected recent acquisition. Show target date and deviation in days.
2. **RIGHT — АКТУАЛЬНЫЙ СНИМОК**: most recent usable acquisition.

Always display the main comparison directly in the answer, chronologically left to right, at the same requested ground extent and orientation. Embed the two individual main images directly in the answer as well, archive first, recent second. Provide separate clickable links to the comparison and each actual image. Use verified saved file paths and the available file-delivery mechanism; do not merely give links if inline image display is supported. Never label an image using the search/download date. If a date or image cannot be verified, label it unavailable; do not silently substitute. For a requested custom historical date, say so explicitly.

After the main images, add a separate **АЛЬТЕРНАТИВНЫЕ СНИМКИ** section. Automatically search the exact UTC calendar days of the selected main acquisitions (not the target dates or adjacent days), for independent acquisitions from other satellites and available providers. Show available alternative images directly, individually linked and in ascending acquisition date/time order, including cloudy ones with a prominent warning. Do not treat different catalog copies of the same acquisition as separate observations. If none are available on a date, explicitly say so and distinguish no matching acquisitions, inaccessible assets, and failed/partial catalog searches. Do not claim that all satellites were searched if only open catalogs were accessible.

For **every** image (main and alternative), state the actual acquisition date, satellite/platform, source/catalog, native nominal RGB resolution, requested center coordinates, local SCL cloudiness percentage if available, and quality warnings. For Landsat 8/9 label QA_PIXEL estimates separately from SCL (which is unavailable); never substitute scene cloud percentage for local cloudiness. Mark unknown quality as unknown. Report different resolutions and avoid implying enlarged pixels add detail.

## Workflow

1. Obtain site latitude/longitude or validated address/parcel centroid. Use the user's supplied coordinates rather than guessing; note if only a centroid is known. Default crop is a 1 km square, adjust for large sites or user preference.
2. Execute `scripts/satellite_monitor.py` in the available environment; use `/usr/bin/python3` if it has GDAL, NumPy and Pillow. Example:
   ```bash
   /usr/bin/python3 scripts/satellite_monitor.py --lat LAT --lon LON --out /mnt/data/satellite
   ```
   Use `--as-of YYYY-MM-DD` for current-date override, `--historical YYYY-MM-DD` for a specific historical target, `--size-m 1000` for crop. Default main imagery is Sentinel-2 L2A, nominal RGB 10 m; SCL 20 m.
3. Search Earth Search and Microsoft Planetary Computer for usable imagery; query CDSE independently for catalog coverage. Evaluate cloud, shadow, snow and missing pixels on the **site crop**, not just scene-wide cloud %; don't filter out high-cloud tiles without inspecting the site. Try providers automatically, including alternate hosting of the same imagery. See [sources and failures](references/sources.md). The script uses a 45-day recent window, widening to 90 days if needed, and ±30 then ±60 days around the historical date. It prefers the newest passing recent acquisition and nearest passing historical acquisition earlier than the recent acquisition.
4. Review the actual images with visual inspection; site classification is a proxy, not proof of visibility. Reject unusable scenes for the main pair; if necessary rerun with `--exclude-id ITEM_ID`, repeatable, and a fresh output directory. If evidence is insufficient, report that rather than infer status.
5. The script re-queries Sentinel-2 L2A and Landsat Collection 2 L2 on both selected calendar dates. It tries Earth Search and Microsoft raster routes and CDSE Sentinel-2 catalog discovery. It deduplicates by platform/date and satellite orbit/product time or Landsat scene identity, with source fallback if raster access fails. Landsat RGB is 30 m; QA_PIXEL is a separate quality mask. Other authorized sources (Planet, Sentinel Hub and so on) can be searched if accessible; do not imply their results are automatic. If a usable alternate is inaccessible, log the reason and continue.
6. Deliver `comparison.png`, `historical.png`, `recent.png` and each `alternative_XX.png` in the required order, directly embedded when possible plus separate links. Read `report.json` for image metadata, source attempts, quality, selected catalog items and failures; provide per-date absence notices. Alternative images with high cloudiness remain alternatives, not replacements for the main pair.
7. If one source fails, keep trying alternatives. Read [sources and failures](references/sources.md) before invoking other catalogs, commercial providers or browser interfaces. Ask for user action only if essential (account sign-in, permissions, payment, unavailable environment); do not imply untested access works. Do not put credentials in any files or logs, and do not bypass access restrictions or purchase without approval.
8. For construction checks, describe only visible changes and degree of confidence; distinguish roof/ground change from confirmed completion or commissioning. Do not present an imagery interpretation as official status. Keep source attribution, date, and resolution.

Use authorized public or connected imagery only. Return actual results rather than asking the user to run software. No generated or synthetic replacement images.
