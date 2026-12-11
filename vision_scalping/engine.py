"""One symmetric directional decision from the most recent completed candles."""
from dataclasses import dataclass
from json import loads
from pathlib import Path

MARKETS = {"XAUUSD", "BTCUSD", "US500"}
MODES = {"aggressive", "balanced", "conservative"}
TIMEFRAMES = {"M1", "M5", "M1+M5"}
SIGNS = {"UP": 1, "DOWN": -1}
EVENTS = ("FAILED", "RETEST", "SHIFT", "BREAK", "BOUNCE")
NA = ("NONE", "UNKNOWN")
PROFILE = loads((Path(__file__).parent / "profiles.json").read_text())

def enum(*choices):
    return {"type": "string", "enum": list(choices)}

def object_schema(properties):
    return {"type": "object", "additionalProperties": False,
            "properties": properties, "required": list(properties)}

DIRECTION = enum("UP", "DOWN", *NA)
GEOMETRY_SCHEMA = object_schema({
    "trend": enum("UP", "DOWN", "RANGE", "UNKNOWN"),
    "pressure": DIRECTION, "body": DIRECTION, "close_side": DIRECTION, "wick": DIRECTION,
    "edge": enum("LOWER", "UPPER", "MIDDLE", "UNKNOWN"),
    "pace": enum("SHOCK", "COMPRESSION", "NORMAL", "UNKNOWN"),
    "event": enum(*(f"{kind}_{side}" for kind in EVENTS for side in SIGNS), *NA),
    "last_move": DIRECTION,
})
IDENTITY = {"market": enum(*sorted(MARKETS), "UNKNOWN"), "tf": enum("M1", "M5", "UNKNOWN")}
OBSERVATION_SCHEMA = object_schema({
    **IDENTITY, "readable": {"type": "boolean"}, "bars": {"type": "integer"},
    "entry": GEOMETRY_SCHEMA,
    "context_market": IDENTITY["market"], "context_tf": IDENTITY["tf"],
    "context_trend": GEOMETRY_SCHEMA["properties"]["trend"],
})

@dataclass(frozen=True)
class Scene:
    trend: str
    pressure: str
    body: str
    close_side: str
    wick: str
    edge: str
    pace: str
    event: str
    last_move: str

class ChartError(ValueError):
    pass

def geometry(raw):
    if not isinstance(raw, dict) or set(raw) != set(GEOMETRY_SCHEMA["required"]):
        raise ChartError("تعذرت قراءة شكل الشموع من الصورة.")
    for name, spec in GEOMETRY_SCHEMA["properties"].items():
        if raw[name] not in spec["enum"]:
            raise ChartError("تعذرت قراءة شكل الشموع من الصورة.")
    return Scene(**raw)

def image_scene(observation, market, timeframe):
    if not isinstance(observation, dict):
        raise ChartError("تعذرت قراءة الشارت.")
    required = OBSERVATION_SCHEMA["properties"]
    if set(observation) != set(required):
        raise ChartError("تعذرت قراءة الشارت.")
    for name, spec in required.items():
        if "enum" in spec and observation[name] not in spec["enum"]:
            raise ChartError("تعذرت قراءة الشارت.")
    n = observation["bars"]
    if observation["readable"] is not True or type(n) is not int or not 3 <= n <= 300:
        raise ChartError("ارفع صورة واضحة تظهر فيها الشموع المغلقة.")
    entry_tf = "M1" if timeframe == "M1+M5" else timeframe
    if observation["market"] not in {market, "UNKNOWN"} or observation["tf"] not in {entry_tf, "UNKNOWN"}:
        raise ChartError("السوق أو الفريم في الصورة يختلف عن اختيارك.")
    context = "UNKNOWN"
    if timeframe == "M1+M5":
        if observation["context_market"] not in {market, "UNKNOWN"} or observation["context_tf"] not in {"M5", "UNKNOWN"}:
            raise ChartError("صورة الفريم الثاني لا تطابق السوق أو فريم M5.")
        if observation["context_market"] == market and observation["context_tf"] == "M5":
            context = observation["context_trend"]
    scene = geometry(observation["entry"])
    return scene, context

# Order is shared with the historical replay and its frozen coefficient files.
FEATURES = ("trend", "pressure", "body", "close_side", "wick", "range_edge",
            "shock_pressure", "range_pressure", "compression_pressure",
            "failed", "retest", "shift", "break", "bounce")
DEFAULT = (.19, .15, .06, .08, .08, .15, -.15, -.08, .03,
           .30, .35, .30, .20, .22)

def features(scene):
    trend = SIGNS.get(scene.trend, 0)
    pressure = SIGNS.get(scene.pressure, 0)
    range_edge = {"LOWER": 1, "UPPER": -1}.get(scene.edge, 0) if scene.trend == "RANGE" else 0
    event, _, direction = scene.event.rpartition("_")
    return (trend, pressure, SIGNS.get(scene.body, 0), SIGNS.get(scene.close_side, 0),
            SIGNS.get(scene.wick, 0), range_edge, pressure * (scene.pace == "SHOCK"),
            pressure * (scene.trend == "RANGE"), pressure * (scene.pace == "COMPRESSION"),
            *(SIGNS.get(direction, 0) if k == event else 0 for k in EVENTS))

def decide(scene, market, timeframe, mode="balanced", context="UNKNOWN", weights=None):
    entry_tf = "M1" if timeframe == "M1+M5" else timeframe
    if weights is None:
        weights = PROFILE.get(market, {}).get(entry_tf, DEFAULT)
    values = features(scene)
    kind, _, side = scene.event.rpartition("_")
    event_side = SIGNS.get(side, 0)
    # A held retest or reclaimed break requires a close back on the relevant
    # side. Older momentum must not veto these observations on the same bar.
    if event_side and kind in {"FAILED", "RETEST", "SHIFT"} and values[3] == event_side and (
        values[2] == event_side or values[4] == event_side
    ):
        return "BUY" if event_side > 0 else "SELL"
    score = sum(x * w for x, w in zip(values, weights, strict=True))
    if mode == "aggressive":
        score += .07 * values[1] + .03 * values[2]
    elif mode == "conservative":
        score += .07 * values[0] + .04 * event_side
    if timeframe == "M1+M5" and context in SIGNS and abs(score) <= .18:
        score += {"aggressive": .06, "balanced": .10, "conservative": .15}[mode] * SIGNS[context]
    if abs(score) < 1.e-9:
        # Look for an actual observed move. There is no permanent long/short tie bias.
        score = next((v for v in (SIGNS.get(scene.last_move, 0), event_side, values[1],
                                  values[2], values[0], values[4], values[3]) if v), 0)
    if not score:
        raise ChartError("لا تظهر حركة سعرية قابلة للقياس في الشموع. أرفق لقطة أوضح.")
    return "BUY" if score > 0 else "SELL"
