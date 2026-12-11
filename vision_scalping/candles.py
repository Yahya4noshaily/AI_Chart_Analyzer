"""Convert a sequence of completed OHLC candles into the same observations as a chart image."""
import csv
from collections import deque
from datetime import datetime, timezone
from io import StringIO
from math import isfinite
from statistics import median
from typing import NamedTuple

from engine import ChartError, Scene

LOOKBACK = 24
class Bar(NamedTuple):
    time: int
    o: float
    h: float
    l: float
    c: float

def side(value, band=0.0):
    if value > band:
        return "UP"
    if value < -band:
        return "DOWN"
    return "NONE"

def close_side(bar):
    width = bar.h - bar.l
    return side(bar.c - (bar.h + bar.l) / 2, width / 6) if width > 0 else "NONE"

def separated_touches(values, level, tolerance):
    hits = [i for i, price in enumerate(values) if abs(price - level) <= tolerance]
    return bool(hits and hits[-1] - hits[0] >= 3)

def latest_event(last, penult, high, low, pad, trend, prior, floor_tested, cap_tested):
    closing = close_side(last)
    swept_low, swept_high = last.l < low - pad, last.h > high + pad
    # An outside bar that sweeps both edges is ambiguous. Let its other features vote.
    if swept_low and swept_high:
        return "NONE"
    if swept_low and low + pad < last.c < high and closing == "UP":
        return "FAILED_UP"
    if swept_high and low < last.c < high - pad and closing == "DOWN":
        return "FAILED_DOWN"
    if penult.c > high + pad and last.l <= high + pad and last.c > high + pad and closing == "UP":
        return "RETEST_UP"
    if penult.c < low - pad and last.h >= low - pad and last.c < low - pad and closing == "DOWN":
        return "RETEST_DOWN"
    if last.c > high + pad and closing == "UP":
        return "BREAK_UP"
    if last.c < low - pad and closing == "DOWN":
        return "BREAK_DOWN"
    if trend == "DOWN" and last.c > max(b.h for b in prior[-4:]) + pad and closing == "UP":
        return "SHIFT_UP"
    if trend == "UP" and last.c < min(b.l for b in prior[-4:]) - pad and closing == "DOWN":
        return "SHIFT_DOWN"
    if trend == "RANGE" and low <= last.c <= high:
        if floor_tested and last.l <= low + 3 * pad and closing == "UP" and last.c > last.o:
            return "BOUNCE_UP"
        if cap_tested and last.h >= high - 3 * pad and closing == "DOWN" and last.c < last.o:
            return "BOUNCE_DOWN"
    return "NONE"

def describe(bars):
    bars = bars[-LOOKBACK:]
    if len(bars) < LOOKBACK:
        raise ChartError("يلزم ٢٤ شمعة مغلقة على الأقل.")
    last, penult = bars[-1], bars[-2]
    tr = [max(b.h - b.l, abs(b.h - a.c), abs(b.l - a.c)) for a, b in zip(bars, bars[1:])]
    typical = median(tr[:-4])
    if typical <= 0:
        positive = [r for r in tr if r > 0]
        if not positive:
            raise ChartError("لا توجد حركة سعرية في الشموع المحددة.")
        typical = median(positive)
    pad = .10 * typical
    ref = bars[-18:-2]
    net = ref[-1].c - ref[0].c
    path = sum(abs(b.c - a.c) for a, b in zip(ref, ref[1:]))
    trend = side(net) if path > 0 and abs(net) >= .9 * typical and abs(net) >= .34 * path else "RANGE"
    highs, lows = [b.h for b in ref], [b.l for b in ref]
    cap, floor = max(highs), min(lows)
    width = cap - floor
    edge = "MIDDLE"
    if width > 0:
        if last.c <= floor + .25 * width:
            edge = "LOWER"
        elif last.c >= cap - .25 * width:
            edge = "UPPER"
    if tr[-1] >= 2.3 * typical:
        pace = "SHOCK"
    elif median(tr[-5:-1]) < .68 * typical:
        pace = "COMPRESSION"
    else:
        pace = "NORMAL"
    bar_width = last.h - last.l
    lower = min(last.o, last.c) - last.l
    upper = last.h - max(last.o, last.c)
    wick = side(lower - upper, .25 * bar_width) if bar_width > 0 else "NONE"
    event = latest_event(last, penult, cap, floor, pad, trend, bars[:-1],
                         separated_touches(lows, floor, 3 * pad), separated_touches(highs, cap, 3 * pad))
    moves = (side(b.c - a.c) for a, b in reversed(list(zip(bars, bars[1:]))))
    last_move = next((m for m in moves if m != "NONE"), "NONE")
    return Scene(trend, side(last.c - bars[-4].c, pad), side(last.c-last.o, .06*bar_width),
                 close_side(last), wick, edge, pace, event, last_move)

def timestamp_ms(value):
    value = value.strip()
    if value.isdigit():
        if len(value) == 13:
            return int(value)
        if len(value) == 10:
            return int(value) * 1000
        raise ValueError("unsupported timestamp unit")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)

def read_csv_window(blob, market, tf):
    interval = {"M1": 60000, "M5": 300000}[tf]
    try:
        content = blob.decode("utf-8-sig")
        reader = csv.DictReader(StringIO(content))
        if not reader.fieldnames:
            raise ValueError("missing header")
        reader.fieldnames = [k.strip().lower() for k in reader.fieldnames]
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("duplicate columns")
        stamp = next(k for k in ("time", "timestamp", "datetime") if k in reader.fieldnames)
        if not {"open", "high", "low", "close"}.issubset(reader.fieldnames):
            raise ValueError("missing OHLC")
        window = deque(maxlen=LOOKBACK+1)
        for row in reader:
            if row.get("symbol") and row["symbol"].strip().upper() != market:
                raise ChartError("رمز السوق في ملف CSV يختلف عن اختيارك.")
            o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
            if not all(isfinite(v) and v > 0 for v in (o,h,l,c)) or not (l <= min(o,c) <= max(o,c) <= h):
                raise ValueError("bad OHLC")
            stamp_ms = timestamp_ms(row[stamp])
            if window and stamp_ms <= window[-1].time:
                raise ChartError("رتّب شموع CSV من الأقدم إلى الأحدث دون أوقات مكررة.")
            window.append(Bar(stamp_ms,o,h,l,c))
    except ChartError:
        raise
    except (ValueError, TypeError, KeyError, StopIteration, csv.Error, OverflowError, AttributeError) as exc:
        raise ChartError("ملف CSV يحتاج أعمدة time أو timestamp، ثم open, high, low, close وأسعارًا صحيحة.") from exc
    if len(window) < LOOKBACK+1:
        raise ChartError("أرفق ٢٥ صفًا على الأقل، منها آخر صف يُستبعد لأنه قد يكون مفتوحًا.")
    bars = list(window)
    if any(b.time-a.time != interval for a,b in zip(bars,bars[1:])):
        raise ChartError("تأكد أن آخر ٢٥ شمعة متصلة وأن الفريم يطابق الملف.")
    return bars[:-1], bars[-1].time

def csv_scene(primary, secondary, market, tf):
    window, as_of = read_csv_window(primary, market, "M1" if tf == "M1+M5" else tf)
    context = "UNKNOWN"
    if secondary is not None:
        other, context_as_of = read_csv_window(secondary, market, "M5")
        if not 0 <= as_of - context_as_of < 300000:
            raise ChartError("اختر ملفَي M1 وM5 من نفس لحظة السوق.")
        context = describe(other).trend
    return describe(window), context
