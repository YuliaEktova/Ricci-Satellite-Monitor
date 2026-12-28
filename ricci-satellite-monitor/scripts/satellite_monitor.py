#!/usr/bin/env python3
"""Find and compare actual Sentinel-2 scenes; no credentials required for open routes."""
import argparse
import calendar
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import pathlib
import re
import tempfile
import subprocess
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request

PROVIDERS = {
    "Earth Search": "https://earth-search.aws.element84.com/v1/search",
    "Microsoft Planetary Computer": "https://planetarycomputer.microsoft.com/api/stac/v1/search",
    "Copernicus Data Space": "https://stac.dataspace.copernicus.eu/v1/search",
}
UTC = dt.timezone.utc

def six_months_before(day):
    y, m = divmod(day.year * 12 + day.month - 1 - 6, 12)
    return dt.date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))

def bbox(lat, lon, size):
    dy = size / (2 * 111320)
    dx = dy / math.cos(math.radians(lat))
    return [lon-dx, lat-dy, lon+dx, lat+dy]

def aoi_geojson(bounds):
    w,s,e,n=bounds
    return {"type":"FeatureCollection","features":[{"type":"Feature","properties":{"name":"Site AOI"},
        "geometry":{"type":"Polygon","coordinates":[[[w,s],[e,s],[e,n],[w,n],[w,s]]]}}]}

def should_expand(extended, historical, recent):
    """Stop when both primary images pass; never claim skipped routes lack imagery."""
    return bool(extended or not historical or not recent)

def item_link(provider, feature):
    """Stable catalog item URL: no credentials, signed asset links or session shares."""
    endpoint=PROVIDERS.get(provider)
    if not endpoint:
        return None
    root=endpoint.rsplit("/search",1)[0]
    collection=feature.get("collection")
    if not collection:
        collection="landsat-c2-l2" if "landsat" in platform(feature).lower() else "sentinel-2-l2a"
    return root+"/collections/"+urllib.parse.quote(str(collection),safe="")+"/items/"+urllib.parse.quote(str(feature["id"]),safe="")

def json_request(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Ricci-Satellite-Monitor/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"HTTP {e.code}") from None
            try:
                delay = int(e.headers.get("Retry-After", 2**attempt))
            except ValueError:
                delay = 2**attempt
            if delay > 30:
                raise RuntimeError(f"HTTP {e.code}, retry deferred") from None
            time.sleep(max(delay, 1))
        except (OSError, ValueError):
            if attempt == 2:
                raise RuntimeError("Network, timeout or invalid JSON") from None
            time.sleep(2**attempt)

def catalog(provider, bounds, start, end, collection="sentinel-2-l2a"):
    params = {"collections":collection, "bbox":",".join(map(str,bounds)),
              "datetime":f"{start}T00:00:00Z/{end}T23:59:59Z", "limit":100}
    url = PROVIDERS[provider] + "?" + urllib.parse.urlencode(params)
    features, pages, seen = [], 0, set()
    while url and pages < 20 and url not in seen:
        seen.add(url)
        result = json_request(url)
        features.extend(result.get("features", []))
        pages += 1
        link = next((x for x in result.get("links", []) if x.get("rel")=="next"), None)
        if link and link.get("method","GET").upper() != "GET":
            return features, "Pagination requires POST; partial catalog"
        url = urllib.parse.urljoin(url, link["href"]) if link else None
    return features, ("Partial catalog: pagination limit/loop" if url else None)

def acquisition(feature):
    p = feature.get("properties", {})
    return dt.date.fromisoformat((p.get("datetime") or p.get("start_datetime"))[:10])

def platform(feature):
    return feature.get("properties",{}).get("platform") or "Sentinel-2 (platform unverified)"

def assets(feature):
    return {k.lower():v.get("href") for k,v in feature.get("assets",{}).items()}

