#!/usr/bin/env python3
"""Independent source discovery: exact-date catalog queries, browser task queue.

Catalog metadata is not an image. Secrets are read from authorized environment
variables only; neither requests' headers nor signed URLs are retained.
"""
import argparse
import base64
import concurrent.futures as cf
import datetime as dt
import json
import io
import os
import pathlib
import re
import urllib.error
import urllib.parse
import urllib.request

WAYBACK_CONFIG="https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
PLANET_API="https://api.planet.com/data/v1/quick-search"
VANTOR_API="https://api.maxar.com/discovery/v1/search"
AIRBUS_API="https://search.foundation.api.oneatlas.airbus.com/api/v2/opensearch"
STAC={
    "Copernicus Sentinel-1":"https://stac.dataspace.copernicus.eu/v1/search",
    "Microsoft Sentinel-1 RTC":"https://planetarycomputer.microsoft.com/api/stac/v1/search",
}
BROWSER_SOURCES={
    "Google Earth":["https://earth.google.com/web/","Check historical imagery at AOI; actual capture date or date range, attribution, permitted preview."],
    "Yandex Maps":["https://yandex.ru/maps/","Open satellite layer at AOI; look for capture date/attribution. Undated mosaic is context only."],
    "Esri World Imagery Wayback":["https://livingatlas.arcgis.com/wayback/","Review local changes and capture metadata, not map release dates; preview only if terms permit."],
    "USGS EarthExplorer":["https://earthexplorer.usgs.gov/","Check Landsat 8/9 exact UTC days and public browse images; credentials if required."],
    "PlanetScope":["https://insights.planet.com/","Search PSScene and public/authorized trial previews over AOI; verify entitlement."],
    "SkySat":["https://insights.planet.com/","Search SkySatCollect and authorized previews; verify entitlement."],
    "Vantor (Maxar)":["https://discover.maxar.com/","Check official catalog/preview; authorized account if required."],
    "Airbus OneAtlas":["https://oneatlas.airbus.com/","Check Living Library archive/preview; authorized account if required."],
    "BlackSky":["https://blacksky.com/","Follow official Spectra access; attempt archive/preview, report login or no public catalog."],
    "Roscosmos":["https://gptl.ru/","Check permitted public catalog, AOI, dates, preview."],
    "SCANEX":["https://m.scanex.ru/cloud/onlayn-katalog/","Check authorized catalog and preview; report access barriers."],
}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def request(url, payload=None, headers=None, timeout=18):
    h={"Accept":"application/json","User-Agent":"Ricci-Satellite-Monitor/2.1"}
    h.update(headers or {})
    body=None
    if payload is not None:
        h["Content-Type"]="application/json"
        body=json.dumps(payload).encode()
    try:
        req=urllib.request.Request(url,data=body,headers=h)
        with (urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) if headers else urllib.request.urlopen(req,timeout=timeout)) as response:
            d=json.load(response)
        if isinstance(d,dict) and d.get("error"):
            e=d["error"]
            raise RuntimeError("API error "+str(e.get("code","unknown") if isinstance(e,dict) else "unknown"))
        return d
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}") from None
    except (OSError,ValueError):
        raise RuntimeError("Network/timeout/invalid response") from None

def geometry(bounds):
    w,s,e,n=bounds
    return {"type":"Polygon","coordinates":[[[w,s],[e,s],[e,n],[w,n],[w,s]]]}

def exact_range(day):
    return day+"T00:00:00Z", (dt.date.fromisoformat(day)+dt.timedelta(days=1)).isoformat()+"T00:00:00Z"

def features_summary(features,day):
    out=[]
    for f in features:
        p=f.get("properties",{})
        date=p.get("datetime") or p.get("acquired") or p.get("acquisitionDate") or p.get("start_datetime")
        if not isinstance(date,str) or date[:10]!=day:
            continue
        out.append({"id":str(f.get("id") or p.get("id") or "unknown"),"acquired_at":date,
                    "platform":p.get("platform") or p.get("satellite_id") or p.get("constellation"),
                    "resolution_m":p.get("gsd") or p.get("resolution"),
                    "scene_cloud_pct":p.get("eo:cloud_cover",p.get("cloudCover",p.get("cloud_percent"))),
                    "preview_advertised":bool(isinstance(f.get("_links"),dict) and f["_links"].get("thumbnail")) or bool(set(f.get("assets",{}))&{"thumbnail","preview","browse","visual"}),
                    "asset_names":sorted(f.get("assets",{}).keys()) if isinstance(f.get("assets"),dict) else []})
    return out

