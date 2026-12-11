"""Directional decisions from model-observed chart features.

These are design filters, not measured probabilities or guarantees. All image
observations still come from a fallible model; there is no market-data feed.
"""

MARKETS = {"BTCUSD", "XAUUSD", "US500"}
MODES = {"aggressive", "balanced", "conservative"}
TIMEFRAMES = {"M1", "M5", "M1+M5"}
MARKET_ENUM = ["BTCUSD", "XAUUSD", "US500", "UNKNOWN"]
TF_ENUM = ["M1", "M5", "UNKNOWN"]
TREND_ENUM = ["UP", "DOWN", "RANGE", "UNKNOWN"]
YN_ENUM = ["YES", "NO", "UNKNOWN"]
SETUPS = ["SWEEP_RECLAIM_UP", "SWEEP_RECLAIM_DOWN", "BREAK_RETEST_UP",
          "BREAK_RETEST_DOWN", "MOMENTUM_UP", "MOMENTUM_DOWN", "NONE", "UNKNOWN"]

OBSERVATION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "market": {"type": "string", "enum": MARKET_ENUM},
        "timeframe": {"type": "string", "enum": TF_ENUM},
        "readable": {"type": "string", "enum": YN_ENUM},
        "right_edge": {"type": "string", "enum": YN_ENUM},
        "closed_candles": {"type": "integer", "minimum": 0, "maximum": 300},
        "direction": {"type": "string", "enum": ["BUY", "SELL", "UNKNOWN"]},
        "setup": {"type": "string", "enum": SETUPS},
        "closed_confirmation": {"type": "string", "enum": YN_ENUM},
        "trend": {"type": "string", "enum": TREND_ENUM},
        "range_position": {"type": "string", "enum": ["LOWER", "MIDDLE", "UPPER", "UNKNOWN"]},
        "range_rejection": {"type": "string", "enum": ["BULLISH", "BEARISH", "NONE", "UNKNOWN"]},
        "range_breakout": {"type": "string", "enum": ["UP", "DOWN", "NONE", "UNKNOWN"]},
        "reversal": {"type": "string", "enum": ["BULLISH", "BEARISH", "NONE", "UNKNOWN"]},
        "volatility": {"type": "string", "enum": ["HIGH", "NORMAL", "LOW", "UNKNOWN"]},
        "move_extended": {"type": "string", "enum": YN_ENUM},
        "opposing_barrier": {"type": "string", "enum": YN_ENUM},
        "context_market": {"type": "string", "enum": MARKET_ENUM},
        "context_timeframe": {"type": "string", "enum": TF_ENUM},
        "context_trend": {"type": "string", "enum": TREND_ENUM},
        "observation": {"type": "string"},
    },
    "required": ["market", "timeframe", "readable", "right_edge", "closed_candles", "direction",
                 "setup", "closed_confirmation", "trend", "range_position", "range_rejection", "range_breakout", "reversal", "volatility", "move_extended",
                 "opposing_barrier", "context_market", "context_timeframe",
                 "context_trend", "observation"],
}

ERRORS = {
    "invalid_observation": "تعذرت قراءة بيانات الشارت بشكل موثوق.",
    "unreadable": "الصورة أو آخر الشموع غير واضحة؛ أرسل لقطة أوضح تشمل اسم الأصل والفريم.",
    "symbol_or_timeframe": "الأصل أو الفريم الظاهر لا يطابق الاختيار. اختر الإعداد الصحيح.",
    "insufficient_bars": "لا تظهر شموع كافية للقراءة. أرفق صورة أوضح للشارت.",
    "no_direction": "تعذرت قراءة اتجاه من الصورة. أرفق شارتًا أوضح.",
    "context": "صورة M5 لا تطابق الأصل أو الفريم المختار.",
}


def _valid(obs):
    if not isinstance(obs, dict) or set(obs) != set(OBSERVATION_SCHEMA["required"]):
        return False
    for key, spec in OBSERVATION_SCHEMA["properties"].items():
        value = obs[key]
        if spec["type"] == "string":
            if not isinstance(value, str) or len(value) > 500:
                return False
            if "enum" in spec and value not in spec["enum"]:
                return False
        elif type(value) is not int or not 0 <= value <= 300:
            return False
    return True


def _error(code):
    return {"error": ERRORS[code], "code": code}


