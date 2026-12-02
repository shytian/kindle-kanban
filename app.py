"""KindleKanban —— 轻量墨水屏看板服务（标准库 HTTP + Pillow，无第三方框架）。

用法：
    .venv/bin/python app.py            # 默认 0.0.0.0:8788
    PORT=9000 .venv/bin/python app.py

接口：
    GET /            预览页（浏览器打开即可）
    GET /admin       管理后台：改待办 / 便签 / 城市 / 短语 / 刷新设置 / 设备
    GET /frame.png   按设备分辨率的 16 灰阶 PNG，支持 ETag / 304；
                     响应头 X-Kanban-Refresh 告诉 Kindle 该全刷还是局部刷；
                     ?page=photo&i=N（或请求头 X-Kanban-Page）出照片页
    GET /photo.png   单张照片灰阶预览（?i=N）
    GET|POST /api/image   通用文本图：任意文字 → Kindle 尺寸 PNG
    GET /api/location     查看 IP 定位结果（location.auto 开时才生效）
    GET /api/schedule     Kindle 端读取的刷新间隔 / 休眠时段 / 全刷周期 / 设备信息
    GET /health      运行状态 JSON
    GET /refresh     强制刷新天气缓存

开放 API（给 AI / MCP / 自动化调用，全部 JSON）：
    GET    /api/v1/todos              列出待办（?q= 可模糊筛）
    POST   /api/v1/todos              新增待办
    PATCH  /api/v1/todos/<id>         改待办文字 / 完成态
    DELETE /api/v1/todos/<id>         按 id 删除待办
    POST   /api/v1/todos/done         标记完成（body: id 或 text）
    POST   /api/v1/todos/undone       标记未完成（body: id 或 text）
    POST   /api/v1/todos/toggle       切换完成态（body: id 或 text）
    POST   /api/v1/todos/delete       按 id 或 text 删除待办
    GET    /api/v1/notes              列出便签（?q= 可模糊筛，最多 1 条）
    POST   /api/v1/notes              新增便签（已有 1 条会返回 400）
    PATCH  /api/v1/notes/<id>         改便签正文
    DELETE /api/v1/notes/<id>         按 id 删除便签
    POST   /api/v1/notes/delete       按 id 或正文删除便签

后台接口：
    GET  /admin/api/state      当前配置 + 生效城市 + 天气摘要
    POST /admin/api/save       保存（todos/notes/location/quotes/modules/schedule/device）；
                               待办/便签变更且 schedule.change_push 开时自动推送到 Kindle
    GET  /admin/api/geocode    城市搜索（Open-Meteo geocoding）
    POST /admin/api/push       通过 SSH 让 Kindle 立刻刷新一屏（可带 page=photo 切页）
    GET  /admin/api/photo/file?id=<id>  缩略图原图
    POST /admin/api/photo/upload       上传照片（JSON: data=dataURL, name）
    POST /admin/api/photo/delete       删除照片（JSON: id）
    POST /admin/api/photo/move         调整轮播顺序（JSON: id, delta=±1）
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import subprocess
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import board
import geo
import weather as wx

ROOT = Path(__file__).parent


def _normalize_items(items, prefix: str) -> list[dict]:
    """给待办/便签补稳定 id，兼容以前没有 id 的旧配置。"""
    seen: set[str] = set()
    out: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("id") or "").strip()[:64]
        if not iid or iid in seen:
            iid = f"{prefix}_{uuid.uuid4().hex[:10]}"
        seen.add(iid)
        out.append({**item, "id": iid})
    return out


def _normalize_config(cfg: dict) -> dict:
    """只动内存副本；真正落盘由 save_config / API 写操作完成。"""
    cfg = dict(cfg or {})
    cfg["todos"] = _normalize_items(cfg.get("todos"), "t")
    cfg["notes"] = _normalize_items(cfg.get("notes"), "n")
    return cfg


CFG = _normalize_config(json.loads((ROOT / "config.json").read_text(encoding="utf-8")))
PORT = int(os.environ.get("PORT", 8788))
TODO_LIMIT = 8          # 待办最多 8 条（录入/存储层硬限制）
TODO_TEXT_MAX = 25      # 每条待办最多 25 字
NOTE_LIMIT = 1          # 便签最多 1 条
NOTE_TEXT_MAX = 100     # 每条便签最多 100 字
RENDER_TTL = 60  # 秒

# 照片页
PHOTO_DIR = ROOT / "data" / "photos"      # 原图存这里（<id>.jpg）
PHOTO_META = ROOT / "data" / "photos.json"  # 元数据：[{id,name,added,ext}]
PHOTO_LIMIT = 60                          # 最多 60 张，防止塞满 Kindle/磁盘
PHOTO_MAX_EDGE = 2600                     # 上传后长边最大像素（超限等比缩小）
PHOTO_UPLOAD_MAX = 20 * 1024 * 1024       # 单张上传上限 20MB（base64 前）

_lock = threading.Lock()
_cache: dict = {"png": b"", "etag": "", "at": 0.0}
_photo_cache: dict = {"png": b"", "etag": "", "at": 0.0, "key": ""}

_cfg_lock = threading.Lock()
_api_lock = threading.Lock()  # 串行化开放 API 的读-改-写，避免并发丢更新
_cfg_state: dict = {"mtime": (ROOT / "config.json").stat().st_mtime, "cfg": CFG}


def config() -> dict:
    """按文件 mtime 热加载 config.json，改配置不用重启。"""
    path = ROOT / "config.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return CFG
    with _cfg_lock:
        if mtime != _cfg_state["mtime"]:
            try:
                _cfg_state["cfg"] = _normalize_config(json.loads(path.read_text(encoding="utf-8")))
                _cfg_state["mtime"] = mtime
            except Exception as exc:
                print("[config] 解析失败，沿用旧配置:", exc, flush=True)
        return _cfg_state["cfg"]


def save_config(payload: dict) -> dict:
    """把后台提交的内容合并进 config.json（原子写 + 备份），并立即让渲染缓存失效。"""
    cur = config()
    old_sig = _items_signature(cur)  # 变更前签名，用于判断是否需要自动推送
    new = json.loads(json.dumps(cur))  # 深拷贝，保留 device / quotes 等未托管字段

    def _s(v, limit: int) -> str:
        return str(v or "").strip()[:limit]

    if "todos" in payload:
        todos = []
        for t in (payload.get("todos") or [])[:TODO_LIMIT]:
            if not isinstance(t, dict):
                continue
            text = _s(t.get("text"), TODO_TEXT_MAX)
            if text:
                todos.append({"id": _s(t.get("id"), 64), "text": text, "done": bool(t.get("done"))})
        new["todos"] = _normalize_items(todos, "t")

    if "notes" in payload:
        notes = []
        for n in (payload.get("notes") or [])[:NOTE_LIMIT]:
            if not isinstance(n, dict):
                continue
            text = _s(n.get("text"), NOTE_TEXT_MAX)
            if text:
                notes.append({"id": _s(n.get("id"), 64), "text": text})
        new["notes"] = _normalize_items(notes, "n")
        new.pop("note", None)  # 老的单条便签格式已被 notes 取代

    if "location" in payload and isinstance(payload["location"], dict):
        loc = dict(new.get("location") or {})
        src = payload["location"]
        loc["auto"] = bool(src.get("auto"))
        city = _s(src.get("city"), 20)
        if city:
            loc["city"] = city
        for key, lo, hi in (("latitude", -90, 90), ("longitude", -180, 180)):
            try:
                v = float(src.get(key))
                if lo <= v <= hi:
                    loc[key] = round(v, 4)
            except (TypeError, ValueError):
                pass
        tz = _s(src.get("timezone"), 40)
        if tz:
            loc["timezone"] = tz
        new["location"] = loc

    if "quotes" in payload and isinstance(payload.get("quotes"), list):
        new["quotes"] = [_s(q, 120) for q in payload["quotes"] if _s(q, 120)]

    # 模块显隐开关
    if "modules" in payload and isinstance(payload["modules"], dict):
        mods = dict(new.get("modules") or {})
        for k in ("date", "weather", "todos", "notes", "quote"):
            if k in payload["modules"]:
                mods[k] = bool(payload["modules"][k])
        new["modules"] = mods

    # 刷新设置：间隔（分钟）+ 休眠时段 + 全刷周期 + 变更推送开关
    if "schedule" in payload and isinstance(payload["schedule"], dict):
        sch = dict(new.get("schedule") or {})
        src = payload["schedule"]
        if "interval_minutes" in src:
            try:
                sch["interval_minutes"] = max(1, min(240, int(float(src["interval_minutes"]))))
            except (TypeError, ValueError):
                pass
        if "full_refresh_every" in src:
            try:
                # 0 = 每次全刷；1..20 = 每 N 次全刷一次
                sch["full_refresh_every"] = max(0, min(20, int(float(src["full_refresh_every"]))))
            except (TypeError, ValueError):
                pass
        if "change_push" in src:
            sch["change_push"] = bool(src["change_push"])
        for k in ("sleep_start", "sleep_end"):
            v = _s(src.get(k), 5)
            if v and ("：" in v or ":" in v):
                sch[k] = v.replace("：", ":")
        new["schedule"] = sch

    # 设备设置：预设 / 名称 / 方向 / 分辨率
    if "device" in payload and isinstance(payload["device"], dict):
        dev = dict(new.get("device") or {})
        src = payload["device"]
        if "preset" in src:
            dev["preset"] = _s(src.get("preset"), 20) or "custom"
        if "name" in src:
            dev["name"] = _s(src.get("name"), 32) or "我的 Kindle"
        orient = _s(src.get("orientation"), 20)
        if orient in ("portrait", "landscape", "portrait_flip", "landscape_flip"):
            dev["orientation"] = orient
        for k, lo, hi in (("width", 200, 2500), ("height", 200, 2500)):
            if k in src:
                try:
                    dev[k] = max(lo, min(hi, int(float(src[k]))))
                except (TypeError, ValueError):
                    pass
        new["device"] = dev

    path = ROOT / "config.json"
    text = json.dumps(new, ensure_ascii=False, indent=2) + "\n"
    try:  # 备份一份，手滑改坏了还能捞回来
        (ROOT / "config.json.bak").write_bytes(path.read_bytes())
    except OSError:
        pass
    try:  # 原子写：先写临时文件再换名，避免半截文件
        tmp = ROOT / "config.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        path.write_text(text, encoding="utf-8")

    with _cfg_lock:  # 不等 mtime（同一秒内多次写会漏），直接替换内存副本
        _cfg_state["cfg"] = new
        try:
            _cfg_state["mtime"] = path.stat().st_mtime
        except OSError:
            pass
    with _lock:  # 让下一次 /frame.png 立刻重新渲染
        _cache.update({"png": b"", "etag": "", "at": 0.0})
    print("[admin] config saved:", len(new.get("todos", [])), "todos,",
          len(new.get("notes", [])), "notes, auto =", new.get("location", {}).get("auto"), flush=True)

    # 变更推送：待办/便签有实质变化且开关打开时，异步触发一次推送（不阻塞保存请求）
    if _items_signature(new) != old_sig and bool((new.get("schedule") or {}).get("change_push")):
        schedule_auto_push()
    return new


class ApiError(Exception):
    """开放 API 的业务错误：带 HTTP 状态码。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _public_item(item: dict, kind: str) -> dict:
    if kind == "todos":
        return {"id": str(item.get("id") or ""),
                "text": str(item.get("text") or ""),
                "done": bool(item.get("done"))}
    return {"id": str(item.get("id") or ""),
            "text": str(item.get("text") or "")}