def signed_url(provider, href):
    if provider != "Microsoft Planetary Computer" or urllib.parse.urlsplit(href).query:
        return href
    u = urllib.parse.urlsplit(href)
    if not u.hostname or not u.hostname.endswith(".blob.core.windows.net"):
        return href
    account = u.hostname.split(".")[0]
    container = u.path.strip("/").split("/")[0]
    token = json_request(f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{account}/{container}")["token"]
    return href + "?" + token.lstrip("?")

def crop(provider, href, bounds, dest, kind):
    w,s,e,n = bounds
    url = signed_url(provider, href)
    env = dict(os.environ, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="25",
               GDAL_HTTP_CONNECTTIMEOUT="12", GDAL_HTTP_MAX_RETRY="1")
    cmd = ["gdal_translate","-q","-of",kind,"-projwin_srs","EPSG:4326",
           "-projwin",str(w),str(n),str(e),str(s),"/vsicurl/"+url,str(dest)]
    try:
        p = subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=75)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Raster request timed out") from None
    if p.returncode:
        # Never log raw GDAL stderr: it can contain a signed URL.
        err = p.stderr.decode(errors="replace")
        code = next((c for c in ("401","403","404","429","500","502","503","504") if f"HTTP response code: {c}" in err or f"HTTP error code : {c}" in err), None)
        raise RuntimeError(f"Raster HTTP {code}" if code else "Raster crop failed (GDAL)")

def scl_quality(arr):
    import numpy as np
    a = np.asarray(arr)
    if not a.size:
        raise ValueError("Empty SCL crop")
    pct = lambda classes: round(float(np.isin(a,classes).mean()*100),2)
    return {"clear_pct":pct([4,5,6]),"cloud_pct":pct([8,9,10]),"shadow_pct":pct([3]),
            "snow_pct":pct([11]),"no_data_pct":pct([0,1]),"uncertain_pct":pct([2,7])}

def quality(path):
    from osgeo import gdal
    ds = gdal.Open(str(path))
    if ds is None:
        raise RuntimeError("Cannot open SCL crop")
    return scl_quality(ds.ReadAsArray())

def eligible(q):
    return q["clear_pct"] >= 75 and q["no_data_pct"] <= 5 and q["cloud_pct"] <= 15 and q["snow_pct"] <= 15

def gather(bounds,start,end,report,collection="sentinel-2-l2a"):
    candidates = []
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(catalog,p,bounds,start,end,collection):p for p in PROVIDERS if collection == "sentinel-2-l2a" or p != "Copernicus Data Space"}
        for f in cf.as_completed(futures):
            p = futures[f]
            try:
                scenes, warning = f.result()
                report.append({"provider":p,"collection":collection,"start":str(start),"end":str(end),"count":len(scenes),"warning":warning,"raster_access":"catalog_only" if p=="Copernicus Data Space" else "public_or_signed_assets"})
                for scene in scenes:
                    a = assets(scene)
                    if p != "Copernicus Data Space" and ((collection == "sentinel-2-l2a" and a.get("visual")) or (collection == "landsat-c2-l2" and platform(scene).lower() in ("landsat-8","landsat-9") and all(a.get(k) for k in ("red","green","blue")))):
                        try:
                            acquisition(scene)
                        except (TypeError, ValueError, KeyError):
                            continue
                        candidates.append((p,scene))
            except Exception as exc:
                report.append({"provider":p,"collection":collection,"start":str(start),"end":str(end),"error":str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__})
    return candidates

