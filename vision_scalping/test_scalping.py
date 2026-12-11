import base64
import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import app
from engine import evaluate


def observation(**changes):
    result = {
        "market": "BTCUSD", "timeframe": "M1", "readable": "YES", "right_edge": "YES",
        "closed_candles": 16, "direction": "BUY", "setup": "SWEEP_RECLAIM_UP",
        "closed_confirmation": "YES", "trend": "UP", "move_extended": "NO", "opposing_barrier": "NO",
        "range_position": "UNKNOWN", "range_rejection": "UNKNOWN", "range_breakout": "UNKNOWN",
        "reversal": "UNKNOWN", "volatility": "UNKNOWN",
        "context_market": "UNKNOWN", "context_timeframe": "UNKNOWN", "context_trend": "UNKNOWN",
        "observation": "استعادة مستوى بعد سحب سيولة.",
    }
    result.update(changes)
    return result


def image_bytes():
    output = io.BytesIO()
    Image.new("RGB", (600, 900), "white").save(output, "PNG")
    return output.getvalue()


class SignalEngineTests(unittest.TestCase):
    def test_confirmed_reversal_supplies_missing_direction(self):
        for reversal, expected in (("BULLISH", "BUY"), ("BEARISH", "SELL")):
            obs = observation(direction="UNKNOWN", trend="UNKNOWN", setup="NONE", reversal=reversal)
            result = evaluate(obs, "BTCUSD", "M1", "balanced")
            self.assertEqual(result["analysis"], expected)
            self.assertIn("انعكاس", result["setup"])

    def test_unconfirmed_reversal_does_not_create_direction(self):
        obs = observation(direction="UNKNOWN", trend="UNKNOWN", setup="NONE", reversal="BULLISH", closed_confirmation="NO")
        self.assertIn("error", evaluate(obs, "BTCUSD", "M1", "balanced"))

    def test_conflict_and_high_volatility_are_visible(self):
        obs = observation(direction="SELL", reversal="BULLISH", volatility="HIGH")
        result = evaluate(obs, "BTCUSD", "M1", "balanced")
        self.assertEqual(result["analysis"], "SELL")
        self.assertIn("تقلب مرتفع", result["warning"])
        self.assertIn("تعاكس", result["warning"])

    def test_opposing_breakout_blocks_reversal_fallback(self):
        obs = observation(direction="UNKNOWN", trend="RANGE", setup="NONE", reversal="BULLISH", range_breakout="DOWN")
        self.assertIn("error", evaluate(obs, "BTCUSD", "M1", "balanced"))

    def test_range_confirmed_lower_and_upper_rejections(self):
        for position, rejection, expected, initial in (("LOWER", "BULLISH", "BUY", "SELL"), ("UPPER", "BEARISH", "SELL", "BUY")):
            with self.subTest(position=position):
                obs = observation(trend="RANGE", range_position=position, range_rejection=rejection,
                                  range_breakout="NONE", direction=initial)
                result = evaluate(obs, "BTCUSD", "M1", "balanced")
                self.assertEqual(result["analysis"], expected)
                self.assertIn("النطاق", result["setup"])

    def test_unconfirmed_bounce_breakout_and_middle_do_not_force_reversal(self):
        for change in ({"closed_confirmation": "NO"}, {"range_breakout": "DOWN"},
                       {"range_position": "MIDDLE"}, {"range_rejection": "UNKNOWN"}):
            obs = observation(trend="RANGE", range_position="LOWER", range_rejection="BULLISH",
                              range_breakout="NONE", direction="SELL")
            obs.update(change)
            result = evaluate(obs, "BTCUSD", "M1", "balanced")
            self.assertEqual(result["analysis"], "SELL")
            self.assertTrue(result["warning"])

    def test_readable_chart_returns_model_direction(self):
        for side in ("BUY", "SELL"):
            with self.subTest(side=side):
                actual = evaluate(observation(direction=side, setup="NONE"), "BTCUSD", "M1", "balanced")
                self.assertEqual(actual["analysis"], side)
                self.assertNotIn("error", actual)

    def test_no_named_setup_or_momentum_still_returns_direction(self):
        for setup in ("NONE", "UNKNOWN", "MOMENTUM_UP"):
            for mode in ("aggressive", "balanced", "conservative"):
                with self.subTest(setup=setup, mode=mode):
                    actual = evaluate(observation(setup=setup, closed_confirmation="NO"), "BTCUSD", "M1", mode)
                    self.assertEqual(actual["analysis"], "BUY")

    def test_fallback_uses_visible_trend_or_confirmed_setup(self):
        obs = observation(direction="UNKNOWN", setup="BREAK_RETEST_DOWN", trend="RANGE")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "balanced")["analysis"], "SELL")
        obs.update(setup="NONE", trend="UP")
        self.assertEqual(evaluate(obs, "BTCUSD", "M1", "balanced")["analysis"], "BUY")
        obs["trend"] = "UNKNOWN"
        self.assertIn("error", evaluate(obs, "BTCUSD", "M1", "balanced"))

    def test_unreadable_or_definitely_wrong_market_is_an_error(self):
        for change in ({"readable": "NO"}, {"readable": "UNKNOWN"}, {"market": "XAUUSD"},
                       {"timeframe": "M5"}, {"closed_candles": 2}):
            with self.subTest(change=change):
                actual = evaluate(observation(**change), "BTCUSD", "M1", "balanced")
                self.assertIn("error", actual)
                self.assertNotIn("analysis", actual)

    def test_unknown_labels_do_not_prevent_direction_but_warn(self):
        actual = evaluate(observation(market="UNKNOWN", timeframe="UNKNOWN", right_edge="UNKNOWN"),
                          "BTCUSD", "M1", "balanced")
        self.assertEqual(actual["analysis"], "BUY")
        self.assertIn("تعذر تأكيد", actual["warning"])

    def test_mixed_evidence_preserves_direction_and_surfaces_caveats(self):
        actual = evaluate(observation(move_extended="YES", opposing_barrier="YES", trend="DOWN"),
                          "BTCUSD", "M1", "balanced")
        self.assertEqual(actual["analysis"], "BUY")
        self.assertIn("الحركة ممتدة", actual["warning"])
        self.assertIn("حاجز معاكس", actual["warning"])
        self.assertIn("يعُاكس".replace("ُ", ""), actual["warning"])

    def test_opposing_m5_yields_direction_with_warning_and_wrong_context_errors(self):
        obs = observation(context_market="BTCUSD", context_timeframe="M5", context_trend="DOWN")
        actual = evaluate(obs, "BTCUSD", "M1+M5", "balanced")
        self.assertEqual(actual["analysis"], "BUY")
        self.assertIn("M5", actual["warning"])
        obs["context_market"] = "XAUUSD"
        self.assertIn("error", evaluate(obs, "BTCUSD", "M1+M5", "balanced"))

    def test_malformed_observation_is_an_error(self):
        for bad in ({}, None, observation(closed_candles=True), observation(direction="BUY NOW")):
            with self.subTest(bad=bad):
                self.assertIn("error", evaluate(bad, "BTCUSD", "M1", "balanced"))


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)
        self.form = {"market": "BTCUSD", "tf": "M1", "mode": "aggressive", "key": "test-key"}
        self.file = {"chart": ("chart.png", image_bytes(), "image/png")}

    def test_home_and_health(self):
        self.assertEqual(self.client.get("/health").json()["version"], "pro-max-snapshot-1.0")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("'WAIT'", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_mode_and_image_are_forwarded_to_model(self):
        with patch.object(app, "provider_observe", return_value=observation()) as provider:
            response = self.client.post("/analyze", data=self.form, files=self.file)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["analysis"], "BUY")
        self.assertEqual(provider.call_args.args[3], "aggressive")
        self.assertTrue(provider.call_args.args[4][0].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("test-key", response.text)

    def test_unreadable_chart_returns_error_not_signal(self):
        with patch.object(app, "provider_observe", return_value=observation(readable="NO")):
            response = self.client.post("/analyze", data=self.form, files=self.file)
        self.assertEqual(response.status_code, 422)
        self.assertIn("error", response.json())
        self.assertNotIn("analysis", response.json())

    def test_bad_images_do_not_reach_provider(self):
        with patch.object(app, "provider_observe") as provider:
            invalid = {"chart": ("bad.png", b"not a picture", "image/png")}
            self.assertEqual(self.client.post("/analyze", data=self.form, files=invalid).status_code, 400)
            provider.assert_not_called()

    def test_missing_context_is_explained(self):
        data = dict(self.form, tf="M1+M5")
        self.assertEqual(self.client.post("/analyze", data=data, files=self.file).status_code, 400)

    def test_auth_error_is_specific_and_does_not_expose_key(self):
        error = urllib.error.HTTPError("https://api.openai.com", 401, "unauthorized", {}, io.BytesIO(b'{}'))
        with patch.object(app, "provider_observe", side_effect=error):
            response = self.client.post("/analyze", data=self.form, files=self.file)
        self.assertEqual(response.status_code, 502)
        self.assertIn("401", response.json()["error"])
        self.assertNotIn("test-key", response.text)

    def test_provider_request_uses_mode_structured_output_and_high_detail(self):
        captured = {}
        result = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(observation())}}]}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read(self, *args): return json.dumps(result).encode()
        def fake_urlopen(req, timeout):
            captured.update(json.loads(req.data))
            return FakeResponse()
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            app.provider_observe("test-key", "BTCUSD", "M1", "aggressive", ["data:image/jpeg;base64,YQ=="])
        self.assertEqual(captured["response_format"]["type"], "json_schema")
        self.assertIn("aggressive", captured["messages"][1]["content"][0]["text"])
        self.assertEqual(captured["messages"][1]["content"][1]["image_url"]["detail"], "high")

    def test_iphone_shortcut_json_sends_decoded_image_and_returns_direction(self):
        encoded = base64.b64encode(image_bytes()).decode()
        payload = dict(self.form, chart=encoded[:50] + "\n" + encoded[50:])
        with patch.object(app, "provider_observe", return_value=observation()) as provider:
            response = self.client.post("/shortcut/analyze", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["analysis"], "BUY")
        self.assertEqual(provider.call_args.args[:4], ("test-key", "BTCUSD", "M1", "aggressive"))
        self.assertTrue(provider.call_args.args[4][0].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("test-key", response.text)

    def test_iphone_shortcut_rejects_bad_or_unreadable_images(self):
        with patch.object(app, "provider_observe") as provider:
            for chart in ("@@@", base64.b64encode(b"not an image").decode()):
                response = self.client.post("/shortcut/analyze", json=dict(self.form, chart=chart))
                self.assertEqual(response.status_code, 400)
            provider.assert_not_called()

    def test_iphone_shortcut_reports_missing_key_and_unsupported_context(self):
        payload = dict(self.form, chart=base64.b64encode(image_bytes()).decode())
        with patch.dict(app.os.environ, {"OPENAI_API_KEY": ""}):
            self.assertEqual(self.client.post("/shortcut/analyze", json=dict(payload, key="")).status_code, 503)
        self.assertEqual(self.client.post("/shortcut/analyze", json=dict(payload, tf="M1+M5")).status_code, 400)
        self.assertEqual(self.client.post("/shortcut/analyze", json=[]).status_code, 400)


if __name__ == "__main__":
    unittest.main()