def _list_items(kind: str, q: str = "") -> list[dict]:
    items = [_public_item(i, kind) for i in (config().get(kind) or []) if isinstance(i, dict)]
    needle = str(q or "").strip().casefold()
    if needle:
        items = [i for i in items if needle in str(i.get("text") or "").casefold()]
    return items


def _find_item(items: list[dict], ident=None, text=None, kind: str = "todos") -> dict:
    """按 id 精确找；没给 id 就按文字找（先精确后包含，含糊就报 409）。"""
    label = "待办" if kind == "todos" else "便签"
    if ident:
        for item in items:
            if str(item.get("id")) == str(ident):
                return item
        raise ApiError(404, f"没找到 id={ident} 的{label}")

    needle = str(text or "").strip().casefold()
    if not needle:
        raise ApiError(400, f"请提供 id 或 text 来定位{label}")
    exact = [i for i in items if str(i.get("text") or "").strip().casefold() == needle]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ApiError(409, f"匹配到多条{label}，请改用 id："
                            + " / ".join(str(i.get("text")) for i in exact[:5]))
    fuzzy = [i for i in items if needle in str(i.get("text") or "").casefold()]
    if len(fuzzy) == 1:
        return fuzzy[0]
    if len(fuzzy) > 1:
        raise ApiError(409, f"文字太笼统，匹配到多条{label}，请说得更具体或用 id："
                            + " / ".join(str(i.get("text")) for i in fuzzy[:5]))
    raise ApiError(404, f"没找到匹配的{label}：{text}")