def choose(candidates, target, recent, bounds, out, stem, exclusions, report, evaluated):
    order = {"Earth Search":0,"Microsoft Planetary Computer":1}
    def key(pair):
        p,f = pair
        day = acquisition(f)
        return (-day.toordinal() if recent else abs((day-target).days), order[p],
                (f.get("properties",{}).get("eo:cloud_cover") or 0), f["id"])
    for p,f in sorted(candidates,key=key):
        i = str(f["id"])
        k = (p,i)
        if i in exclusions or k in evaluated:
            continue
        evaluated.add(k)
        a = assets(f)
        record=metadata(p,f,bounds)
        try:
            scl = out / (stem + "_scl.tif")
            if not a.get("scl"): raise RuntimeError("SCL unavailable for main image")
            crop(p,a["scl"],bounds,scl,"GTiff")
            q = quality(scl)
            record.update(q)
            if eligible(q):
                path = out / (stem + "_native.png")
                crop(p,a["visual"],bounds,path,"PNG")
                from PIL import Image
                with Image.open(path) as im:
                    record["native_pixels"] = list(im.size)
                    im.load()
                record["image"] = path.name
                record["quality_status"] = "usable"
                report.append(record)
                return record
        except Exception as exc:
            record["error"] = str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
        report.append(record)
    return None

def metadata(provider, feature, bounds):
    p=feature.get("properties",{})
    product=p.get("s2:product_uri") or feature.get("id","")
    found=re.search(r"_R(\d{3})_",product)
    orbit=p.get("sat:relative_orbit") or (int(found.group(1)) if found else None)
    canonical_time=re.search(r"S2[A-Z]_MSIL2A_(\d{8}T\d{6})",product)
    acquired=p.get("datetime") or p.get("start_datetime")
    identity_time=(dt.datetime.strptime(canonical_time.group(1),"%Y%m%dT%H%M%S").replace(tzinfo=UTC).isoformat()
                   if canonical_time else acquired)
    return {"provider":provider,"id":str(feature["id"]),"date":str(acquisition(feature)),
            "platform":platform(feature),"acquired_at":acquired,"identity_time":identity_time,
            "source_url":item_link(provider,feature),"source_link_kind":"exact_catalog_item (not configured map viewer)",
            "relative_orbit":orbit,"landsat_scene":p.get("landsat:scene_id"),
            "scene_cloud_pct":p.get("eo:cloud_cover"),
            "resolution_m":30 if "landsat" in platform(feature).lower() else 10,
            "coordinates":{"lat":(bounds[1]+bounds[3])/2,"lon":(bounds[0]+bounds[2])/2}}

def same_acquisition(a,b):
    # Different catalogs may report product time vs tile time; orbit and
    # canonical ESA product time avoid duplicating a single overpass.
    platform_key=lambda r: re.sub(r"[^a-z0-9]","",r["platform"].lower())
    if a["date"]!=b["date"] or platform_key(a)!=platform_key(b):
        return False
    if a["id"]==b["id"]: return True
    if a.get("landsat_scene") and b.get("landsat_scene") and a["landsat_scene"]==b["landsat_scene"]:
        return True
    if a.get("relative_orbit") is not None and b.get("relative_orbit") is not None:
        return str(a["relative_orbit"])==str(b["relative_orbit"])
    try:
        ta,tb=(dt.datetime.fromisoformat(r["identity_time"].replace("Z","+00:00")) for r in (a,b))
        return abs((ta-tb).total_seconds())<=600
    except (ValueError,TypeError,KeyError,AttributeError):
        return False

def landsat_qa_quality(arr):
    import numpy as np
    a=np.asarray(arr,dtype=np.uint16)
    if not a.size: raise ValueError("Empty Landsat QA crop")
    fill=(a&1)!=0
    cloud=(a&14)!=0
    shadow=(a&16)!=0
    snow=(a&32)!=0
    pct=lambda mask: round(float(mask.mean()*100),2)
    return {"qa_cloud_pct":pct(cloud & ~fill),"qa_no_data_pct":pct(fill),
            "qa_shadow_pct":pct(shadow & ~fill),"qa_snow_pct":pct(snow & ~fill),
            "qa_clear_pct":pct(~(fill|cloud|shadow|snow))}

