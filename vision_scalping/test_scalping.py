import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import app
from engine import evaluate


def good_observation(**changes):
    observation = {
        "market": "BTCUSD", "timeframe": "M1", "readable": "YES", "right_edge": "YES",
        "closed_candles": 16, "setup": "SWEEP_RECLAIM_UP", "closed_confirmation": "YES",
        "trend": "UP", "move_extended": "NO", "opposing_barrier": "NO",
        "context_market": "UNKNOWN", "context_timeframe": "UNKNOWN", "context_trend": "UNKNOWN",
        "observation": "استعادة مستوى بعد سحب سيولة.",
    }
    observation.update(changes)
    return observation


def image_bytes(width=600, height=900):
    output = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(output, "PNG")
    return output.getvalue()


class SignalEngineTests(unittest.TestCase):
    def check_wait(self, **changes):
        self.assertEqual(evaluate(good_observation(**changes), "BTCUSD", "M1", "balanced")["analysis"], "WAIT")

    def test_buy_and_sell_come_from_confirmed_patterns(self):
        self.assertEqual(evaluate(good_observation(), "BTCUSD", "M1", "balanced")["analysis"], "BUY")
        obs = good_observation(setup="BREAK_RETEST_DOWN", trend="DOWN")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "conservative")["analysis"], "SELL")

    def test_unclear_or_wrong_identity_never_returns_direction(self):
        for changes in ({"readable": "UNKNOWN"}, {"market": "UNKNOWN"}, {"market": "XAUUSD"},
                        {"timeframe": "M5"}, {"right_edge": "UNKNOWN"}, {"closed_candles": 5}):
            with self.subTest(changes=changes):
                self.check_wait(**changes)

    def test_forming_candle_or_conflicting_risk_never_returns_direction(self):
        for changes in ({"closed_confirmation": "NO"}, {"setup": "NONE"},
                        {"move_extended": "UNKNOWN"}, {"opposing_barrier": "YES"}, {"trend": "DOWN"}):
            with self.subTest(changes=changes):
                self.check_wait(**changes)

    def test_aggressive_momentum_is_still_closed_and_not_extended(self):
        obs = good_observation(setup="MOMENTUM_UP", closed_candles=8)
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "aggressive")["analysis"], "BUY")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "balanced")["analysis"], "WAIT")
        obs["closed_confirmation"] = "NO"
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "aggressive")["analysis"], "WAIT")

    def test_conservative_requires_directional_alignment(self):
        obs = good_observation(trend="RANGE")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "balanced")["analysis"], "BUY")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "conservative")["analysis"], "WAIT")

    def test_m5_context_must_match_and_not_oppose(self):
        obs = good_observation(context_market="BTCUSD", context_timeframe="M5", context_trend="UP")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1+M5", "balanced")["analysis"], "BUY")
        for key, value in (("context_market", "XAUUSD"), ("context_timeframe", "M1"),
                           ("context_trend", "DOWN"), ("context_trend", "UNKNOWN")):
            with self.subTest(key=key, value=value):
                bad = dict(obs, **{key: value})
                self.assertEqual(evaluate(bad, "BTCUSD", "M1+M5", "balanced")["analysis"], "WAIT")

    def test_malformed_or_untrusted_model_output_fails_closed(self):
        for bad in ({}, None, good_observation(closed_candles=True),
                    good_observation(setup="BUY"), dict(good_observation(), extra="x")):
            with self.subTest(bad=bad):
                self.assertEqual(evaluate(bad, "BTCUSD", "M1", "balanced")["analysis"], "WAIT")


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)
        self.form = {"market": "BTCUSD", "tf": "M1", "mode": "balanced", "key": "test-key"}
        self.file = {"chart": ("chart.png", image_bytes(), "image/png")}

    def test_health_and_home_do_not_require_key(self):
        self.assertEqual(self.client.get("/health").json()["version"], "scalping-independent-1.0")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("EXECUTE SCALP", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_provider_is_called_with_image_then_filters(self):
        with patch.object(app, "provider_observe", return_value=good_observation()) as provider:
            response = self.client.post("/analyze", data=self.form, files=self.file)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["analysis"], "BUY")
        self.assertTrue(provider.call_args.args[3][0].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("test-key", response.text)

    def test_bad_images_never_reach_the_provider(self):
        with patch.object(app, "provider_observe") as provider:
            invalid = {"chart": ("bad.png", b"not a picture", "image/png")}
            self.assertEqual(self.client.post("/analyze", data=self.form, files=invalid).status_code, 400)
            small = {"chart": ("small.png", image_bytes(100, 200), "image/png")}
            self.assertEqual(self.client.post("/analyze", data=self.form, files=small).status_code, 400)
            provider.assert_not_called()

    def test_missing_context_is_explained(self):
        data = dict(self.form, tf="M1+M5")
        self.assertEqual(self.client.post("/analyze", data=data, files=self.file).status_code, 400)

    def test_context_image_is_sent_and_validated(self):
        data = dict(self.form, tf="M1+M5")
        files = dict(self.file, context=("m5.png", image_bytes(), "image/png"))
        observed = good_observation(context_market="BTCUSD", context_timeframe="M5", context_trend="DOWN")
        with patch.object(app, "provider_observe", return_value=observed) as provider:
            response = self.client.post("/analyze", data=data, files=files)
        self.assertEqual(response.json()["analysis"], "WAIT")
        self.assertEqual(len(provider.call_args.args[3]), 2)

    def test_provider_auth_error_is_safe_and_specific(self):
        error = urllib.error.HTTPError("https://api.openai.com", 401, "unauthorized", {}, io.BytesIO(b'{}'))
        with patch.object(app, "provider_observe", side_effect=error):
            response = self.client.post("/analyze", data=self.form, files=self.file)
        self.assertEqual(response.status_code, 502)
        self.assertIn("401", response.json()["error"])
        self.assertNotIn("test-key", response.text)

    def test_provider_request_uses_structured_observation_and_high_detail(self):
        captured = {}
        result = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(good_observation())}}]}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read(self, *args): return json.dumps(result).encode()
        def fake_urlopen(req, timeout):
            captured.update(json.loads(req.data))
            return FakeResponse()
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            app.provider_observe("test-key", "BTCUSD", "M1", ["data:image/jpeg;base64,YQ=="])
        self.assertEqual(captured["response_format"]["type"], "json_schema")
        self.assertEqual(captured["messages"][1]["content"][1]["image_url"]["detail"], "high")


if __name__ == "__main__":
    unittest.main()