def layout_signature(cfg: dict, page: str = "board", photo_sig: str = "") -> str:
    """版式签名：会影响页面结构/大面积底色的字段都算进来。

    原逻辑只统计方向/分辨率/模块开关，便签增删不算——但便签卡片是浅灰底
    (PANEL=242)，删除后局刷 eips -g 擦不干净，会留下一个白框残影。现在把
    「便签是否有内容」也算进签名：便签出现/消失 → 签名变化 → 服务端下发
    X-Kanban-Refresh: full → Kindle 全刷 eips -f -g 清屏，残影随之消失。
    单纯改文字/待办增删仍不算（深色文字局刷能刷干净，无需全刷闪一下）。

    v2：加版本号使所有升级前就在用的设备签名不匹配，下次拉取全刷一次，
    把历史遗留的便签白框残影一并清掉。

    page/photo_sig：照片页与看板页、以及不同照片之间切换都必须全刷（整屏图
    局刷残影很重）。把页面标识与当前照片 id 算进签名，切换即触发 full。
    """
    dev = cfg.get("device") or {}
    notes = [n for n in (cfg.get("notes") or []) if (n or {}).get("text")]
    if not notes:  # 兼容旧的单条 note 配置
        old = cfg.get("note") or {}
        notes = [old] if old.get("text") else []
    layout = {
        "v": 3,
        "page": page,
        "photo_sig": photo_sig,
        "modules": {k: bool((cfg.get("modules") or {}).get(k))
                    for k in ("date", "weather", "todos", "notes", "quote")},
        "orientation": dev.get("orientation"),
        "width": dev.get("width"),
        "height": dev.get("height"),
        "has_note": bool(notes),
    }
    raw = json.dumps(layout, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


def _commit_items(kind: str, items: list[dict]) -> None:
    save_config({kind: items})


def resolve_location(cfg: dict, force: bool = False) -> dict:
    """决定本页用哪套坐标：config 手填，还是按公网 IP 自动探测。"""
    loc = dict(cfg["location"])
    if not loc.get("auto"):
        return loc
    g = geo.detect(force=force)
    if not g:
        return loc
    return {
        "city": g.get("city") or loc["city"],
        "latitude": g["latitude"],
        "longitude": g["longitude"],
        "timezone": g.get("timezone") or loc.get("timezone"),
        "auto": True,
        "source": g.get("source"),
        "ip": g.get("ip"),
    }


def build_frame(force_weather: bool = False) -> tuple[bytes, str, dict]:
    cfg = config()
    cfg = {**cfg, "location": resolve_location(cfg, force=force_weather)}
    data = wx.get_weather(cfg, force=force_weather)
    img = board.render(cfg, data)
    out = board.to_eink_png(img)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    png = buf.getvalue()
    return png, hashlib.sha1(png).hexdigest()[:16], data


def frame(force_weather: bool = False, force: bool = False) -> tuple[bytes, str, dict]:
    """force=True 跳过 60 秒帧缓存（手动点「更新」用，让「更新于」立刻前进）。"""
    with _lock:
        fresh = _cache["png"] and (time.time() - _cache["at"]) < RENDER_TTL
        if fresh and not force_weather and not force:
            return _cache["png"], _cache["etag"], _cache["data"]
        png, etag, data = build_frame(force_weather)
        _cache.update({"png": png, "etag": etag, "at": time.time(), "data": data})
        return png, etag, data


# ── 照片页：存储 / 元数据 / 渲染 ────────────────────────────────────
class PhotoError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def list_photos() -> list[dict]:
    """读照片元数据；缺文件/坏 JSON 都当空列表，不让后台崩。"""
    try:
        items = json.loads(PHOTO_META.read_text(encoding="utf-8"))
        return [p for p in items if isinstance(p, dict) and p.get("id")]
    except Exception:
        return []


def save_photos(items: list[dict]) -> None:
    PHOTO_META.parent.mkdir(parents=True, exist_ok=True)
    tmp = PHOTO_META.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PHOTO_META)


def photo_path(item: dict) -> Path:
    return PHOTO_DIR / f"{item['id']}.jpg"


