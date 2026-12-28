import datetime as dt
import pathlib
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
import satellite_monitor as m

class Tests(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(m.six_months_before(dt.date(2026,8,31)),dt.date(2026,2,28))
        self.assertEqual(m.six_months_before(dt.date(2026,1,1)),dt.date(2025,7,1))

    def test_quality(self):
        q=m.scl_quality(np.array([4,5,6,8,9,10,3,11,0,1,2,7]))
        self.assertEqual(q["clear_pct"],25)
        self.assertEqual(q["cloud_pct"],25)
        self.assertFalse(m.eligible(q))
        self.assertTrue(m.eligible(m.scl_quality(np.full((3,4),5))))

    def test_bbox(self):
        w,s,e,n=m.bbox(45,10,1000)
        self.assertAlmostEqual((w+e)/2,10)
        self.assertAlmostEqual((s+n)/2,45)
        self.assertGreater(e-w,n-s)

    def test_selection_and_fallback(self):
        def f(day,i):
            return {"id":i,"properties":{"datetime":day+"T08:00:00Z","platform":"sentinel-2a"},"assets":{"visual":{"href":"v"},"scl":{"href":"s"}}}
        candidates=[("Earth Search",f("2026-12-01","old")),("Earth Search",f("2026-12-02","bad")),("Microsoft Planetary Computer",f("2026-12-02","good"))]
        def crop(p,href,b,dest,kind):
            if p=="Earth Search": raise RuntimeError("HTTP 403")
            if kind=="PNG": Image.new("RGB",(30,30)).save(dest)
        with tempfile.TemporaryDirectory() as td, patch.object(m,"crop",side_effect=crop), patch.object(m,"quality",return_value=m.scl_quality(np.full((5,5),5))):
            out=pathlib.Path(td)
            log=[]
            r=m.choose(candidates,dt.date(2026,12,2),True,[0,0,1,1],out,"recent",set(),log,set())
            self.assertEqual(r["id"],"good")
            self.assertEqual(log[0]["error"],"HTTP 403")
            m.render(out,r,None,dt.date(2026,6,2))
            self.assertTrue((out/"comparison.png").is_file())
            self.assertTrue((out/"recent.png").is_file())
            self.assertFalse((out/"historical.png").exists())

    def test_acquisition_dedup(self):
        def feature(id,uri,platform,time,orbit=None):
            return {"id":id,"properties":{"platform":platform,"datetime":time,"s2:product_uri":uri,"sat:relative_orbit":orbit}}
        a=feature("earth","S2A_MSIL2A_20261201T085241_N0513_R107_T37UDB_20261201T121504.SAFE","sentinel-2a","2026-12-01T08:54:45Z")
        b=feature("ms","S2A_MSIL2A_20261201T085241_N0513_R107_T37UDB_20261201T121504.SAFE","Sentinel-2A","2026-12-01T08:52:41Z",107)
        c=feature("other","S2B_MSIL2A_20261201T084229_N0513_R064_T37UDB_20261201T105354.SAFE","sentinel-2b","2026-12-01T08:42:29Z",64)
        aa,bb,cc=[m.metadata("test",x,[1,2,3,4]) for x in (a,b,c)]
        self.assertTrue(m.same_acquisition(aa,bb))
        self.assertFalse(m.same_acquisition(aa,cc))
        bb["relative_orbit"]=108
        self.assertFalse(m.same_acquisition(aa,bb))

    def test_alternatives_exact_dates_cloudy_fallback_and_dedup(self):
        def f(day,i,plat,orbit):
            return {"id":i,"properties":{"datetime":day+"T08:00:00Z","platform":plat,"sat:relative_orbit":orbit},"assets":{"visual":{"href":i},"scl":{"href":i}}}
        historical=f("2026-06-01","old","sentinel-2a",1)
        recent=f("2026-12-01","new","sentinel-2a",1)
        b=[1,2,3,4]; mains=[dict(m.metadata("Earth Search",x,b),cloud_pct=0) for x in (historical,recent)]
        def gather(bounds,start,end,log,collection):
            self.assertEqual(start,end)
            if collection=="landsat-c2-l2": return []
            d=str(start)
            return [("Earth Search",f(d,"duplicate-"+d,"sentinel-2a",1)),
                    ("Earth Search",f(d,"fail-"+d,"sentinel-2b",2)),
                    ("Microsoft Planetary Computer",f(d,"success-"+d,"sentinel-2b",2)),
                    ("Microsoft Planetary Computer",f(d,"extra-duplicate-"+d,"sentinel-2b",2)),
                    ("Earth Search",f("2026-05-01","wrong","sentinel-2c",3))]
        def crop(p,href,b,dest,kind):
            if href.startswith("fail") and kind=="PNG": raise RuntimeError("HTTP 403")
            if kind=="PNG": Image.new("RGB",(30,30)).save(dest)
        with tempfile.TemporaryDirectory() as td, patch.object(m,"crop",side_effect=crop), patch.object(m,"quality",return_value=m.scl_quality(np.full((5,5),9))),patch.object(m,"gather",side_effect=gather):
            out=pathlib.Path(td); errors=[]
            result=m.alternative_images(b,out,mains,set(),[],errors)
            self.assertEqual([x["date"] for x in result],["2026-06-01","2026-12-01"])
            self.assertTrue(all(x["quality_status"]=="warning" and x["cloud_pct"]==100 and x["alternative_kind"]=="same_source_cloud_variant" for x in result))
            self.assertEqual(len(errors),2)
            self.assertTrue(all(x["provider"]=="Microsoft Planetary Computer" for x in result))
            m.render(out,None,None,dt.date(2026,6,1),alternatives=result)
            self.assertTrue(all((out/x["display_image"]).is_file() for x in result))

    def test_chronological_left_right(self):
        with tempfile.TemporaryDirectory() as td:
            out=pathlib.Path(td)
            Image.new("RGB",(10,10),(255,0,0)).save(out/"old.png")
            Image.new("RGB",(10,10),(0,0,255)).save(out/"new.png")
            a={"date":"2026-06-01","platform":"sentinel-2a","provider":"Earth Search","image":"old.png"}
            b={"date":"2026-12-01","platform":"sentinel-2a","provider":"Earth Search","image":"new.png"}
            m.render(out,b,a,dt.date(2026,6,1))
            with Image.open(out/"comparison.png") as im:
                self.assertEqual(im.getpixel((400,600)),(255,0,0))
                self.assertEqual(im.getpixel((1200,600)),(0,0,255))

    def test_landsat_qa(self):
        q=m.landsat_qa_quality(np.array([0,8,2,4,16,32,1,1],dtype=np.uint16))
        self.assertEqual(q["qa_cloud_pct"],37.5)
        self.assertEqual(q["qa_no_data_pct"],25)
        self.assertEqual(q["qa_clear_pct"],12.5)

    def test_no_alternatives_and_missing_scl(self):
        day=dt.date(2026,6,1)
        f={"id":"alternate","properties":{"datetime":str(day)+"T08:00:00Z","platform":"sentinel-2b"},"assets":{"visual":{"href":"v"}}}
        main={"id":"main","date":str(day),"platform":"sentinel-2a"}
        with tempfile.TemporaryDirectory() as td, patch.object(m,"gather",return_value=[]):
            self.assertEqual(m.alternative_images([1,2,3,4],pathlib.Path(td),[main],set(),[],[]),[])
        def gather(bounds,start,end,log,collection):
            return [("Earth Search",f)] if collection=="sentinel-2-l2a" else []
        def crop(p,href,b,dest,kind):
            Image.new("RGB",(20,20)).save(dest)
        with tempfile.TemporaryDirectory() as td, patch.object(m,"gather",side_effect=gather),patch.object(m,"crop",side_effect=crop):
            r=m.alternative_images([1,2,3,4],pathlib.Path(td),[main],set(),[],[])
            self.assertEqual(r,[])  # unverified same-source cloud difference is not an alternative

    def test_independent_source_rule(self):
        main={"platform":"sentinel-2a","provider":"Earth Search","cloud_pct":2}
        same={"platform":"sentinel-2b","provider":"Microsoft Planetary Computer","cloud_pct":4}
        self.assertEqual(m.alternative_kind(same,main),"same_source_excluded")
        same["cloud_pct"]=78
        self.assertEqual(m.alternative_kind(same,main),"same_source_cloud_variant")
        independent={"platform":"landsat-8","provider":"Earth Search","qa_cloud_pct":4}
        self.assertEqual(m.alternative_kind(independent,main),"independent_source")

    def test_priority_stop_and_fallback(self):
        image={"quality_status":"usable"}
        self.assertFalse(m.should_expand(False,image,image))
        self.assertTrue(m.should_expand(True,image,image))
        self.assertTrue(m.should_expand(False,None,image))
        self.assertTrue(m.should_expand(False,image,None))

    def test_aoi_geojson_and_exact_source_link(self):
        ring=m.aoi_geojson([1,2,3,4])["features"][0]["geometry"]["coordinates"][0]
        self.assertEqual(ring[0],ring[-1])
        self.assertEqual(len(ring),5)
        f={"id":"example-item","collection":"sentinel-2-l2a",
           "properties":{"datetime":"2026-06-01T10:00:00Z","platform":"sentinel-2a"}}
        r=m.metadata("Earth Search",f,[1,2,3,4])
        self.assertEqual(r["source_url"],"https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/example-item")
        self.assertNotIn("?",r["source_url"])

if __name__=="__main__":
    unittest.main()