def planet_thumbnails(features, items, source, day, headers, out):
    """Fetch at most 3 advertised authorized thumbnails, never activate/order assets."""
    from PIL import Image
    out.mkdir(parents=True,exist_ok=True)
    by_id={str(f.get("id")):f for f in features}
    for i,rec in enumerate(items[:3],1):
        links=by_id.get(rec["id"],{}).get("_links",{})
        url=links.get("thumbnail") if isinstance(links,dict) else None
        if not isinstance(url,str) or urllib.parse.urlsplit(url).hostname!="tiles.planet.com": continue
        try:
            u=urllib.parse.urlsplit(url)
            if u.scheme!="https": continue
            query=urllib.parse.parse_qsl(u.query,keep_blank_values=True)
            query=[(k,v) for k,v in query if k not in ("width","api_key")]+[("width","512")]
            url=urllib.parse.urlunsplit(u._replace(query=urllib.parse.urlencode(query)))
            req=urllib.request.Request(url,headers={**headers,"Accept":"image/png"})
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as response:
                data=response.read(5_000_001)
            if len(data)>5_000_000: raise ValueError("Too large")
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                name=f"{source.lower()}_{day}_{i:02d}_thumbnail.png"
                im.save(out/name)
            rec.update(preview_file=name,preview_kind="whole_scene_thumbnail",site_crop_verified=False,
                       preview_note="Provider thumbnail only, not a georeferenced AOI crop; check zoomable preview in browser.")
        except urllib.error.HTTPError as e: rec["preview_error"]=f"HTTP {e.code}"
        except Exception: rec["preview_error"]="Preview unavailable or invalid"

def probe(source, day, bounds, preview_dir=None):
    start,end=exact_range(day)
    headers={}; payload=None
    if source in STAC:
        collection="sentinel-1-grd" if source.startswith("Copernicus") else "sentinel-1-rtc"
        url=STAC[source]+"?"+urllib.parse.urlencode({"collections":collection,"bbox":",".join(map(str,bounds)),"datetime":start+"/"+end,"limit":100})
    elif source in ("PlanetScope","SkySat"):
        url=PLANET_API
        key=os.getenv("PLANET_API_KEY")
        if key: headers["Authorization"]="Basic "+base64.b64encode((key+":").encode()).decode()
        payload={"item_types":["PSScene" if source=="PlanetScope" else "SkySatCollect"],
                 "filter":{"type":"AndFilter","config":[{"type":"GeometryFilter","field_name":"geometry","config":geometry(bounds)},
                 {"type":"DateRangeFilter","field_name":"acquired","config":{"gte":start,"lt":end}}]}}
    elif source=="Vantor (Maxar)":
        url=VANTOR_API+"?"+urllib.parse.urlencode({"collections":"ge01,wv01,wv02,wv03-vnir,wv04,lg01,lg02,lg03,lg04","bbox":",".join(map(str,bounds)),"datetime":start+"/"+end,"limit":100})
        key=os.getenv("MAXAR_API_KEY")
        if key: headers["maxar-api-key"]=key
    elif source=="Airbus OneAtlas":
        url=AIRBUS_API
        token=os.getenv("AIRBUS_ACCESS_TOKEN")
        if token: headers["Authorization"]="Bearer "+token
        payload={"itemsPerPage":100,"startPage":1,"relation":"intersects","geometry":geometry(bounds),
                 "acquisitionDate":"["+start+","+end+"]","sortBy":"-acquisitionDate","workspace":"public"}
    else: raise ValueError("Unknown source")
    row={"source":source,"date":day,"method":"catalog_api","endpoint":url.split("?")[0],"authenticated":bool(headers)}
    try:
        r=request(url,payload,headers)
        if not isinstance(r,dict) or not isinstance(r.get("features"),list):
            raise RuntimeError("Unexpected catalog schema; coverage not verified")
        items=features_summary(r["features"],day)
        if source in ("PlanetScope","SkySat") and preview_dir is not None and headers:
            planet_thumbnails(r["features"],items,source,day,headers,preview_dir)
        partial=bool(r.get("_links",{}).get("_next")) if isinstance(r.get("_links"),dict) else False
        partial=partial or any(x.get("rel")=="next" for x in r.get("links",[]) if isinstance(x,dict))
        if len(r.get("features",[]))>=100 or (isinstance(r.get("totalResults"),int) and r["totalResults"]>len(r["features"])): partial=True
        if source=="Airbus OneAtlas" and not headers: partial=True
        if r["features"] and not any((f.get("properties",{}).get("datetime") or f.get("properties",{}).get("acquired") or f.get("properties",{}).get("acquisitionDate") or f.get("properties",{}).get("start_datetime")) for f in r["features"]): partial=True
        row.update(status="catalog_match" if items else "partial_no_match" if partial else "no_exact_match",
                   matches=items,partial=partial,image_obtained=False)
        if source in STAC: row["note"]="Radar catalog only; not natural-color optical imagery."
        if source=="Airbus OneAtlas" and not headers: row["note"]="Anonymous response; official docs require bearer token. No definitive absence without authenticated or browser check."
    except Exception as err:
        msg=str(err) if isinstance(err,RuntimeError) else type(err).__name__
        status="auth_required" if msg=="HTTP 401" else "access_denied" if msg=="HTTP 403" else "failed"
        row.update(status=status,error=msg,image_obtained=False)
    return row

