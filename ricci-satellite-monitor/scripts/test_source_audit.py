import datetime as dt
import unittest
from unittest.mock import patch
import source_audit as a

class AuditTests(unittest.TestCase):
    def test_exact_day_and_real_timestamp(self):
        day="2026-06-04"
        self.assertEqual(a.exact_range(day),("2026-06-04T00:00:00Z","2026-06-05T00:00:00Z"))
        features=[{"id":"right","properties":{"acquired":day+"T08:00:00Z"}},{"id":"wrong","properties":{"acquired":"2026-06-05T00:00:00Z"}}]
        self.assertEqual([x["id"] for x in a.features_summary(features,day)],["right"])
    def test_access_denied_not_no_coverage(self):
        with patch.object(a,"request",side_effect=RuntimeError("HTTP 401")):
            r=a.probe("PlanetScope","2026-06-04",[1,2,3,4])
        self.assertEqual(r["status"],"auth_required")
    def test_anonymous_airbus_is_not_definitive(self):
        with patch.dict("os.environ",{"AIRBUS_ACCESS_TOKEN":""}),patch.object(a,"request",return_value={"features":[],"totalResults":0}):
            r=a.probe("Airbus OneAtlas","2026-06-04",[1,2,3,4])
        self.assertEqual(r["status"],"partial_no_match")
    def test_unexpected_schema_is_failure(self):
        with patch.object(a,"request",return_value={"message":"login"}):
            self.assertEqual(a.probe("PlanetScope","2026-06-04",[1,2,3,4])["status"],"failed")
    def test_wayback_acquisition_not_release(self):
        fixture={"results":[{"attributes":{"SRC_DATE":"20240712","SRC_DESC":"WV02","NICE_DESC":"Vantor","SRC_RES":"0.5"}}]}
        i={"itemTitle":"World Imagery (Wayback 2026-12-17)","metadataLayerUrl":"https://metadata.maptiles.arcgis.com/arcgis/rest/services/x/MapServer"}
        with patch.object(a,"request",return_value=fixture):
            actual=a.esri_identify(i,[1,2,3,4])
        self.assertEqual(actual[0]["capture_date"],"2024-07-12")
        self.assertEqual(actual[0]["release_date"],"2026-12-17")
    def test_unchecked_browser_tasks_are_pending(self):
        with patch.object(a,"probe",side_effect=lambda s,d,b,p:{"source":s,"date":d,"status":"no_exact_match"}),patch.object(a,"esri_wayback",return_value={"source":"Esri World Imagery Wayback","status":"no_exact_match"}):
            r=a.run([1,2,3,4],["2026-06-04","2026-12-01"],"2026-12-28")
        self.assertEqual(len(r["api_checks"]),13)
        self.assertEqual(len(r["browser_tasks"]),11)
        self.assertEqual(r["status"],"browser_followup_required")
        self.assertTrue(all(x["status"]=="pending_browser_check" for x in r["browser_tasks"]))

    def test_missing_main_retains_requested_target(self):
        r=a.dates_from_report({"historical":None,"historical_target":"2026-06-01","recent":{"date":"2026-12-01"},"as_of":"2026-12-28"})
        self.assertEqual(r["historical"],{"date":"2026-06-01","basis":"requested target"})
        self.assertEqual(r["recent"]["date"],"2026-12-01")
    def test_browser_reconciliation_requires_real_evidence(self):
        task={"source":"PlanetScope","dates":["2026-06-04"],"status":"pending_browser_check"}
        audit={"browser_tasks":[task]}
        with self.assertRaises(ValueError):
            a.reconcile_browser(audit,[{"source":"PlanetScope","date":"2026-06-04","status":"auth_required"}])
        row={"source":"PlanetScope","date":"2026-06-04","status":"auth_required","evidence":"HTTP 401"}
        self.assertEqual(a.reconcile_browser(audit,[row])["status"],"browser_results_documented")
        with self.assertRaises(ValueError):
            a.reconcile_browser(audit,[dict(row,status="dated_preview",capture_date="2026-06-05")])

if __name__=="__main__": unittest.main()
