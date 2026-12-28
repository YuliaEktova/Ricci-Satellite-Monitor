# Sources and failure handling

## Open, practical first tier
- [Earth Search v1](https://earth-search.aws.element84.com/v1/) — anonymous STAC search, Sentinel-2 L2A COG assets `scl`, `visual`; actual pixels from AWS. [Documentation](https://github.com/Element84/earth-search).
- [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/api/stac/v1/) — anonymous STAC; `SCL`, `visual` assets may require a temporary SAS token via [SAS service](https://planetarycomputer.microsoft.com/api/sas/v1/docs). Resolve the storage account/container from the asset URL. Never log signed URLs. [SAS documentation](https://planetarycomputer.microsoft.com/docs/concepts/sas/).
- [Copernicus Data Space STAC](https://stac.dataspace.copernicus.eu/v1/) — anonymous catalog; raw product download/processing may require an account, OAuth, quotas, or S3 credentials. [STAC](https://documentation.dataspace.copernicus.eu/APIs/STAC.html), [tokens](https://documentation.dataspace.copernicus.eu/APIs/Token.html), [Sentinel Hub authentication](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Overview/Authentication.html). Catalog availability does not guarantee image download access.
- These three providers often index the **same Sentinel-2 acquisition**; they are independent access routes, not independent observations. Compare platform, full timestamp, tile and orbit/product ID; avoid counting duplicates as separate evidence. Sentinel-2 RGB is nominally 10 m/pixel, scene classification 20 m/pixel. Scene cloud percentage can differ greatly from site cloud percentage.

## Additional alternatives (not automatically queried by the bundled script)
| Source | Use | Access / common limits |
|---|---|---|
| [Copernicus Browser](https://browser.dataspace.copernicus.eu/) and Sentinel Hub Process API | Visual browsing or custom processing | Free registration/OAuth, quotas; WebGL/network problems possible |
| [USGS Landsat](https://www.usgs.gov/landsat-missions/landsat-data-access) | Long historical optical record | Landsat 8/9 RGB 30 m; panchromatic 15 m; some downloads need registration |
| [Sentinel-1 SAR](https://dataspace.copernicus.eu/data-collections/copernicus-sentinel-missions/sentinel-1) | Clouds/night, broad change detection | Radar is not a natural-color photo; interpretation and preprocessing differ |
| [Planet](https://docs.planet.com/develop/apis/data/) | Frequent imagery, PlanetScope ~3 m delivered, SkySat sub-meter | Active account, dataset and asset permissions, API quotas; inspect permissions; browser can fail WebGL |
| [Google Earth](https://earth.google.com/) | Visual historical archive | Dates can vary within mosaics, uncertain acquisition attribution; no guaranteed date or programmatic download |
| [Google Earth Engine](https://developers.google.com/earth-engine/guides/access) | Remote-sensing processing | Registered cloud project, authentication, commercial billing when applicable |
| [Airbus OneAtlas](https://api.oneatlas.airbus.com/getting-started/apis-overview/) | Very high resolution, Pléiades Neo ~0.3 m | Commercial subscription/order and access restrictions |
| [Vantor / Maxar](https://developers.maxar.com/docs) | Very high resolution, ~0.3 m products | Commercial access and licensing |
| [Roscosmos geoportal](https://gptl.ru/) | Russian imagery catalog | Availability, ordering and account eligibility vary |
| [SCANEX](https://m.scanex.ru/cloud/onlayn-katalog/) | Commercial imagery discovery | Preview vs licensed full-resolution assets |

Check current official documentation before invoking untested providers. For study of small buildings, vehicles, gates or roof detail, Sentinel-2 may be insufficient even without clouds; prioritize authorized finer-resolution imagery.

## Error action table
- Timeout, DNS, transient 5xx: bounded retry; try alternate public provider; report failed route.
- 400: inspect collection, date syntax, bbox (longitude first) and query constraints.
- 401: use authorized login/token refresh only; if missing, continue with public alternatives.
- 403: account/asset permission or policy restriction; do not attempt to bypass. Verify entitlement and try legitimately accessible data.
- 404: check catalog item and asset URL; try matching acquisition via another archive.
- 429: honor Retry-After or bounded backoff; use alternatives.
- Catalog successful but zero scenes: report no matching catalog results; widen window where allowed; don't equate to failed requests.
- Catalog has scenes but unusable crops: distinguish cloud/shadow/snow/no-data from access error.
- WebGL crash or blank map: use catalog APIs and authorized raster access instead of browser.
- Unsupported runtime: install available legitimate dependencies (GDAL, NumPy, Pillow) if permitted; if not, report inability, use accessible browser alternative.

No account passwords, API keys, access tokens, signed URLs or private site coordinates should be committed to a shared repository. Avoid quoting raw exception output that could expose signed URLs. Return actual acquisitions, not previews with unverified dates or a map baselayer. State exact limitations and which sources were checked automatically versus merely proposed.

## Same-date alternatives
The script additionally queries `landsat-c2-l2` in Earth Search and Microsoft Planetary Computer on the exact selected acquisition days. It renders Landsat 8/9 red/green/blue surface-reflectance bands at their nominal 30 m resolution using a fixed display stretch, and uses QA_PIXEL when readable (not SCL). See [USGS QA bands](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands) and [surface reflectance scaling](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products). CDSE is queried for Sentinel-2 catalog evidence only in the bundled script. Duplicate provider entries are not independent observations. A failed raster request may be retried through a different catalog's authorized asset. No paid imagery or account-only source is silently assumed accessible.