def release_date(item):
    m=re.search(r"\d{4}-\d{2}-\d{2}",item.get("itemTitle",""))
    return m.group(0) if m else None

def esri_identify(item,bounds):
    w,s,e,n=bounds
    q=urllib.parse.urlencode({"f":"json","geometry":f"{(w+e)/2},{(s+n)/2}","geometryType":"esriGeometryPoint","sr":4326,
        "mapExtent":",".join(map(str,bounds)),"imageDisplay":"1000,1000,96","tolerance":1,"layers":"visible","returnGeometry":"false"})
    root=item["metadataLayerUrl"]
    if urllib.parse.urlsplit(root).hostname!="metadata.maptiles.arcgis.com":
        raise RuntimeError("Unexpected Wayback metadata host")
    r=request(root+"/identify?"+q)
    rows=[]
    for v in r.get("results",[]):
        a=v.get("attributes",{})
        raw=str(a.get("SRC_DATE",""))
        if re.fullmatch(r"\d{8}",raw):
            try: date=dt.datetime.strptime(raw,"%Y%m%d").date().isoformat()
            except ValueError: continue
        else: continue
        rows.append({"capture_date":date,"platform":a.get("SRC_DESC"),"imagery_provider":a.get("NICE_DESC"),
                     "resolution_m":a.get("SRC_RES"),"release_date":release_date(item),
                     "metadata_endpoint":root})
    return rows

def esri_wayback(bounds,days,as_of):
    result={"source":"Esri World Imagery Wayback","dates":days,"method":"public_release_catalog_and_point_metadata",
            "image_obtained":False,"endpoint":WAYBACK_CONFIG}
    try:
        cfg=request(WAYBACK_CONFIG)
        all_items=sorted((i for i in cfg.values() if release_date(i) and release_date(i)<=as_of),key=release_date)
        if not all_items: raise RuntimeError("No readable release entries")
        # A capture cannot appear before acquisition; inspect all eligible releases up to the
        # run date (cap 24, explicitly mark partial). Also inspect latest older release for context.
        eligible=[i for i in all_items if release_date(i)>=min(days)]
        older=[i for i in all_items if release_date(i)<min(days)]
        items=(older[-1:] + eligible)
        partial=len(items)>24
        if partial: items=items[-24:]
        seen=[];errors=[]
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            futures={pool.submit(esri_identify,i,bounds):i for i in items}
            for f in cf.as_completed(futures):
                try: seen.extend(f.result())
                except Exception as e: errors.append({"release_date":release_date(futures[f]),"error":str(e) if isinstance(e,RuntimeError) else type(e).__name__})
        matches=[r for r in seen if r["capture_date"] in days]
        result.update(status="catalog_match" if matches else "partial_no_match" if partial or errors or not seen else "no_exact_match",
                      matches=matches,observed_capture_dates=sorted({r["capture_date"] for r in seen}),
                      releases_checked=len(items),errors=errors,partial=partial or bool(errors) or not seen)
    except Exception as e:
        result.update(status="failed",error=str(e) if isinstance(e,RuntimeError) else type(e).__name__)
    return result

