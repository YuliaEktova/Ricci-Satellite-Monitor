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

if __name__=="__main__":
    unittest.main()