def landsat_rgb(provider, feature, bounds, dest):
    from osgeo import gdal
    import numpy as np
    from PIL import Image
    channels=[]
    with tempfile.TemporaryDirectory() as td:
        for band in ("red","green","blue"):
            asset=feature["assets"][band]
            path=pathlib.Path(td)/(band+".tif")
            crop(provider,asset["href"],bounds,path,"GTiff")
            ds=gdal.Open(str(path))
            if ds is None: raise RuntimeError("Landsat band unavailable")
            arr=ds.ReadAsArray().astype(float)
            info=(asset.get("raster:bands") or [{}])[0]
            rho=arr*info.get("scale",0.0000275)+info.get("offset",-0.2)
            v=np.clip(rho/0.30,0,1)
            channels.append(np.where(arr==0,0,np.round(v*255)).astype(np.uint8))
    if len({c.shape for c in channels})!=1: raise RuntimeError("Landsat band grids differ")
    Image.fromarray(np.stack(channels,axis=-1)).save(dest)

def imagery_origin(record):
    """Image producer, not a catalog mirror."""
    if record.get("imagery_origin"): return record["imagery_origin"]
    name=record.get("platform","").lower()
    if "sentinel" in name: return "Copernicus/ESA"
    if "landsat" in name: return "USGS/NASA"
    if "planet" in name or "skysat" in name: return "Planet"
    return record.get("provider","unknown")

def alternative_kind(record, main):
    if not main: return "independent_source"
    if imagery_origin(record)!=imagery_origin(main): return "independent_source"
    a,b=record.get("cloud_pct"),main.get("cloud_pct")
    if a is not None and b is not None and (abs(a-b)>=10 or (a>15)!=(b>15)):
        return "same_source_cloud_variant"
    return "same_source_excluded"

def alternative_images(bounds,out,mains,exclusions,catalog_log,attempt_log):
    from PIL import Image
    days=sorted({dt.date.fromisoformat(r["date"]) for r in mains if r})
    successful=[]; reviewed=[]; attempted=set()
    for day in days:
        candidates=[]
        for collection in ("sentinel-2-l2a","landsat-c2-l2"):
            candidates.extend(gather(bounds,day,day,catalog_log,collection))
        preference={"Earth Search":0,"Microsoft Planetary Computer":1}
        for provider,f in sorted(candidates,key=lambda x:(acquisition(x[1]),preference[x[0]],x[1]["id"])):
            if acquisition(f)!=day or f["id"] in exclusions or (provider,f["id"]) in attempted: continue
            r=metadata(provider,f,bounds)
            if any(same_acquisition(r,old) for old in [x for x in mains if x]+reviewed+successful):
                continue
            attempted.add((provider,f["id"]))
            stem=f"alternative_{len(successful)+1:02d}"
            try:
                a=assets(f)
                path=out/(stem+"_native.png")
                if r["resolution_m"]==30:
                    landsat_rgb(provider,f,bounds,path)
                    r["quality_status"]="unknown"
                    r["quality_warning"]="SCL недоступен для Landsat; облачность участка не определена"
                    if a.get("qa_pixel"):
                        try:
                            from osgeo import gdal
                            mask=out/(stem+"_qa.tif")
                            crop(provider,a["qa_pixel"],bounds,mask,"GTiff")
                            ds=gdal.Open(str(mask))
                            if ds is None: raise RuntimeError("QA_PIXEL unavailable")
                            r.update(landsat_qa_quality(ds.ReadAsArray()))
                            bad=r["qa_cloud_pct"]>15 or r["qa_no_data_pct"]>5 or r["qa_clear_pct"]<75
                            r["quality_status"]="warning" if bad else "usable"
                            r["quality_warning"]="Низкое качество по QA_PIXEL" if bad else None
                        except Exception:
                            r["qa_warning"]="QA_PIXEL unavailable or unreadable"
                else:
                    if a.get("scl"):
                        try:
                            mask=out/(stem+"_scl.tif")
                            crop(provider,a["scl"],bounds,mask,"GTiff")
                            r.update(quality(mask))
                        except Exception:
                            r["scl_warning"]="SCL unavailable or unreadable"
                    if "cloud_pct" in r:
                        r["quality_status"]="usable" if eligible(r) else "warning"
                        if not eligible(r): r["quality_warning"]="Низкое качество: облака, тени, снег или недостаточное покрытие"
                    else:
                        r["quality_status"]="unknown"
                        r["quality_warning"]="SCL недоступен; облачность участка не определена"
                    day_main=next((x for x in mains if x and x["date"]==str(day)),None)
                    kind=alternative_kind(r,day_main)
                    if kind=="same_source_excluded":
                        r.update(alternative_kind=kind,reason="Same imagery origin; no verified material local cloud difference")
                        reviewed.append(r); attempt_log.append(r)
                        continue
                    crop(provider,a["visual"],bounds,path,"PNG")
                day_main=next((x for x in mains if x and x["date"]==str(day)),None)
                kind=alternative_kind(r,day_main)
                if kind=="same_source_excluded":
                    r.update(alternative_kind=kind,reason="Same imagery origin; no verified material local cloud difference")
                    reviewed.append(r); attempt_log.append(r)
                    continue
                r["alternative_kind"]=kind
                r["imagery_origin"]=imagery_origin(r)
                with Image.open(path) as im:
                    im.load(); r["native_pixels"]=list(im.size)
                r["image"]=path.name; r["display_image"]=stem+".png"
                successful.append(r)
            except Exception as exc:
                r["error"]=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
                attempt_log.append(r)
    return sorted(successful,key=lambda r:(r["date"],r.get("acquired_at") or "",r["platform"]))

