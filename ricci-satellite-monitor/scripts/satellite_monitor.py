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

def catalog(provider, bounds, start, end):
    params = {"collections":"sentinel-2-l2a", "bbox":",".join(map(str,bounds)),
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

def gather(bounds,start,end,report):
    candidates = []
    with cf.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(catalog,p,bounds,start,end):p for p in PROVIDERS}
        for f in cf.as_completed(futures):
            p = futures[f]
            try:
                scenes, warning = f.result()
                report.append({"provider":p,"start":str(start),"end":str(end),"count":len(scenes),"warning":warning})
                for scene in scenes:
                    a = assets(scene)
                    if p != "Copernicus Data Space" and a.get("scl") and a.get("visual"):
                        try:
                            acquisition(scene)
                        except (TypeError, ValueError):
                            continue
                        candidates.append((p,scene))
            except Exception as exc:
                report.append({"provider":p,"start":str(start),"end":str(end),"error":str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__})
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
        record={"provider":p,"id":i,"date":str(acquisition(f)), "platform":platform(f),"acquired_at":f.get("properties",{}).get("datetime"),"scene_cloud_pct":f.get("properties",{}).get("eo:cloud_cover")}
        try:
            scl = out / (stem + "_scl.tif")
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
                report.append(record)
                return record
        except Exception as exc:
            record["error"] = str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
        report.append(record)
    return None

def render(out, current, historical, target, explicit=False):
    from PIL import Image, ImageDraw, ImageFont
    font_p = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold_p = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    def font(n,bold=False):
        try:
            return ImageFont.truetype(bold_p if bold else font_p,n)
        except OSError:
            return ImageFont.load_default(size=n)
    size=800
    def panel(record, title, stem):
        canvas=Image.new("RGB",(size,size+145),"#f3f5f7")
        draw=ImageDraw.Draw(canvas)
        draw.text((18,10),title,font=font(27,True),fill="#10253d")
        if record:
            label=f'{record["date"]} • {record["platform"].upper()}'
            draw.text((18,47),label,font=font(25,True),fill="#10253d")
            draw.text((18,82),f'{record["provider"]} | RGB 10 м/пикс. (ном.)',font=font(19),fill="#415064")
            if stem == "historical":
                offset=(dt.date.fromisoformat(record["date"])-target).days
                draw.text((18,110),f"Цель: {target} | отклонение: {offset:+d} дн.",font=font(18),fill="#415064")
            with Image.open(out/record["image"]) as im:
                im=im.convert("RGB")
                im.thumbnail((size,size)) if max(im.size)>size else None
                scale=min(size/im.width,size/im.height)
                im=im.resize((round(im.width*scale),round(im.height*scale)),Image.Resampling.NEAREST)
                canvas.paste(im,((size-im.width)//2,145+(size-im.height)//2))
            canvas.save(out/(stem+".png"))
        else:
            draw.text((18,55),"ПОДХОДЯЩИЙ СНИМОК НЕ НАЙДЕН",font=font(23,True),fill="#9a3434")
            if stem == "historical":
                draw.text((18,95),f"Целевая дата: {target}",font=font(20),fill="#415064")
        return canvas
    a=panel(current,"АКТУАЛЬНЫЙ СНИМОК","recent")
    b=panel(historical,"ИСТОРИЧЕСКИЙ СНИМОК" if explicit else "СНИМОК ~6 МЕСЯЦЕВ НАЗАД","historical")
    joined=Image.new("RGB",(size*2+12,size+145),"#b9c3cf")
    joined.paste(a,(0,0));joined.paste(b,(size+12,0))
    joined.save(out/"comparison.png")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat",type=float,required=True)
    parser.add_argument("--lon",type=float,required=True)
    parser.add_argument("--size-m",type=float,default=1000)
    parser.add_argument("--as-of",type=dt.date.fromisoformat,default=dt.datetime.now(UTC).date())
    parser.add_argument("--historical",type=dt.date.fromisoformat)
    parser.add_argument("--exclude-id",action="append",default=[])
    parser.add_argument("--out",type=pathlib.Path,required=True)
    args=parser.parse_args()
    if not -80 < args.lat < 80 or not -180 < args.lon < 180 or not 100 <= args.size_m <= 20000:
        parser.error("Use latitude (-80,80), longitude (-180,180), size 100–20000 m")
    b=bbox(args.lat,args.lon,args.size_m)
    if b[0]<-180 or b[2]>180:
        parser.error("Antimeridian-spanning crop unsupported")
    if args.historical and args.historical > args.as_of:
        parser.error("Historical date must not be later than as-of")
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
    def search(target, recent, stem):
        evaluated=set()
        for days in ([45,90] if recent else [30,60]):
            start=target-dt.timedelta(days=days)
            end=target if recent else min(target+dt.timedelta(days=days),args.as_of)
            if start>end:
                continue
            candidates=gather(b,start,end,report["catalog_attempts"])
            result=choose(candidates,target,recent,b,out,stem,set(args.exclude_id),report["candidates"],evaluated)
            if result:
                return result
        return None
    current=search(args.as_of,True,"recent")
    target=args.historical or six_months_before(dt.date.fromisoformat(current["date"]) if current else args.as_of)
    historical=search(target,False,"historical")
    report.update({"recent":current,"historical":historical,"historical_target":str(target),
                   "historical_reference":"selected recent acquisition" if current and not args.historical else "explicit target" if args.historical else "as-of date (recent missing)",
                   "native_rgb_resolution_m":10,"display_note":"Enlarged, no added spatial detail"})
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    render(out,current,historical,target,bool(args.historical))
    print(json.dumps({k:report[k] for k in ("recent","historical","historical_target")},ensure_ascii=False))
    return 0 if current and historical else 2

if __name__=="__main__":
    raise SystemExit(main())
