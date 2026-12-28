---
name: ricci-satellite-monitor
description: Find dated satellite imagery for a property, warehouse, development site, land parcel or coordinates and compare the latest usable acquisition with a roughly six-month-old acquisition. Use for checking construction progress, historical imagery, fresh satellite photographs, Planet or Copernicus errors, or requests to search satellite archives automatically.
---

# Ricci Satellite Monitor

## Required deliverable

By default, return **two actual satellite image crops**, not a map baselayer or thumbnail:

1. **АКТУАЛЬНЫЙ СНИМОК** — the most recent usable acquisition.
2. **СНИМОК ~6 МЕСЯЦЕВ НАЗАД** — nearest usable acquisition to six calendar months before the selected recent acquisition. Show the planned target date and actual difference in days if different.

Show the two crops side by side, identical ground extent and orientation, and link each separately. Label each panel prominently with actual acquisition date, satellite/platform, source/catalog, and native resolution; include the comparison reference date. Never label an image using the search date or date it was downloaded. If a date or image cannot be verified, label it unavailable; do not substitute a different acquisition silently. For a requested custom historical date, use that target instead and label it explicitly.

## Workflow

1. Obtain site latitude/longitude or validated address/parcel centroid. Use the user's supplied coordinates rather than guessing; note if only a centroid is known. Default crop is a 1 km square, adjust for large sites or user preference.
2. Execute `scripts/satellite_monitor.py` in the available environment; use `/usr/bin/python3` if it has GDAL, NumPy and Pillow. Example:
   ```bash
   /usr/bin/python3 scripts/satellite_monitor.py --lat LAT --lon LON --out /mnt/data/satellite
   ```
   Use `--as-of YYYY-MM-DD` for current-date override, `--historical YYYY-MM-DD` for a specific historical target, `--size-m 1000` for crop. Default imagery is Sentinel-2 L2A, nominal RGB 10 m; SCL 20 m.
3. Search Earth Search and Microsoft Planetary Computer for usable imagery; query CDSE independently for catalog coverage. Evaluate cloud, shadow, snow and missing pixels on the **site crop**, not just scene-wide cloud %; don't filter out high-cloud tiles without inspecting the site. Try providers automatically, including alternate hosting of the same imagery. See [sources and failures](references/sources.md). The script uses a 45-day recent window, widening to 90 days if needed, and ±30 then ±60 days around the historical date. It prefers the newest passing recent acquisition and nearest passing historical acquisition.
4. Review the actual images with visual inspection; site classification is a proxy, not proof of visibility. Reject unusable scenes, clouds, snow obscuring relevant features, poor coverage or wrong site. If necessary rerun with `--exclude-id ITEM_ID`, repeatable. If evidence is insufficient, report that rather than infer status.
5. Present `comparison.png`, `recent.png`, `historical.png` (when available), with exact dates and platform; ensure the labels are unambiguous. `report.json` contains dates, quality, selected catalog items and failures. Enlarge image display without inventing detail; state that 10 m imagery cannot show small details.
6. If one source fails, keep trying alternatives. Read [sources and failures](references/sources.md) before invoking other catalogs, commercial providers or browser interfaces. Ask for user action only if essential (account sign-in, permissions, payment, unavailable environment); do not imply untested access works. Do not put credentials in any files or logs, and do not bypass access restrictions or purchase without approval.
7. For construction checks, describe only visible changes and degree of confidence; distinguish roof/ground change from confirmed completion or commissioning. Do not present an imagery interpretation as official status. Keep source attribution, date, and resolution.

Use authorized public or connected imagery only. Return the actual result to the user whenever possible instead of asking the user to run software. No generated or synthetic replacement images.
