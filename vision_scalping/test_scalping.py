import base64
import io
import json
import unittest
from dataclasses import asdict
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import app
from candles import Bar, describe
from engine import ChartError, Scene, decide

def series(up=True, minutes=1):
    sign = 1 if up else -1
    start = 1788307200000
    result = []
    for i in range(40):
        o = 4000 + sign * i
        c = o + sign * .8
        result.append(Bar(start + i*minutes*60000,o,max(o,c)+.1,min(o,c)-.1,c))
    return result

def csv_bytes(rows):
    return ("time,open,high,low,close\n" + "\n".join(",".join(map(str,row)) for row in rows)).encode()

def photo():
    blob = io.BytesIO()
    Image.new("RGB",(500,800)).save(blob, format="PNG")
    return blob.getvalue()

def obs(**overrides):
    facts = dict(market="XAUUSD",tf="M1",bars=24,readable=True,
                 entry=asdict(Scene("DOWN","DOWN","UP","UP","UP","LOWER","SHOCK","FAILED_UP","UP")),
                 context_market="UNKNOWN",context_tf="UNKNOWN",context_trend="UNKNOWN")
    facts.update(overrides)
    return facts

class RuleTest(unittest.TestCase):
    def test_false_break_and_retest_outweigh_stale_opposite_drift(self):
        for trend,side,ans in (("DOWN","UP","BUY"),("UP","DOWN","SELL")):
            for event in ("FAILED","RETEST","SHIFT"):
                s = Scene(trend,trend,side,side,side,"MIDDLE","SHOCK",event+"_"+side,trend)
                self.assertEqual(decide(s,"XAUUSD","M1+M5","conservative",trend),ans)

    def test_mirror_symmetry_and_no_permanent_tie_bias(self):
        for market in ("XAUUSD","BTCUSD","US500"):
            for tf in ("M1","M5"):
                for mode in ("aggressive","balanced","conservative"):
                    self.assertNotEqual(decide(describe(series(True)),market,tf,mode),
                                        decide(describe(series(False)),market,tf,mode))
        for side,out in (("UP","BUY"),("DOWN","SELL")):
            s=Scene("RANGE","NONE","NONE","NONE","NONE","MIDDLE","COMPRESSION","NONE",side)
            self.assertEqual(decide(s,"XAUUSD","M1"),out)
        with self.assertRaises(ChartError):
            decide(Scene("RANGE","NONE","NONE","NONE","NONE","MIDDLE","NORMAL","NONE","NONE"),"XAUUSD","M1")

class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app.app)
        self.form={"market":"XAUUSD","tf":"M1","mode":"balanced"}

    def upload(self, main, second=None, **options):
        files={"chart":main}
        if second:
            files["context"]=second
        return self.client.post("/analyze",data=dict(self.form,**options),files=files)

    def test_render_and_real_ohlc_contract(self):
        self.assertEqual(self.client.get("/health").json()["version"],"pro-max-v2.0")
        page=self.client.get("/")
        self.assertIn("PRO MAX 2",page.text)
        self.assertNotIn("{{BENCHMARK_ROWS}}",page.text)
        with patch.object(app,"provider_observe",side_effect=AssertionError("CSV reached image provider")):
            previous=None
            for up in (True, False):
                rows=series(up)
                r=self.upload(("gold.csv",csv_bytes(rows),"text/csv"))
                self.assertEqual(r.status_code,200)
                self.assertEqual(set(r.json()),{"analysis"})
                self.assertIn(r.json()["analysis"],{"BUY","SELL"})
                self.assertNotEqual(r.json()["analysis"],previous)
                previous=r.json()["analysis"]
                rows[-1]=Bar(rows[-1].time,9100,9999,20,300)
                self.assertEqual(self.upload(("gold.csv",csv_bytes(rows),"text/csv")).json(),r.json())

    def test_missing_candle_and_wrong_frame_are_rejected(self):
        rows=series()
        for bad in (rows[-10:],rows[:23]+rows[24:],rows[::-1],
                    rows[:-1]+[Bar(rows[-1].time,1,.2,5,3)]):
            self.assertIn("error",self.upload(("chart.csv",csv_bytes(bad),"text/csv")).json())
        self.assertIn("error",self.upload(("gold.csv",csv_bytes(rows),"text/csv"),tf="M5").json())

    def test_context_is_aligned_and_not_taken_from_the_future(self):
        rows=series()
        other=series(minutes=5)
        # Shift the M5 window back so its open bar begins 4 minutes before the M1 open bar.
        start=rows[-1].time-4*60000-other[-1].time
        ctx=[b._replace(time=b.time+start) for b in other]
        m=("M1.csv",csv_bytes(rows),"text/csv")
        self.assertEqual(self.upload(m,("M5.csv",csv_bytes(ctx),"text/csv"),tf="M1+M5").status_code,200)
        self.assertIn("error",self.upload(m,("M5.csv",csv_bytes(other),"text/csv"),tf="M1+M5").json())

    def test_image_and_shortcut_return_one_direction(self):
        data=photo()
        fake="unit-test-placeholder"
        with patch.object(app,"provider_observe",return_value=obs()) as provider:
            r=self.upload(("chart.png",data,"image/png"),key=fake)
            self.assertEqual(r.json(),{"analysis":"BUY"})
            self.assertTrue(provider.call_args.args[1][0].startswith("data:image/jpeg;base64,"))
            self.assertEqual(self.client.post("/shortcut/analyze",json=dict(self.form,key=fake,
                             chart=base64.b64encode(data).decode())).json(),r.json())
            self.assertNotIn(fake,r.text)

    def test_bad_images_wrong_markets_and_missing_key_are_errors(self):
        data=photo()
        self.assertEqual(self.upload(("a.jpg",data,"image/jpeg")).status_code,400)
        for observation in (obs(market="BTCUSD"),obs(tf="M5"),obs(readable=False),obs(bars=1),obs(entry={})):
            with patch.object(app,"provider_observe",return_value=observation):
                r=self.upload(("chart.png",data,"image/png"),key="unit-test-placeholder")
                self.assertEqual(r.status_code,422)
                self.assertNotIn("analysis",r.json())
        self.assertEqual(self.upload(("bad.jpg",b"broken","image/jpeg"),key="test").status_code,400)

    def test_no_second_image_and_no_label_leak_in_vision_payload(self):
        captured={}
        result={"choices":[{"finish_reason":"stop","message":{"content":json.dumps(obs())}}]}
        class FakeResponse(io.BytesIO):
            pass
        def post(request,timeout):
            captured.update(json.loads(request.data))
            return FakeResponse(json.dumps(result).encode())
        with patch("urllib.request.urlopen",side_effect=post):
            app.provider_observe("unit-test-placeholder",["data:image/jpeg;base64,QQ=="])
        self.assertTrue(captured["response_format"]["json_schema"]["strict"])
        self.assertNotIn("Selected market",captured["messages"][1]["content"][0]["text"])
        self.assertEqual(len(captured["messages"][1]["content"]),2)

if __name__=="__main__":
    unittest.main()
