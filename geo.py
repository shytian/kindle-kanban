"""按公网 IP 自动定位城市（免密钥），结果缓存到 data/geo.json。

注意：IP 定位精度只到城市级，且取决于「公网出口 IP」——
走了代理/VPN/公司出口时，定位到的可能是出口所在城市，而非你坐的位置。
因此默认关闭，config.json 里 location.auto 设为 true 才会覆盖手填坐标。
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
CACHE_FILE = ROOT / "data" / "geo.json"
TTL = 24 * 3600  # 一天一次足够，避免被免费接口限流

_cache: dict | None = None
_cache_at: float = 0.0


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "KindleKanban/1.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def _from_ipwho() -> dict:
    d = json.loads(_get("https://ipwho.is/?lang=zh-CN"))
    if d.get("success") is False:
        raise RuntimeError(d.get("message") or "ipwho.is fail")
    tz = (d.get("timezone") or {}).get("id")
    return {
        "city": d.get("city") or d.get("region") or "",
        "latitude": round(float(d["latitude"]), 4),
        "longitude": round(float(d["longitude"]), 4),
        "timezone": tz or "Asia/Shanghai",
        "ip": d.get("ip"),
        "source": "ipwho.is",
    }


def _from_ipinfo() -> dict:
    d = json.loads(_get("https://ipinfo.io/json"))
    lat, lon = str(d["loc"]).split(",")
    return {
        "city": d.get("city") or "",
        "latitude": round(float(lat), 4),
        "longitude": round(float(lon), 4),
        "timezone": d.get("timezone") or "Asia/Shanghai",
        "ip": d.get("ip"),
        "source": "ipinfo.io",
    }


PROVIDERS = (_from_ipwho, _from_ipinfo)


def _read_disk() -> dict | None:
    try:
        d = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return d if d.get("latitude") is not None else None
    except Exception:
        return None


def _write_disk(payload: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def search_city(name: str, count: int = 8) -> list[dict]:
    """按名字搜城市，返回候选列表（Open-Meteo geocoding，免密钥，支持中文）。

    返回 [{name, admin1, country, latitude, longitude, timezone}, ...]
    """
    q = str(name or "").strip()
    if not q:
        return []
    url = ("https://geocoding-api.open-meteo.com/v1/search"
           f"?name={urllib.parse.quote(q)}&count={count}&language=zh&format=json")
    try:
        d = json.loads(_get(url))
    except Exception as exc:
        print("[geo] 城市搜索失败:", str(exc)[:80], flush=True)
        return []

    out = []
    for it in d.get("results") or []:
        if it.get("latitude") is None:
            continue
        out.append({
            "name": it.get("name") or q,
            "admin1": it.get("admin1") or "",
            "country": it.get("country") or "",
            "latitude": round(float(it["latitude"]), 4),
            "longitude": round(float(it["longitude"]), 4),
            "timezone": it.get("timezone") or "Asia/Shanghai",
        })
    return out


def detect(force: bool = False) -> dict | None:
    """返回 {city, latitude, longitude, timezone, ip, source, at, stale}；失败返回 None。"""
    global _cache, _cache_at

    if not force and _cache and (time.time() - _cache_at) < TTL:
        return _cache

    if not force:
        disk = _read_disk()
        if disk and (time.time() - float(disk.get("ts", 0))) < TTL:
            _cache, _cache_at = disk, time.time()
            return disk

    errors = []
    for fn in PROVIDERS:
        try:
            res = fn()
            res.update({"ts": time.time(), "at": time.strftime("%m-%d %H:%M"), "stale": False})
            _write_disk(res)
            _cache, _cache_at = res, time.time()
            return res
        except Exception as exc:
            errors.append(f"{fn.__name__}: {str(exc)[:60]}")

    disk = _read_disk()  # 全挂了就退回旧缓存
    if disk:
        disk = {**disk, "stale": True, "error": "; ".join(errors)}
        _cache, _cache_at = disk, time.time()
        return disk

    print("[geo] 定位失败:", "; ".join(errors), flush=True)
    return None