def add_photo(data_b64: str, name: str = "") -> dict:
    """接受 data URL 或裸 base64，解码 → 校验 → 等比缩放到上限 → 存 JPEG。"""
    import base64
    raw_b64 = str(data_b64 or "")
    if raw_b64.startswith("data:"):
        if "," not in raw_b64:
            raise PhotoError("图片数据格式不对")
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        blob = base64.b64decode(raw_b64, validate=False)
    except Exception:
        raise PhotoError("图片 base64 解码失败")
    if not blob:
        raise PhotoError("图片数据为空")
    if len(blob) > PHOTO_UPLOAD_MAX:
        raise PhotoError(f"图片过大（{len(blob) // 1024 // 1024}MB > 20MB）")

    try:
        from PIL import Image
        im = Image.open(io.BytesIO(blob))
        im.load()
    except Exception as exc:
        raise PhotoError(f"无法识别的图片：{exc}")
    im = im.convert("RGB")
    # 等比缩放：长边超上限才缩，避免大图占满磁盘/拖慢渲染
    edge = max(im.size)
    if edge > PHOTO_MAX_EDGE:
        scale = PHOTO_MAX_EDGE / edge
        im = im.resize((max(1, round(im.width * scale)),
                        max(1, round(im.height * scale))), Image.LANCZOS)

    items = list_photos()
    if len(items) >= PHOTO_LIMIT:
        raise PhotoError(f"照片最多 {PHOTO_LIMIT} 张，请先删除几张再上传")
    pid = "p_" + uuid.uuid4().hex[:12]
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    dest = PHOTO_DIR / f"{pid}.jpg"
    im.save(dest, format="JPEG", quality=88, optimize=True)
    item = {"id": pid, "name": str(name or "").strip()[:80],
            "added": int(time.time()), "width": im.width, "height": im.height}
    items.append(item)
    try:
        save_photos(items)
    except Exception:
        dest.unlink(missing_ok=True)  # 元数据写失败就回滚文件
        raise
    _photo_cache["key"] = ""  # 让下一帧重渲染
    return item


def delete_photo(pid: str) -> bool:
    items = list_photos()
    target = next((p for p in items if p.get("id") == pid), None)
    if not target:
        return False
    save_photos([p for p in items if p.get("id") != pid])
    photo_path(target).unlink(missing_ok=True)
    _photo_cache["key"] = ""
    return True


def move_photo(pid: str, delta: int) -> bool:
    """在轮播序列里前后移动一张（delta=-1 前移，+1 后移）。"""
    items = list_photos()
    for i, p in enumerate(items):
        if p.get("id") == pid:
            j = i + delta
            if 0 <= j < len(items):
                items[i], items[j] = items[j], items[i]
                save_photos(items)
                _photo_cache["key"] = ""
                return True
            return False
    return False


def build_photo_frame(idx: int, force: bool = False) -> tuple[bytes, str, dict]:
    """渲染第 idx 张照片为 Kindle 灰阶帧。轮播越界自动取模；无照片返回提示帧。"""
    cfg = config()
    items = list_photos()
    now = dt.datetime.now()
    if not items:
        # 无照片：给一页提示，引导去后台上传
        img = board.render_text_page(
            title="照片", sub="还没有照片",
            body="请在后台「照片」面板上传图片\n上传后会自动轮播显示",
            align="center", size=32)
        out = _to_png(img, dither=False)
        return out, hashlib.sha1(out).hexdigest()[:16], {"total": 0, "idx": 0, "id": ""}

    total = len(items)
    idx = idx % total
    item = items[idx]
    key = f"{item['id']}|{idx}|{total}"
    fresh = (_photo_cache["png"] and _photo_cache.get("key") == key
             and (time.time() - _photo_cache["at"]) < RENDER_TTL)
    if fresh and not force:
        return _photo_cache["png"], _photo_cache["etag"], {
            "total": total, "idx": idx, "id": item["id"]}

    try:
        from PIL import Image
        photo = Image.open(photo_path(item))
        photo.load()
    except Exception as exc:
        raise PhotoError(f"照片文件读取失败：{exc}", 500)
    img = board.render_photo(photo, cfg, idx=idx, total=total, now=now)
    out = _to_png(img, dither=True)  # 照片用 Floyd-Steinberg，灰阶过渡更自然
    etag = hashlib.sha1(out).hexdigest()[:16]
    _photo_cache.update({"png": out, "etag": etag, "at": time.time(), "key": key})
    return out, etag, {"total": total, "idx": idx, "id": item["id"]}


def _to_png(img, dither: bool = True) -> bytes:
    out = board.to_eink_png(img, dither=dither)
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


ADMIN_FILE = ROOT / "admin.html"


def admin_state() -> dict:
    """后台首屏数据：当前配置 + 实际生效城市 + 天气摘要 + 看板限制。"""
    cfg = config()
    eff = resolve_location(cfg)
    detected = geo.detect() if cfg.get("location", {}).get("auto") else None
    _, etag, data = frame()
    now = data.get("now") or {}
    w, h = board.device_size(cfg)
    return {
        "config": cfg,
        "effective": eff,
        "detected": detected,
        "weather": {
            "place": data.get("place"),
            "temp": now.get("temp"),
            "desc": now.get("desc"),
            "updated": data.get("updated"),
            "source": data.get("source"),
            "stale": data.get("stale", False),
        },
        "board": {"width": w, "height": h, "max_todos": board.MAX_TODOS,
                  "photo_limit": PHOTO_LIMIT},
        "photos": list_photos(),
        "etag": etag,
    }