def render(out, current, historical, target, explicit=False, alternatives=None):
    from PIL import Image, ImageDraw, ImageFont
    font_p = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold_p = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    def font(n,bold=False):
        try:
            return ImageFont.truetype(bold_p if bold else font_p,n)
        except OSError:
            return ImageFont.load_default(size=n)
    size=800; header=212
    def panel(record, title, stem):
        canvas=Image.new("RGB",(size,size+header),"#f3f5f7")
        draw=ImageDraw.Draw(canvas)
        draw.text((18,10),title,font=font(27,True),fill="#10253d")
        if record:
            label=f'{record["date"]} • {record["platform"].upper()}'
            draw.text((18,47),label,font=font(25,True),fill="#10253d")
            draw.text((18,82),f'{record["provider"]} | RGB {record.get("resolution_m",10)} м/пикс. (ном.)',font=font(19),fill="#415064")
            coords=record.get("coordinates",{})
            if coords: draw.text((18,110),f'Координаты: {coords["lat"]:.6f}, {coords["lon"]:.6f}',font=font(18),fill="#415064")
            cloud=record.get("cloud_pct")
            q=f"Локальная облачность SCL: {cloud:.2f}%" if cloud is not None else "Локальная облачность SCL: нет данных"
            if record.get("qa_cloud_pct") is not None:
                q=f'Локально QA_PIXEL: {record["qa_cloud_pct"]:.2f}% | SCL: нет данных' 
            draw.text((18,137),q,font=font(18),fill="#9a3434" if record.get("quality_status")=="warning" else "#415064")
            if stem == "historical":
                offset=(dt.date.fromisoformat(record["date"])-target).days
                draw.text((18,165),f"Цель: {target} | отклонение: {offset:+d} дн.",font=font(18),fill="#415064")
            elif record.get("quality_warning"):
                draw.text((18,165),"ВНИМАНИЕ: "+("низкое качество" if record["quality_status"]=="warning" else "качество не подтверждено"),font=font(20,True),fill="#9a3434")
            with Image.open(out/record["image"]) as im:
                im=im.convert("RGB")
                scale=min(size/im.width,size/im.height)
                im=im.resize((round(im.width*scale),round(im.height*scale)),Image.Resampling.NEAREST)
                canvas.paste(im,((size-im.width)//2,header+(size-im.height)//2))
            canvas.save(out/(stem+".png"))
            record["display_image"]=stem+".png"
        else:
            draw.text((18,55),"ПОДХОДЯЩИЙ СНИМОК НЕ НАЙДЕН",font=font(23,True),fill="#9a3434")
            if stem == "historical":
                draw.text((18,95),f"Целевая дата: {target}",font=font(20),fill="#415064")
        return canvas
    a=panel(historical,"ИСТОРИЧЕСКИЙ СНИМОК" if explicit else "СНИМОК ~6 МЕСЯЦЕВ НАЗАД","historical")
    b=panel(current,"АКТУАЛЬНЫЙ СНИМОК","recent")
    joined=Image.new("RGB",(size*2+12,size+header),"#b9c3cf")
    joined.paste(a,(0,0));joined.paste(b,(size+12,0))
    joined.save(out/"comparison.png")
    for r in alternatives or []:
        panel(r,"ВАРИАНТ ОБЛАЧНОСТИ" if r.get("alternative_kind")=="same_source_cloud_variant" else "АЛЬТЕРНАТИВНЫЙ СНИМОК",pathlib.Path(r["display_image"]).stem)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat",type=float,required=True)
    parser.add_argument("--lon",type=float,required=True)
    parser.add_argument("--size-m",type=float,default=1000)
    parser.add_argument("--as-of",type=dt.date.fromisoformat,default=dt.datetime.now(UTC).date())
    parser.add_argument("--historical",type=dt.date.fromisoformat)
    parser.add_argument("--exclude-id",action="append",default=[])
    parser.add_argument("--out",type=pathlib.Path,required=True)
    parser.add_argument("--extended",action="store_true",help="Search all alternate sources even if main pair is usable")
    parser.add_argument("--aoi-only",action="store_true",help="Write only a GeoJSON contour for Planet Explorer import; no network or GDAL")
    args=parser.parse_args()
    if not -80 < args.lat < 80 or not -180 < args.lon < 180 or not 100 <= args.size_m <= 20000:
        parser.error("Use latitude (-80,80), longitude (-180,180), size 100–20000 m")
    b=bbox(args.lat,args.lon,args.size_m)
    if b[0]<-180 or b[2]>180:
        parser.error("Antimeridian-spanning crop unsupported")
    if args.historical and args.historical > args.as_of:
        parser.error("Historical date must not be later than as-of")
    if args.aoi_only:
        args.out.mkdir(parents=True,exist_ok=True)
        aoi=args.out/"aoi.geojson"
        if aoi.exists(): parser.error("Choose a fresh output directory")
        aoi.write_text(json.dumps(aoi_geojson(b),ensure_ascii=False,indent=2))
        print(str(aoi))
        return 0
    try:
        from osgeo import gdal
        import numpy
        from PIL import Image
    except ImportError:
        parser.error("GDAL Python bindings, NumPy and Pillow required")
    if not shutil.which("gdal_translate"):
        parser.error("gdal_translate is required")
    out=args.out;out.mkdir(parents=True,exist_ok=True)
    for name in ("recent.png","historical.png","comparison.png","report.json",
                 "recent_native.png","historical_native.png","recent_scl.tif","historical_scl.tif"):
        p=out/name
        if p.exists():
            parser.error("Output contains a previous result; choose a fresh --out directory")
    report={"as_of":str(args.as_of),"bbox":b,"catalog_attempts":[],"candidates":[]}
    def search(target, recent, stem, latest=None):
        evaluated=set()
        for days in ([45,90] if recent else [30,60]):
            start=target-dt.timedelta(days=days)
            end=target if recent else min(target+dt.timedelta(days=days),latest or args.as_of)
            if start>end:
                continue
            candidates=gather(b,start,end,report["catalog_attempts"])
            result=choose(candidates,target,recent,b,out,stem,set(args.exclude_id),report["candidates"],evaluated)
            if result:
                return result
        return None
    current=search(args.as_of,True,"recent")
    target=args.historical or six_months_before(dt.date.fromisoformat(current["date"]) if current else args.as_of)
    historical=search(target,False,"historical",dt.date.fromisoformat(current["date"])-dt.timedelta(days=1) if current else None)
    alt_log=[]
    before_alt=len(report["catalog_attempts"])
    expand=should_expand(args.extended,historical,current)
    alternatives=alternative_images(b,out,[historical,current],set(args.exclude_id),report["catalog_attempts"],alt_log) if expand else []
    dates=sorted({r["date"] for r in (historical,current) if r})
    by_date={}
    for day in dates:
        count=sum(r["date"]==day and r.get("alternative_kind")=="independent_source" for r in alternatives)
        cloud_variants=sum(r["date"]==day and r.get("alternative_kind")=="same_source_cloud_variant" for r in alternatives)
        catalog_failures=[r for r in report["catalog_attempts"][before_alt:] if r["start"]==day and (r.get("error") or r.get("warning"))]
        asset_failures=[r for r in alt_log if r["date"]==day and r.get("error")]
        by_date[day]={"count":count,"cloud_variants":cloud_variants,"status":"found" if count else "none_available" if expand else "not_requested",
                      "catalog_failures":len(catalog_failures),"asset_failures":len(asset_failures),
                      "coverage_note":"See source_audit.json for additional API discovery" if expand else "Priority pair sufficient; alternate sources not queried"}
    render(out,current,historical,target,bool(args.historical),alternatives)
    report.update({"recent":current,"historical":historical,"historical_target":str(target),
                   "historical_reference":"selected recent acquisition" if current and not args.historical else "explicit target" if args.historical else "as-of date (recent missing)",
                   "alternatives":[r for r in alternatives if r.get("alternative_kind")=="independent_source"],
                   "cloud_variants":[r for r in alternatives if r.get("alternative_kind")=="same_source_cloud_variant"],"alternative_errors":[r for r in alt_log if r.get("error")],
                   "excluded_same_source":[r for r in alt_log if r.get("alternative_kind")=="same_source_excluded"],
                   "alternative_dates":dates,"alternative_by_date":by_date,
                   "main_order":[r["display_image"] for r in (historical,current) if r],
                   "alternative_status":"found" if any(r.get("alternative_kind")=="independent_source" for r in alternatives) else "none_available" if expand else "not_requested",
                   "search_mode":"extended_requested" if args.extended else "fallback" if expand else "priority_stop",
                   "search_note":"Optional additional sources skipped when usable priority pair selected; visual inspection still required.",
                   "native_rgb_resolution_m":10,"display_note":"Enlarged, no added spatial detail"})
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    from source_audit import run as run_source_audit, dates_from_report
    basis=dates_from_report(report)
    audit_dates=[v["date"] for v in basis.values()]
    audit=run_source_audit(b,audit_dates,str(args.as_of),report["catalog_attempts"],out/"commercial_previews") if expand else {
        "status":"skipped_priority_pair_sufficient","api_checks":[],"browser_tasks":[],
        "open_catalog_attempts":report["catalog_attempts"],
        "note":"Not searched; no inference about availability. Ask whether extended search is needed."}
    audit["date_basis"]=basis
    (out/"source_audit.json").write_text(json.dumps(audit,ensure_ascii=False,indent=2))
    report["source_audit"]="source_audit.json"
    report["source_audit_status"]=audit["status"]
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:report[k] for k in ("historical","recent","historical_target","alternatives","cloud_variants","alternative_status","source_audit_status")},ensure_ascii=False))
    return 0 if current and historical else 2

if __name__=="__main__":
    raise SystemExit(main())
