"""Conservative, testable checks for model-observed chart features.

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
        "setup": {"type": "string", "enum": SETUPS},
        "closed_confirmation": {"type": "string", "enum": YN_ENUM},
        "trend": {"type": "string", "enum": TREND_ENUM},
        "move_extended": {"type": "string", "enum": YN_ENUM},
        "opposing_barrier": {"type": "string", "enum": YN_ENUM},
        "context_market": {"type": "string", "enum": MARKET_ENUM},
        "context_timeframe": {"type": "string", "enum": TF_ENUM},
        "context_trend": {"type": "string", "enum": TREND_ENUM},
        "observation": {"type": "string"},
    },
    "required": ["market", "timeframe", "readable", "right_edge", "closed_candles",
                 "setup", "closed_confirmation", "trend", "move_extended",
                 "opposing_barrier", "context_market", "context_timeframe",
                 "context_trend", "observation"],
}

REASONS = {
    "invalid_observation": "تعذرت قراءة بيانات الشارت بشكل موثوق.",
    "unreadable": "الصورة أو آخر الشموع غير واضحة؛ أرسل لقطة أوضح تشمل اسم الأصل والفريم.",
    "symbol_or_timeframe": "اسم الأصل أو الفريم غير واضح، أو لا يطابق الاختيار.",
    "right_edge": "لا يمكن التأكد من ظهور آخر الشموع في طرف الشارت.",
    "insufficient_bars": "عدد الشموع المغلقة الظاهرة غير كافٍ.",
    "no_setup": "لم يظهر نموذج سكالبينج واضح ومؤكد على الشموع المغلقة.",
    "risk": "الحركة ممتدة أو يوجد حاجز قريب، أو لا يمكن التحقق منهما.",
    "trend": "اتجاه الشارت يعاكس الفرصة أو غير واضح للنمط المحدد.",
    "context": "فريم M5 غير واضح أو لا يطابق الأصل أو يعاكس الفرصة.",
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


def _wait(code):
    return {"analysis": "WAIT", "reason": REASONS[code], "code": code}


def evaluate(obs, market, timeframe, mode):
    """Only an entirely qualified observation becomes BUY or SELL."""
    if market not in MARKETS or timeframe not in TIMEFRAMES or mode not in MODES or not _valid(obs):
        return _wait("invalid_observation")
    expected_tf = "M1" if timeframe == "M1+M5" else timeframe
    if obs["readable"] != "YES":
        return _wait("unreadable")
    if obs["market"] != market or obs["timeframe"] != expected_tf:
        return _wait("symbol_or_timeframe")
    if obs["right_edge"] != "YES":
        return _wait("right_edge")
    if obs["closed_candles"] < (8 if mode == "aggressive" else 10):
        return _wait("insufficient_bars")
    setup = obs["setup"]
    if setup in {"NONE", "UNKNOWN"} or obs["closed_confirmation"] != "YES":
        return _wait("no_setup")
    if setup.startswith("MOMENTUM_") and mode != "aggressive":
        return _wait("no_setup")
    if obs["move_extended"] != "NO" or obs["opposing_barrier"] != "NO":
        return _wait("risk")
    direction = "UP" if setup.endswith("_UP") else "DOWN"
    opposite = "DOWN" if direction == "UP" else "UP"
    if obs["trend"] in {"UNKNOWN", opposite} or (mode == "conservative" and obs["trend"] != direction):
        return _wait("trend")
    if timeframe == "M1+M5":
        if (obs["context_market"] != market or obs["context_timeframe"] != "M5"
                or obs["context_trend"] in {opposite, "UNKNOWN"}
                or (mode == "conservative" and obs["context_trend"] != direction)):
            return _wait("context")
    names = {"SWEEP_RECLAIM": "سحب سيولة واستعادة", "BREAK_RETEST": "اختراق وإعادة اختبار", "MOMENTUM": "زخم مؤكد"}
    pattern = setup.rsplit("_", 1)[0]
    return {"analysis": "BUY" if direction == "UP" else "SELL", "setup": names[pattern],
            "reason": "إشارة تقديرية من الشموع المغلقة في الصورة.", "code": "qualified"}