def push_kindle(page: str = "") -> tuple[bool, str]:
    """SSH 到 Kindle 触发一次刷新（失败只影响这个按钮，不影响其它功能）。

    page='board'/'photo' 时先写设备端页面标记再刷新，让推送能直接切页。
    """
    cfg = config()
    host = str((cfg.get("kindle") or {}).get("host") or "192.168.15.244")
    key = Path.home() / ".ssh" / "id_ed25519"
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
           "-o", "ConnectTimeout=5"]
    if key.exists():
        cmd += ["-i", str(key)]
    # 设备 SERVER 默认写死 WiFi 地址；Kindle 插着 USB 且 WiFi 关闭时连不上 →
    # curl 得到 http 000，推送看似成功但屏幕不动。SSH 是从 Mac 连入设备的，
    # SSH_CLIENT 首字段就是 Mac 在设备可达网络上的 IP（USB=192.168.15.x /
    # WiFi=192.168.31.x），写进覆盖文件让 kanban.sh 走当前真正连通的网卡。
    prefix = (
        '_peer=$(printf "%s" "$SSH_CLIENT" | cut -d" " -f1); '
        '[ -n "$_peer" ] && printf "http://%s:8788" "$_peer" > /tmp/kanban.server; '
    )
    if page in ("board", "photo"):
        prefix += f"echo {page} > /tmp/kanban.page; "
        if page == "photo":
            prefix += "echo 0 > /tmp/kanban.photo.idx; "  # 推送照片页从第 1 张开始
    cmd += [f"root@{host}",
            prefix
            + "cd /mnt/us/extensions/kindlekanban && ./bin/refresh.sh >/dev/null 2>&1; "
            "tail -1 /mnt/us/kanban.log"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=75)
    except subprocess.TimeoutExpired:
        return False, "SSH 超时：Kindle 可能没插线或未唤醒"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode == 0, out[-300:] or f"ssh 退出码 {r.returncode}"


# ── 变更推送：待办/便签变化后自动推一次到 Kindle ──────────────────
_auto_push_lock = threading.Lock()
_auto_push_timer: threading.Timer | None = None
AUTO_PUSH_DELAY = 3.0  # 秒：连续变更合并成一次推送的防抖窗口


def _items_signature(cfg: dict) -> tuple:
    """待办 + 便签的内容签名，只关心会显示在看板上的字段；其它配置变化不算。"""
    todos = [(str(t.get("id") or ""), str(t.get("text") or ""), bool(t.get("done")))
             for t in (cfg.get("todos") or []) if isinstance(t, dict)]
    notes = [(str(n.get("id") or ""), str(n.get("text") or ""))
             for n in (cfg.get("notes") or []) if isinstance(n, dict)]
    return (tuple(todos), tuple(notes))


def schedule_auto_push() -> None:
    """安排一次延迟推送；窗口内多次变更只推最后一次，SSH 在后台线程执行。"""
    global _auto_push_timer
    with _auto_push_lock:
        if _auto_push_timer is not None:
            _auto_push_timer.cancel()
        timer = threading.Timer(AUTO_PUSH_DELAY, _auto_push_worker)
        timer.daemon = True
        _auto_push_timer = timer
        timer.start()
    print("[auto-push] scheduled in", AUTO_PUSH_DELAY, "s", flush=True)


def _auto_push_worker() -> None:
    global _auto_push_timer
    with _auto_push_lock:
        _auto_push_timer = None
    # 再次确认开关仍开着（防抖窗口内可能被关掉）
    if not bool((config().get("schedule") or {}).get("change_push")):
        print("[auto-push] switch turned off during debounce, skip", flush=True)
        return
    ok, detail = push_kindle()
    print(f"[auto-push] pushed ok={ok} detail={detail[:120]}", flush=True)


DEMO = {
    "title": "KindleKanban",
    "sub": "通用文本图接口 · /api/image",
    "body": "给我任意文字，\n我返回一张 758×1024 的 16 灰阶 PNG，\n"
            "Kindle 直接 eips 上屏。\n\n"
            "GET  /api/image?title=标题&body=第一行%0A第二行\n"
            "POST /api/image  (JSON：title/sub/body/footer …)\n\n"
            "可选参数：align=center size=32 w=600 h=800\n"
            "invert=1 dither=1",
    "footer": "不带参数时显示这一页示例",
}


def _int_param(params: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(float(params.get(key, default)))))
    except (TypeError, ValueError):
        return default


def _flag(params: dict, key: str, default: bool = False) -> bool:
    v = params.get(key)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def render_image(params: dict) -> bytes:
    """按参数渲染一页文本图，返回 PNG 字节。"""
    kw = {k: str(params[k]).strip() for k in ("title", "sub", "body", "footer")
          if params.get(k) not in (None, "")}
    if not kw:  # 直接访问接口时给一张示例图
        kw = dict(DEMO)

    align = "center" if str(params.get("align", "left")).lower() in ("center", "c", "middle") else "left"
    img = board.render_text_page(
        title=kw.get("title", ""),
        sub=kw.get("sub", ""),
        body=kw.get("body", ""),
        footer=kw.get("footer", ""),
        align=align,
        size=_int_param(params, "size", 28, 12, 72),
        w=_int_param(params, "w", board.W, 200, 1600),
        h=_int_param(params, "h", board.H, 200, 2000),
        invert=_flag(params, "invert"),
    )
    out = board.to_eink_png(img) if _flag(params, "dither", True) else img
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


