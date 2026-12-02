"""天气数据源：Open-Meteo（免密钥），带内存缓存 + 磁盘缓存 + 示例兜底。"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
CACHE_FILE = ROOT / "data" / "weather.json"
TTL = 600  # 秒

_cache: dict | None = None
_cache_at: float = 0.0
_cache_key: str = ""

# WMO weather code -> (图标类型, 中文描述)
WMO: dict[int, tuple[str, str]] = {
    0: ("sun", "晴"), 1: ("sun", "晴间多云"), 2: ("partly", "多云"), 3: ("cloud", "阴"),
    45: ("fog", "雾"), 48: ("fog", "雾凇"),
    51: ("rain", "小毛雨"), 53: ("rain", "毛毛雨"), 55: ("rain", "密毛雨"),
    56: ("rain", "冻毛雨"), 57: ("rain", "冻毛雨"),
    61: ("rain", "小雨"), 63: ("rain", "中雨"), 65: ("rain", "大雨"),
    66: ("rain", "冻雨"), 67: ("rain", "冻雨"),
    71: ("snow", "小雪"), 73: ("snow", "中雪"), 75: ("snow", "大雪"), 77: ("snow", "米雪"),
    80: ("rain", "阵雨"), 81: ("rain", "强阵雨"), 82: ("rain", "暴阵雨"),
    85: ("snow", "阵雪"), 86: ("snow", "强阵雪"),
    95: ("thunder", "雷阵雨"), 96: ("thunder", "雷暴冰雹"), 99: ("thunder", "强雷暴"),
}

WEEK = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

SAMPLE = {
    "now": {"temp": 17, "code": 2, "kind": "partly", "text": "多云"},
    "days": [
        {"label": "明天", "max": 22, "min": 15, "code": 0, "kind": "sun", "text": "晴"},
        {"label": "后天", "max": 20, "min": 13, "code": 3, "kind": "cloud", "text": "阴"},
    ],
}


def _kind(code: int) -> tuple[str, str]:
    return WMO.get(int(code), ("cloud", "未知"))


def _fetch(lat: float, lon: float, tz: str) -> dict:
    q = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code",
        "timezone": tz,
        "forecast_days": 3,
        "timeformat": "iso8601",
    })
    url = f"https://api.open-meteo.com/v1/forecast?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": "KindleKanban/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = json.loads(r.read().decode())

    cur = raw["current"]
    kind, text = _kind(cur["weather_code"])
    now = {
        "temp": round(float(cur["temperature_2m"])),
        "max": round(float(raw["daily"]["temperature_2m_max"][0])),
        "min": round(float(raw["daily"]["temperature_2m_min"][0])),
        "code": int(cur["weather_code"]),
        "kind": kind,
        "text": text,
    }

    daily = raw["daily"]
    days = []
    for i in range(1, len(daily["time"])):  # 跳过今天，只留未来两天
        k, t = _kind(daily["weather_code"][i])
        label = "明天" if i == 1 else WEEK[dt.date.fromisoformat(daily["time"][i]).weekday()]
        days.append({
            "label": label,
            "max": round(float(daily["temperature_2m_max"][i])),
            "min": round(float(daily["temperature_2m_min"][i])),
            "code": int(daily["weather_code"][i]),
            "kind": k,
            "text": t,
        })
    days = days[:2]
    return {"now": now, "days": days}


def _read_disk() -> dict | None:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data if data.get("now") and data.get("days") else None
    except Exception:
        return None


def _write_disk(payload: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def get_weather(cfg: dict, force: bool = False) -> dict:
    """返回 {now, days, updated, source, stale}，永不抛异常。"""
    global _cache, _cache_at, _cache_key
    import time

    loc = cfg["location"]
    key = f"{loc.get('latitude')},{loc.get('longitude')},{loc.get('timezone')}"
    # 缓存 key 带上坐标：换城市后不能拿旧城市的天气
    if (not force and _cache and _cache_key == key
            and (time.time() - _cache_at) < TTL):
        return _cache

    stamp = dt.datetime.now().strftime("%m-%d %H:%M")
    try:
        payload = _fetch(loc["latitude"], loc["longitude"], loc["timezone"])
        payload.update({"updated": stamp, "source": "open-meteo", "stale": False, "key": key})
        _write_disk(payload)
    except Exception as exc:  # 网络异常时不阻塞渲染
        payload = _read_disk()
        if payload:
            payload.update({"updated": payload.get("updated", stamp),
                            "source": "cache", "stale": True})
        else:
            payload = {**SAMPLE, "updated": stamp, "source": "sample", "stale": True}
        payload["error"] = str(exc)[:120]

    payload["place"] = loc["city"]
    _cache, _cache_at, _cache_key = payload, time.time(), key
    return payload