def evaluate(obs, market, timeframe, mode):
    """Return a directional estimate for readable charts, with visible caveats."""
    if market not in MARKETS or timeframe not in TIMEFRAMES or mode not in MODES or not _valid(obs):
        return _error("invalid_observation")
    expected_tf = "M1" if timeframe == "M1+M5" else timeframe
    if obs["readable"] != "YES":
        return _error("unreadable")
    if obs["market"] not in {market, "UNKNOWN"} or obs["timeframe"] not in {expected_tf, "UNKNOWN"}:
        return _error("symbol_or_timeframe")
    if obs["closed_candles"] < 3:
        return _error("insufficient_bars")
    if timeframe == "M1+M5" and (obs["context_market"] not in {market, "UNKNOWN"}
                                 or obs["context_timeframe"] not in {"M5", "UNKNOWN"}):
        return _error("context")
    setup = obs["setup"]
    decision = obs["direction"]
    range_side = None
    if obs["trend"] == "RANGE" and obs["closed_confirmation"] == "YES" and obs["range_breakout"] == "NONE":
        if obs["range_position"] == "LOWER" and obs["range_rejection"] == "BULLISH":
            range_side = "BUY"
        elif obs["range_position"] == "UPPER" and obs["range_rejection"] == "BEARISH":
            range_side = "SELL"
    if range_side:
        decision = range_side
    # A confirmed reversal may supply a missing direction, but conflicting
    # chart evidence should never be silently overwritten.
    reversal_side = {"BULLISH": "BUY", "BEARISH": "SELL"}.get(obs["reversal"])
    opposing_breakout = (reversal_side == "BUY" and obs["range_breakout"] == "DOWN") or (reversal_side == "SELL" and obs["range_breakout"] == "UP")
    confirmed_reversal = reversal_side if obs["closed_confirmation"] == "YES" and not opposing_breakout else None
    if decision == "UNKNOWN" and confirmed_reversal:
        decision = confirmed_reversal
    # If the model did not provide its preferred side, use only a visible,
    # confirmed setup or an explicit visible directional trend as a fallback.
    if decision == "UNKNOWN" and obs["closed_confirmation"] == "YES" and setup.endswith(("_UP", "_DOWN")):
        decision = "BUY" if setup.endswith("_UP") else "SELL"
    if decision == "UNKNOWN" and obs["trend"] in {"UP", "DOWN"}:
        decision = "BUY" if obs["trend"] == "UP" else "SELL"
    if decision == "UNKNOWN":
        return _error("no_direction")
    direction = "UP" if decision == "BUY" else "DOWN"
    opposite = "DOWN" if direction == "UP" else "UP"
    caveats = []
    if obs["volatility"] == "HIGH":
        caveats.append("تقلب مرتفع ظاهر في الشموع؛ قد يتغير السعر سريعًا")
    if confirmed_reversal and confirmed_reversal != decision:
        caveats.append("إشارة الانعكاس الظاهرة تعاكس الترجيح")
    if opposing_breakout:
        caveats.append("اختراق النطاق يعاكس الانعكاس المرصود")
    if obs["trend"] == "RANGE":
        if obs["range_position"] == "MIDDLE":
            caveats.append("السعر في وسط النطاق؛ الاتجاه أقل وضوحًا")
        elif not range_side and obs["range_breakout"] in {"NONE", "UNKNOWN"}:
            caveats.append("لم يظهر ارتداد مؤكد من حد النطاق")
        if obs["range_breakout"] == "UNKNOWN":
            caveats.append("تعذر تأكيد وجود اختراق للنطاق")
        if obs["range_breakout"] in {"UP", "DOWN"}:
            caveats.append("ظهر اختراق لحد النطاق؛ قد يتغير سلوك التذبذب")
    if obs["market"] == "UNKNOWN" or obs["timeframe"] == "UNKNOWN":
        caveats.append("تعذر تأكيد الأصل أو الفريم من الصورة")
    if obs["right_edge"] != "YES":
        caveats.append("تعذر تأكيد ظهور آخر الشارت")
    if obs["move_extended"] == "YES":
        caveats.append("الحركة ممتدة")
    if obs["opposing_barrier"] == "YES":
        caveats.append("يوجد حاجز معاكس قريب")
    if obs["trend"] == opposite:
        caveats.append("الاتجاه الظاهر يعاكس القرار")
    if timeframe == "M1+M5" and obs["context_trend"] == opposite:
        caveats.append("اتجاه M5 معاكس")
    names = {"SWEEP_RECLAIM": "سحب سيولة واستعادة", "BREAK_RETEST": "اختراق وإعادة اختبار", "MOMENTUM": "زخم مؤكد"}
    setup_matches = setup.endswith("_" + direction) and obs["closed_confirmation"] == "YES"
    pattern = names.get(setup.rsplit("_", 1)[0], "ترجيح من حركة الشموع") if setup_matches else "ترجيح من حركة الشموع"
    if range_side:
        pattern = "ارتداد مؤكد من حد النطاق"
    elif confirmed_reversal == decision:
        pattern = "انعكاس ظاهر بشمعة مغلقة"
    return {"analysis": decision, "setup": pattern,
            "reason": "تقدير وقت الصورة، وليس سعرًا حيًا.",
            "warning": "تنبيه: " + "؛ ".join(caveats) if caveats else "",
            "code": "directional"}