PREVIEW = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KindleKanban 预览</title>
<style>
 body{{margin:0;background:#eceef1;font:14px/1.6 -apple-system,"PingFang SC",sans-serif;color:#222}}
 .bar{{display:flex;align-items:center;gap:16px;padding:14px 20px;background:#fff;border-bottom:1px solid #dcdcdc}}
 .bar b{{font-size:15px}} .meta{{color:#666}}
 .bar button{{margin-left:auto;padding:6px 14px;border:1px solid #bbb;background:#f7f7f7;border-radius:6px;cursor:pointer}}
 .lnk{{color:#555;text-decoration:none;border-bottom:1px solid #ccc}}
 .wrap{{display:flex;justify-content:center;padding:24px}}
 img{{max-width:min(90vw,758px);max-height:80vh;width:auto;height:auto;background:#fff;box-shadow:0 8px 30px rgba(0,0,0,.15)}}
</style></head>
<body>
<div class="bar">
  <b>KindleKanban</b>
  <span class="meta">{dims} · 16 灰阶 · {src} · 更新 {upd}</span>
  <button onclick="fetch('/refresh').then(()=>setTimeout(()=>location.reload(),600))">重新拉取天气</button>
  <a class="lnk" href="/admin">后台管理 →</a>
  <a class="lnk" href="/api/image" target="_blank">文本图接口 →</a>
</div>
<div class="wrap"><img id="f" src="/frame.png?t={ts}" alt="frame"></div>
<script>setInterval(()=>{{document.getElementById('f').src='/frame.png?t='+Date.now()}},60000)</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "KindleKanban/1.0"

    def log_message(self, fmt, *args):  # 静默：只在 stderr 打一行
        print(f"[{self.log_date_time_string()}] {fmt % args}", flush=True)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        headers = {"Content-Type": ctype,
                   "Content-Length": str(len(body)),
                   "Cache-Control": "no-store"}
        headers.update(extra or {})
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    # ---- /api/image 参数收集：query string + POST(JSON 或 表单) 合并
    def _params(self) -> dict:
        q = self.path.split("?", 1)[1] if "?" in self.path else ""
        params = {k: v[0] for k, v in urllib.parse.parse_qs(q, keep_blank_values=True).items()}
        if self.command in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            raw = self.rfile.read(n) if n else b""
            ctype = (self.headers.get("Content-Type") or "").lower()
            if raw and "json" in ctype:
                try:
                    obj = json.loads(raw.decode("utf-8"))
                    if isinstance(obj, dict):
                        params.update({str(k): v for k, v in obj.items()})
                except Exception:
                    pass
            elif raw:
                params.update({k: v[0] for k, v in
                               urllib.parse.parse_qs(raw.decode("utf-8", "replace"),
                                                     keep_blank_values=True).items()})
        return params

    def _image(self):
        try:
            png = render_image(self._params())
        except Exception as exc:
            self._send(500, f"render error: {exc}".encode(), "text/plain; charset=utf-8")
            return
        etag = hashlib.sha1(png).hexdigest()[:16]
        inm = self.headers.get("If-None-Match", "").strip('"')
        if inm and inm == etag:
            self.send_response(304)
            self.send_header("ETag", f'"{etag}"')
            self.end_headers()
            return
        self._send(200, png, "image/png",
                   {"ETag": f'"{etag}"', "X-Etag": etag, "Cache-Control": "no-cache"})

    # ---- 开放 API：/api/v1/todos|notes ----------------------------------
    def _api_send(self, obj: dict, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8")

    def _api_v1(self, method: str, path: str):
        if not path.startswith("/api/v1/"):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        try:
            obj, code = self._api_v1_route(method, path)
            self._api_send(obj, code)
        except ApiError as exc:
            self._api_send({"ok": False, "error": exc.message}, exc.status)
        except Exception as exc:
            self._api_send({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def _api_v1_route(self, method: str, path: str) -> tuple[dict, int]:
        parts = path.split("?")[0].strip("/").split("/")
        # parts: ['api', 'v1', 'todos'|'notes', '<id|action>', ...]
        kind = parts[2] if len(parts) > 2 else ""
        if kind not in ("todos", "notes"):
            raise ApiError(404, "未知资源，仅支持 todos / notes")
        tail = parts[3] if len(parts) > 3 else ""
        sub = parts[4] if len(parts) > 4 else ""
        if sub:
            raise ApiError(404, "路径不存在")
        p = self._params()
        singular = "todo" if kind == "todos" else "note"

        # 语音友好的便捷动作：body 给 id 或 text 都能定位
        if method == "POST" and tail == "delete":
            with _api_lock:
                items = _list_items(kind)
                target = _find_item(items, p.get("id"), p.get("text"), kind)
                _commit_items(kind, [i for i in items if i["id"] != target["id"]])
            return {"ok": True, "deleted": target}, 200

        if method == "POST" and kind == "todos" and tail in ("done", "undone", "toggle"):
            with _api_lock:
                items = _list_items(kind)
                target = _find_item(items, p.get("id"), p.get("text"), kind)
                for item in items:
                    if item["id"] != target["id"]:
                        continue
                    if tail == "done":
                        item["done"] = True
                    elif tail == "undone":
                        item["done"] = False
                    else:
                        item["done"] = not item["done"]
                    target = item
                _commit_items(kind, items)
            return {"ok": True, "todo": target}, 200

        if method == "GET" and not tail:
            items = _list_items(kind, p.get("q") or "")
            result = {"ok": True, kind: items, "total": len(items)}
            if kind == "todos":
                result["pending"] = sum(1 for i in items if not i["done"])
                result["done"] = sum(1 for i in items if i["done"])
            return result, 200

        if method == "GET" and tail:
            items = _list_items(kind)
            return {"ok": True, singular: _find_item(items, ident=tail, kind=kind)}, 200

        if method == "POST" and not tail:
            text = str(p.get("text") or "").strip()
            if kind == "todos":
                text = text[:TODO_TEXT_MAX]
                if not text:
                    raise ApiError(400, "待办 text 不能为空")
                item = {"id": f"t_{uuid.uuid4().hex[:10]}",
                        "text": text, "done": _as_bool(p.get("done"))}
            else:
                text = text[:NOTE_TEXT_MAX]
                if not text:
                    raise ApiError(400, "便签 text 不能为空")
                item = {"id": f"n_{uuid.uuid4().hex[:10]}", "text": text}
            with _api_lock:
                items = _list_items(kind)
                limit = TODO_LIMIT if kind == "todos" else NOTE_LIMIT
                label = "待办" if kind == "todos" else "便签"
                if len(items) >= limit:
                    raise ApiError(400, f"{label}最多 {limit} 条，请先删除再新增")
                items.append(item)
                _commit_items(kind, items)
            return {"ok": True, singular: item}, 201

        if method in ("PATCH", "PUT") and tail:
            with _api_lock:
                items = _list_items(kind)
                target = _find_item(items, ident=tail, kind=kind)
                if kind == "todos":
                    if "text" in p:
                        target["text"] = str(p["text"] or "").strip()[:TODO_TEXT_MAX] or target["text"]
                    if "done" in p:
                        target["done"] = _as_bool(p["done"])
                else:
                    if "text" in p:
                        target["text"] = str(p["text"] or "").strip()[:NOTE_TEXT_MAX] or target["text"]
                _commit_items(kind, items)
            return {"ok": True, singular: target}, 200

        if method == "DELETE" and tail:
            with _api_lock:
                items = _list_items(kind)
                target = _find_item(items, ident=tail, kind=kind)
                _commit_items(kind, [i for i in items if i["id"] != target["id"]])
            return {"ok": True, "deleted": target}, 200

        raise ApiError(405, f"{method} {path} 不支持")

    def do_GET(self):
        path = self.path.split("?")[0]

        if path.startswith("/api/v1/"):
            self._api_v1("GET", self.path)
            return

        if path in ("/admin", "/admin.html"):
            try:
                html = ADMIN_FILE.read_bytes()
            except OSError as exc:
                self._send(500, f"admin.html 读取失败: {exc}".encode(), "text/plain; charset=utf-8")
                return
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path == "/admin/api/state":
            try:
                body = json.dumps(admin_state(), ensure_ascii=False).encode()
            except Exception as exc:
                self._send(500, json.dumps({"ok": False, "error": str(exc)},
                                            ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")
                return
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path == "/admin/api/geocode":
            q = (self._params().get("q") or "").strip()
            results = geo.search_city(q) if q else []
            body = json.dumps({"query": q, "results": results}, ensure_ascii=False).encode()
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path in ("/api/image", "/api/image.png"):
            self._image()
            return

        if path == "/frame.png":
            # ?force=1：手动点「更新」时跳过服务端帧缓存，让页脚「更新于」前进
            params = self._params()
            manual = str(params.get("force") or "").strip().lower() in ("1", "true", "yes")
            # 页面类型由 Kindle 端用请求头上报：board=信息看板，photo=照片页。
            # 浏览器后台预览默认 board，可用 ?page=photo 强制看照片页。
            header_page = self.headers.get("X-Kanban-Page", "").strip().lower()
            page = header_page or str(params.get("page") or "board").strip().lower()
            if page not in ("board", "photo"):
                page = "board"
            cfg_now = config()
            photo_info: dict = {}
            try:
                if page == "photo":
                    # ?i= 可指定照片序号（后台预览、设备轮播都用它）；缺省 0
                    try:
                        idx = int(str(params.get("i") or "0"))
                    except ValueError:
                        idx = 0
                    png, etag, photo_info = build_photo_frame(idx, force=manual)
                    photo_sig = str(photo_info.get("id") or "")
                else:
                    png, etag, _ = frame(force=manual)
                    photo_sig = ""
            except PhotoError as exc:
                self._send(exc.status, json.dumps({"ok": False, "error": exc.message},
                                                  ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")
                return
            except Exception as exc:
                self._send(500, f"render error: {exc}".encode(), "text/plain; charset=utf-8")
                return
            # 照片页强制竖屏（物理屏竖屏，照片页按钮落在竖屏热区）
            orient = "portrait" if page == "photo" else str(
                (cfg_now.get("device") or {}).get("orientation") or "portrait")
            layout = layout_signature(cfg_now, page=page, photo_sig=photo_sig)
            prev_layout = self.headers.get("X-Kanban-Layout", "").strip()
            mode = "full" if (not prev_layout or prev_layout != layout) else "partial"
            inm = self.headers.get("If-None-Match", "").strip('"')
            common = {"X-Kanban-Layout": layout,
                      "X-Kanban-Refresh": "full" if mode == "full" else "none",
                      "X-Kanban-Orient": orient,
                      "X-Kanban-Page": page,
                      "X-Photo-Count": str(photo_info.get("total", 0)),
                      "X-Photo-Index": str(photo_info.get("idx", 0))}
            if inm and inm == etag:
                self.send_response(304)
                self.send_header("ETag", f'"{etag}"')
                for k, v in common.items():
                    self.send_header(k, v)
                self.end_headers()
                return
            hdr = {"ETag": f'"{etag}"', "X-Kanban-Refresh": mode,
                   "X-Kanban-Layout": layout, "X-Kanban-Orient": orient,
                   "X-Kanban-Page": page,
                   "X-Photo-Count": str(photo_info.get("total", 0)),
                   "X-Photo-Index": str(photo_info.get("idx", 0))}
            self._send(200, png, "image/png", hdr)
            return

        if path in ("/photo", "/photo.png"):
            # 单张照片预览（浏览器直接看某张，走 PNG 灰阶预览）
            try:
                idx = int(str(self._params().get("i") or "0"))
            except ValueError:
                idx = 0
            try:
                png, _, _ = build_photo_frame(idx, force=True)
            except PhotoError as exc:
                self._send(exc.status, json.dumps({"ok": False, "error": exc.message},
                                                  ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")
                return
            self._send(200, png, "image/png", {"Cache-Control": "no-store"})
            return

        if path == "/admin/api/photo/file":
            # 后台缩略图：直接返回存的彩色 JPEG（比灰阶预览更轻，加载快）
            pid = str(self._params().get("id") or "")
            item = next((p for p in list_photos() if p.get("id") == pid), None)
            if not item or not photo_path(item).exists():
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            self._send(200, photo_path(item).read_bytes(), "image/jpeg",
                       {"Cache-Control": "no-cache"})
            return

        if path == "/health":
            _, etag, data = frame()
            body = json.dumps({
                "ok": True,
                "etag": etag,
                "weather_source": data.get("source"),
                "weather_updated": data.get("updated"),
                "stale": data.get("stale", False),
                "place": data.get("place"),
                "now": data.get("now"),
            }, ensure_ascii=False, indent=2).encode()
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path == "/refresh":
            _, etag, data = frame(force_weather=True)
            body = json.dumps({"ok": True, "etag": etag, "source": data.get("source")},
                              ensure_ascii=False).encode()
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path == "/api/location":
            force = "force=1" in (self.path.split("?", 1)[1] if "?" in self.path else "")
            cfg = config()
            detected = geo.detect(force=force)
            body = json.dumps({
                "configured": cfg["location"],
                "auto": bool(cfg["location"].get("auto")),
                "detected": detected,
                "effective": resolve_location(cfg),
                "hint": "把 config.json 的 location.auto 设为 true 即用探测结果覆盖手填坐标",
            }, ensure_ascii=False, indent=2).encode()
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path == "/api/schedule":
            cfg = config()
            sch = cfg.get("schedule") or {}
            body = json.dumps({
                "interval_minutes": sch.get("interval_minutes", 15),
                "interval_seconds": int(sch.get("interval_minutes", 15)) * 60,
                "sleep_start": sch.get("sleep_start", "23:00"),
                "sleep_end": sch.get("sleep_end", "05:00"),
                "full_refresh_every": sch.get("full_refresh_every", 3),
                "device": cfg.get("device") or {},
            }, ensure_ascii=False).encode()
            self._send(200, body, "application/json; charset=utf-8")
            return

        if path == "/":
            _, _, data = frame()
            cfg = config()
            w, h = board.device_size(cfg)
            html = PREVIEW.format(src=data.get("source", "-"),
                                  upd=data.get("updated", "-"),
                                  dims=f"{w}×{h}",
                                  ts=int(time.time())).encode()
            self._send(200, html, "text/html; charset=utf-8")
            return

        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?")[0]

        if path.startswith("/api/v1/"):
            self._api_v1("POST", self.path)
            return

        if path in ("/admin/api/save", "/admin/api/save.json"):
            try:
                old_loc = dict((config().get("location") or {}))
                save_config(self._params())
                new_loc = config().get("location") or {}
                # 城市/坐标改了就得重新拉天气，否则会沿用旧城市的缓存
                moved = any(old_loc.get(k) != new_loc.get(k)
                            for k in ("auto", "city", "latitude", "longitude", "timezone"))
                _, etag, data = frame(force_weather=moved)  # 立刻重渲染
                body = json.dumps({"ok": True, "etag": etag,
                                   "place": data.get("place"), "moved": moved},
                                  ensure_ascii=False).encode()
                self._send(200, body, "application/json; charset=utf-8")
            except Exception as exc:
                body = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                                  ensure_ascii=False).encode()
                self._send(500, body, "application/json; charset=utf-8")
            return

        if path == "/admin/api/push":
            page = str(self._params().get("page") or "").strip().lower()
            ok, detail = push_kindle(page if page in ("board", "photo") else "")
            body = json.dumps({"ok": ok, "detail": detail}, ensure_ascii=False).encode()
            self._send(200 if ok else 502, body, "application/json; charset=utf-8")
            return

        # ── 照片管理 ──
        if path == "/admin/api/photo/upload":
            try:
                p = self._params()
                item = add_photo(p.get("data") or "", str(p.get("name") or ""))
                body = json.dumps({"ok": True, "photo": item, "photos": list_photos()},
                                  ensure_ascii=False).encode()
                self._send(200, body, "application/json; charset=utf-8")
            except PhotoError as exc:
                body = json.dumps({"ok": False, "error": exc.message},
                                  ensure_ascii=False).encode()
                self._send(exc.status, body, "application/json; charset=utf-8")
            except Exception as exc:
                body = json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                                  ensure_ascii=False).encode()
                self._send(500, body, "application/json; charset=utf-8")
            return

        if path == "/admin/api/photo/delete":
            pid = str(self._params().get("id") or "")
            ok = delete_photo(pid) if pid else False
            body = json.dumps({"ok": ok, "photos": list_photos()}, ensure_ascii=False).encode()
            self._send(200 if ok else 404, body, "application/json; charset=utf-8")
            return

        if path == "/admin/api/photo/move":
            p = self._params()
            try:
                delta = int(p.get("delta") or 0)
            except ValueError:
                delta = 0
            ok = move_photo(str(p.get("id") or ""), delta)
            body = json.dumps({"ok": ok, "photos": list_photos()}, ensure_ascii=False).encode()
            self._send(200 if ok else 400, body, "application/json; charset=utf-8")
            return

        if path in ("/api/image", "/api/image.png"):
            self._image()
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_PATCH(self):
        self._api_v1("PATCH", self.path)

    def do_PUT(self):
        self._api_v1("PUT", self.path)

    def do_DELETE(self):
        self._api_v1("DELETE", self.path)


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"KindleKanban on http://0.0.0.0:{PORT}  "
          f"(admin: /admin  board: /frame.png  open api: /api/v1/todos|notes)", flush=True)
    try:
        frame()  # 预热，失败也不阻塞启动
    except Exception as exc:
        print("warmup failed:", exc, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