def run(bounds,days,as_of,open_attempts=None,preview_dir=None):
    days=sorted(set(days))
    if not days: return {"status":"no_dates","api_checks":[],"browser_tasks":[]}
    tasks=[(s,d) for s in (*STAC,"PlanetScope","SkySat","Vantor (Maxar)","Airbus OneAtlas") for d in days]
    rows=[]
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        futures=[pool.submit(probe,s,d,bounds,preview_dir) for s,d in tasks]
        esri=pool.submit(esri_wayback,bounds,days,as_of)
        for f in cf.as_completed(futures): rows.append(f.result())
        rows.append(esri.result())
    return {"status":"browser_followup_required","dates":days,"coordinates":{"lat":(bounds[1]+bounds[3])/2,"lon":(bounds[0]+bounds[2])/2},
            "api_checks":sorted(rows,key=lambda r:(r["source"],r.get("date",""))),
            "open_catalog_attempts":open_attempts or [],
            "browser_tasks":[{"source":s,"url":v[0],"instruction":v[1],"dates":days,"status":"pending_browser_check"} for s,v in BROWSER_SOURCES.items()],
            "note":"API match is metadata only. Browser tasks are unfinished, not checked. Never count them as no imagery."}

BROWSER_STATUSES={"exact_image_obtained","exact_catalog_match","dated_preview",
                  "other_date_or_undated","no_exact_match","partial_result",
                  "auth_required","access_denied","unavailable","error"}

def dates_from_report(report):
    """Retain a requested date when one side has no selected acquisition."""
    pairs=[("historical",report.get("historical_target")),("recent",report.get("as_of"))]
    return {role:{"date":(report.get(role) or {}).get("date") or fallback,
                  "basis":"selected acquisition" if report.get(role) else "requested target"}
            for role,fallback in pairs if (report.get(role) or {}).get("date") or fallback}

def reconcile_browser(audit, results):
    """Accept agent-observed evidence, not an assertion that all tasks ran."""
    allowed={(task["source"],day) for task in audit["browser_tasks"] for day in task["dates"]}
    checked={}
    for row in results:
        key=(row.get("source"),row.get("date"))
        if key not in allowed or key in checked:
            raise ValueError("Unexpected or duplicate browser source/date")
        if row.get("status") not in BROWSER_STATUSES or not str(row.get("evidence","")).strip():
            raise ValueError("Browser evidence and valid status required")
        if row["status"] in {"exact_image_obtained","exact_catalog_match","dated_preview"} and row.get("capture_date")!=row["date"]:
            raise ValueError("Exact-date result needs matching capture date")
        checked[key]=row
    for task in audit["browser_tasks"]:
        task["results"]=[checked[(task["source"],d)] for d in task["dates"] if (task["source"],d) in checked]
        task["status"]="documented" if len(task["results"])==len(task["dates"]) else "pending_browser_check"
    audit["status"]="browser_results_documented" if len(checked)==len(allowed) else "browser_followup_required"
    audit["browser_coverage"]={"documented":len(checked),"required":len(allowed)}
    return audit


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main-report",type=pathlib.Path)
    parser.add_argument("--browser-results",type=pathlib.Path,help="Merge agent-observed JSON array into existing --out audit")
    parser.add_argument("--out",type=pathlib.Path,required=True)
    args=parser.parse_args()
    if args.browser_results:
        audit=reconcile_browser(json.loads(args.out.read_text()),json.loads(args.browser_results.read_text()))
    elif args.main_report:
        d=json.loads(args.main_report.read_text())
        basis=dates_from_report(d)
        audit=run(d["bbox"],[v["date"] for v in basis.values()],d["as_of"],d.get("catalog_attempts"),args.out.parent/"commercial_previews")
        audit["date_basis"]=basis
    else:
        parser.error("--main-report or --browser-results required")
    args.out.write_text(json.dumps(audit,ensure_ascii=False,indent=2))
    print(json.dumps({"status":audit["status"],"api_checks":len(audit["api_checks"]),"browser_tasks":len(audit["browser_tasks"])}))

if __name__=="__main__": main()
