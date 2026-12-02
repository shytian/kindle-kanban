"""看板渲染：Pillow 直接绘制 758x1024 灰阶 PNG（无浏览器依赖）。"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

MAX_TODOS = 8   # 主屏最多画 8 条待办（已完成/未完成都上屏，不做折叠或分页）

# 逻辑画布：所有布局按此坐标绘制，最后再按 device 尺寸/方向变换输出
W, H = 758, 1024
PAD = 32
RIGHT = W - PAD
CONTENT = W - PAD * 2

# 显示方向 → 旋转角度（顺时针，PIL.rotate 为逆时针正数，故取负）
ORIENTATION = {
    "portrait": 0, "landscape": -90,
    "portrait_flip": 180, "landscape_flip": 90,
}

INK9 = (26, 26, 26)
INK6 = (77, 77, 77)
INK4 = (140, 140, 140)
RULE = (217, 217, 217)
PANEL = (242, 242, 242)
WHITE = (255, 255, 255)

FONT_FILE = "/System/Library/Fonts/PingFang.ttc"
WEIGHT_INDEX = {"light": 11, "regular": 2, "medium": 5, "semibold": 8}
WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


@lru_cache(maxsize=64)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_FILE, size, index=WEIGHT_INDEX[weight])


# ---------------------------------------------------------------- 图标（线性，2px 描边）

def _scaled(box, f):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = (x1 - x0) * f, (y1 - y0) * f
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def _cloud_solid(d, box, color, stroke, bg=WHITE):
    """实心云 + 内缩留白，得到描边观感且无内部交叠线。"""
    def shape(b, c):
        x0, y0, x1, y1 = b
        w, h = x1 - x0, y1 - y0
        d.ellipse((x0 + 0.02 * w, y0 + 0.40 * h, x0 + 0.54 * w, y0 + 0.94 * h), fill=c)
        d.ellipse((x0 + 0.18 * w, y0 + 0.16 * h, x0 + 0.80 * w, y0 + 0.82 * h), fill=c)
        d.ellipse((x0 + 0.48 * w, y0 + 0.42 * h, x0 + 0.99 * w, y0 + 0.94 * h), fill=c)
        d.rectangle((x0 + 0.26 * w, y0 + 0.60 * h, x0 + 0.74 * w, y0 + 0.94 * h), fill=c)

    x0, y0, x1, y1 = box
    size = min(x1 - x0, y1 - y0)
    inset = max(0.10, stroke / size * 1.6)
    shape(box, color)
    shape(_scaled(box, 1 - inset * 2), bg)


def _sun(d, box, color, stroke):
    x0, y0, x1, y1 = box
    w = x1 - x0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = w * 0.26
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color, width=stroke)
    import math
    for i in range(8):
        a = math.radians(i * 45)
        x0_, y0_ = cx + math.cos(a) * r * 1.55, cy + math.sin(a) * r * 1.55
        x1_, y1_ = cx + math.cos(a) * r * 2.05, cy + math.sin(a) * r * 2.05
        d.line((x0_, y0_, x1_, y1_), fill=color, width=stroke)


def draw_icon(d, kind: str, x: float, y: float, size: int, color=INK9, stroke: int = 2):
    """在 (x,y) 处绘制 size 见方的天况图标。"""
    box = (x, y, x + size, y + size)
    s = max(2, round(size / 22))
    x0, y0, w, h = x, y, size, size

    if kind == "sun":
        _sun(d, box, color, s)
    elif kind == "partly":
        _sun(d, (x0, y0, x0 + w * 0.62, y0 + h * 0.62), color, s)
        _cloud_solid(d, (x0 + w * 0.30, y0 + h * 0.36, x0 + w * 1.0, y0 + h * 0.96), color, s)
    elif kind == "cloud":
        _cloud_solid(d, (x0, y0 + h * 0.10, x0 + w, y0 + h * 0.88), color, s)
    elif kind == "rain":
        _cloud_solid(d, (x0, y0, x0 + w, y0 + h * 0.72), color, s)
        for i in (0.28, 0.5, 0.72):
            d.line((x0 + w * i, y0 + h * 0.80, x0 + w * i - w * 0.10, y0 + h * 0.98),
                   fill=color, width=s)
    elif kind == "snow":
        _cloud_solid(d, (x0, y0, x0 + w, y0 + h * 0.72), color, s)
        for i in (0.28, 0.5, 0.72):
            cx, cy = x0 + w * i, y0 + h * 0.90
            r = w * 0.06
            d.line((cx - r, cy, cx + r, cy), fill=color, width=s)
            d.line((cx, cy - r, cx, cy + r), fill=color, width=s)
    elif kind == "thunder":
        _cloud_solid(d, (x0, y0, x0 + w, y0 + h * 0.70), color, s)
        d.line([(x0 + w * 0.56, y0 + h * 0.72), (x0 + w * 0.42, y0 + h * 0.93),
                (x0 + w * 0.54, y0 + h * 0.93), (x0 + w * 0.44, y0 + h * 1.02)],
               fill=color, width=s, joint="curve")
    elif kind == "fog":
        _cloud_solid(d, (x0, y0, x0 + w, y0 + h * 0.68), color, s)
        for i, yy in enumerate((0.78, 0.92)):
            d.line((x0 + w * (0.16 + 0.1 * i), y0 + h * yy,
                    x0 + w * (0.84 - 0.1 * i), y0 + h * yy), fill=color, width=s)
    else:
        _cloud_solid(d, (x0, y0, x0 + w, y0 + h * 0.88), color, s)


# ---------------------------------------------------------------- 文案工具

def day2cn(n: int) -> str:
    digits = "零一二三四五六七八九"
    if n == 10:
        return "初十"
    if n < 10:
        return "初" + digits[n]
    if n < 20:
        return "十" + digits[n - 10]
    if n == 20:
        return "二十"
    if n < 30:
        return "廿" + digits[n - 20]
    return "三十"


LUNAR_MONTHS = ["正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "冬", "腊"]


def lunar_label(now: dt.datetime) -> str:
    try:
        from zhdate import ZhDate
        z = ZhDate.from_datetime(now)
        return LUNAR_MONTHS[z.lunar_month - 1] + "月" + day2cn(z.lunar_day)
    except Exception:
        return ""


def wrap(d, text: str, f, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur); cur = ""; continue
        if d.textlength(cur + ch, font=f) > max_w and cur:
            lines.append(cur); cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def ellipsize(d, text: str, f, max_w: int) -> str:
    """单行按像素宽截断并加省略号。横屏右栏较窄，25 字待办放不下时用。"""
    if d.textlength(text, font=f) <= max_w:
        return text
    out = text
    while out and d.textlength(out + "…", font=f) > max_w:
        out = out[:-1]
    return out + "…"


def pick_quote(cfg: dict, now: dt.datetime) -> str:
    quotes = cfg.get("quotes") or []
    if not quotes:
        return ""
    return quotes[now.toordinal() % len(quotes)]


# ---------------------------------------------------------------- 主绘制

def _visible(cfg: dict, name: str) -> bool:
    """模块开关：未配置时默认显示（向后兼容旧配置）。"""
    m = cfg.get("modules") or {}
    return bool(m.get(name, True))


def render(cfg: dict, weather: dict, now: dt.datetime | None = None,
           page: int = 1, total_pages: int = 1) -> Image.Image:
    """按设备方向排版，输出目标分辨率的 RGB 图。

    page/total_pages 决定页脚「上一页/下一页」的使能状态；目前内容只有一页，
    默认 1/1 → 两个按钮都是禁用态。
    """
    now = now or dt.datetime.now()
    dev = cfg.get("device") or {}
    orient = str(dev.get("orientation") or "portrait")
    if orient in ("landscape", "landscape_flip"):
        img = _render_landscape(cfg, weather, now, page, total_pages)
    else:
        img = _render_portrait(cfg, weather, now, page, total_pages)
    img = _apply_device(img, cfg, orient)
    return img


def render_photo(photo: Image.Image, cfg: dict, *, idx: int = 0, total: int = 1,
                 now: dt.datetime | None = None) -> Image.Image:
    """照片页：把照片等比缩放居中铺满设备画布，页脚保留「更新/退出」按钮。

    照片本身经过本质变换为 16 灰阶抖动图（在 app 层 to_eink_png(dither=True)），
    这里只负责排版。留白用白边 letterbox，不裁切，保证整张照片可见。

    idx/total 决定页脚的「照片 N/M」字样；只有一张时省略计数。
    """
    now = now or dt.datetime.now()
    tw, th = device_size(cfg)
    dev = cfg.get("device") or {}
    orient = str(dev.get("orientation") or "portrait")
    # 页脚高度：与信息页一致（约 60px），给底部按钮留出位置，照片不压到按钮
    footer_h = 62
    pad_x = PAD  # 32：与信息页页脚按钮同基准，保证物理热区完全对齐

    img = Image.new("RGB", (tw, th), WHITE)
    d = ImageDraw.Draw(img)

    # 可用相框区域（扣掉上下边距和页脚）
    box_left, box_top = 8, 8
    box_right, box_w_end = tw - 8, th - footer_h
    avail_w, avail_h = box_right - box_left, box_w_end - box_top

    # 等比缩放（contain），居中
    ph = photo.convert("RGB")
    scale = min(avail_w / ph.width, avail_h / ph.height)
    new_size = (max(1, round(ph.width * scale)), max(1, round(ph.height * scale)))
    ph = ph.resize(new_size, Image.LANCZOS)
    px = box_left + (avail_w - ph.width) // 2
    py = box_top + (avail_h - ph.height) // 2
    img.paste(ph, (px, py))

    # ── 页脚分隔线 + 按钮（坐标与信息页一致，复用已调好的触摸热区）──
    # 物理屏永远是竖屏（eips 无法旋转），照片页也始终按竖屏排版，按钮落在
    # 竖屏热区。服务端在照片模式会下发 X-Kanban-Orient: portrait，让
    # touch-watch 自动切回竖屏热区，避免横屏热区对不上照片页按钮。
    fy = th - 34
    d.rectangle((pad_x, th - footer_h + 4, tw - pad_x, th - footer_h + 5), fill=RULE)
    upd_end = _draw_update_button(d, pad_x, fy, right=False)
    # 与信息页「照片」按钮同处 PAGER_ZONE；照片页这里显示「看板」，点它切回
    sw_end = _draw_page_switch(d, upd_end + 14, fy, "看板")
    exit_left = _draw_exit_button(d, tw - pad_x, fy, right=True)

    # 照片序号在切页按钮右侧；「更新于」与信息页完全一致——画在页脚行 fy、
    # 右对齐贴住「退出」按钮左侧（anchor=rm），不再单独抬到上一行。
    f_info = font("regular", 18)
    counter = f"照片 {idx + 1}/{total}" if total > 1 else "照片"
    d.text((sw_end + 14, fy), counter, font=f_info, fill=INK6, anchor="lm")
    stamp = "更新于 " + now.strftime("%H:%M:%S")
    d.text((exit_left - 14, fy), stamp, font=f_info, fill=INK4, anchor="rm")

    return img


def _render_portrait(cfg: dict, weather: dict, now: dt.datetime,
                     page: int = 1, total_pages: int = 1) -> Image.Image:
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)

    show_date = _visible(cfg, "date")
    show_weather = _visible(cfg, "weather")

    y = 20  # 动态游标：随可见板块上移

    # ── 页头第一行：日期大字 ⇄ 当天天气
    has_head = show_date or show_weather
    if show_date:
        date_str = f"{now.month}月{now.day}日"
        d.text((PAD, y), date_str, font=font("light", 60), fill=INK9, anchor="la")

    now_w = weather["now"]
    if show_weather:
        city = weather.get("place", cfg["location"]["city"])
        f_city, f_temp, f_rng = font("regular", 22), font("semibold", 56), font("regular", 26)
        seq: list[tuple] = [
            ("t", city, f_city, d.textlength(city, font=f_city)),
            ("g", 14, None, 14),
            ("t", f"{now_w['temp']}°", f_temp, d.textlength(f"{now_w['temp']}°", font=f_temp)),
            ("g", 12, None, 12),
            ("i", now_w["kind"], 44, 44),
            ("g", 12, None, 12),
        ]
        rng = f"{now_w.get('min', '')}° / {now_w.get('max', '')}°"
        seq.append(("t", rng, f_rng, d.textlength(rng, font=f_rng)))
        x = RIGHT - sum(s[3] for s in seq)
        cy = y + 34  # 与日期大字视觉中线对齐
        for kind, payload, payload2, width in seq:
            if kind == "g":
                x += width
            elif kind == "t":
                col = INK6 if payload in (city, rng) else INK9
                d.text((x, cy), payload, font=payload2, fill=col, anchor="lm")
                x += width
            else:
                draw_icon(d, payload, x, cy - payload2 / 2, payload2, INK9)
                x += width

    head1_h = 96 if (has_head and (show_date or show_weather)) else 0
    y += head1_h

    # ── 页头第二行：农历·星期 ⇄ 两日预报
    if show_date:
        lunar = lunar_label(now)
        small = " · ".join(x for x in [lunar, WEEK_CN[now.weekday()]] if x)
        d.text((PAD, y), small, font=font("regular", 20), fill=INK6, anchor="la")

    if show_weather:
        f_lab, f_tmp = font("regular", 20), font("semibold", 20)
        items = [(day["kind"], day["label"], f"{day['max']}°", f"/{day['min']}°")
                 for day in (weather.get("days") or [])[:2]]
        if items:
            gap = 26
            widths = [26 + 8 + d.textlength(lab, font=f_lab) + 8 +
                      d.textlength(hi, font=f_tmp) + d.textlength(lo, font=f_tmp)
                      for _, lab, hi, lo in items]
            x = RIGHT - (sum(widths) + gap * (len(items) - 1))
            for (kind, lab, hi, lo), wdt in zip(items, widths):
                draw_icon(d, kind, x, y - 3, 26, INK6)
                tx = x + 26 + 8
                d.text((tx, y), lab, font=f_lab, fill=INK6, anchor="la")
                tx += d.textlength(lab, font=f_lab) + 8
                d.text((tx, y), hi, font=f_tmp, fill=INK9, anchor="la")
                tx += d.textlength(hi, font=f_tmp)
                d.text((tx, y), lo, font=f_tmp, fill=INK4, anchor="la")
                x += wdt + gap

    if has_head:
        y += 50
        d.rectangle((PAD, y, RIGHT, y + 1), fill=RULE)  # 分隔线
        y += 22

    # ── 待办：不做分页/折叠，最多 8 条全部上屏；已完成用实心勾框+删除线区分
    todos = cfg.get("todos", [])[:MAX_TODOS]
    done_n = sum(1 for t in todos if t.get("done"))
    pending_n = len(todos) - done_n          # 徽标显示「未完成 / 总数」，更符合待办直觉
    f_h2 = font("semibold", 26)
    f_badge = font("semibold", 20)

    if _visible(cfg, "todos"):
        d.text((PAD, y), "待办", font=f_h2, fill=INK9, anchor="la")
        title_w = d.textlength("待办", font=f_h2)
        badge = f"{pending_n} / {len(todos)}"
        bw = d.textlength(badge, font=f_badge)
        bx = PAD + title_w + 16
        d.rounded_rectangle((bx, y + 2, bx + bw + 20, y + 34), radius=4, fill=INK9)
        d.text((bx + 10, y + 18), badge, font=f_badge, fill=WHITE, anchor="lm")

        # 8 条全上屏：行高压到 56，给下方便签留出空间（原 64 会把便签挤出屏幕）
        row_h = 56
        y += 42
        f_item = font("regular", 26)
        for t in todos:
            cy_box = y + row_h // 2
            if t.get("done"):
                d.rounded_rectangle((PAD, cy_box - 8, PAD + 16, cy_box + 8), radius=3, fill=INK6)
                d.line((PAD + 4, cy_box, PAD + 7, cy_box + 4, PAD + 13, cy_box - 4),
                       fill=WHITE, width=2)
                col = INK4
            else:
                d.rectangle((PAD, cy_box - 7, PAD + 14, cy_box + 7), outline=INK9, width=2)
                col = INK9
            shown_text = ellipsize(d, t["text"], f_item, RIGHT - (PAD + 32))
            d.text((PAD + 32, cy_box), shown_text, font=f_item, fill=col, anchor="lm")
            if t.get("done"):
                tw = d.textlength(shown_text, font=f_item)
                d.line((PAD + 32, cy_box, PAD + 32 + tw, cy_box), fill=INK4, width=1)
            d.rectangle((PAD, y + row_h - 1, RIGHT, y + row_h), fill=RULE)
            y += row_h

    # ── 便签（只能 1 条、最多 100 字；不显示标签名，只画正文）
    if _visible(cfg, "notes"):
        notes = cfg.get("notes")
        if notes is None:  # 兼容旧的单条 note 配置
            old = cfg.get("note") or {}
            notes = [old] if old.get("text") else []
        notes = [n for n in notes if (n or {}).get("text")][:1]

        if notes:
            ny = y + 22
            d.text((PAD, ny), "便签", font=f_h2, fill=INK9, anchor="la")

            f_note = font("regular", 24)
            inner_w = CONTENT - 44
            card_top = ny + 48
            bottom = 940  # 页脚上沿，放不下的正文不再画
            for n in notes:
                lines = wrap(d, n.get("text", ""), f_note, inner_w)[:4]
                card_h = 16 + len(lines) * 34 + 16
                if card_top + card_h > bottom:
                    break
                d.rounded_rectangle((PAD, card_top, RIGHT, card_top + card_h), radius=4, fill=PANEL)
                ly = card_top + 16
                for line in lines:
                    d.text((PAD + 22, ly), line, font=f_note, fill=INK9, anchor="la")
                    ly += 34
                card_top += card_h + 14

    # ── 页脚（贴底）：「更新」+ 上一页/下一页 + 短语 + 更新时间 +「退出」
    # 独占模式下 framework(cvm) 被冻结，屏幕任何位置都不会被书库接管，
    # 因此不再需要避开书库热区；「更新」留左下、「退出」独占右下，两端拉开避免误触。
    fy = H - 34                     # 990：压在屏幕底部
    upd_end = _draw_update_button(d, PAD, fy, right=False)
    # 原「上一页/下一页」（单页禁用）位置改为「照片」切页按钮，物理热区不变
    pager_end = _draw_page_switch(d, upd_end + 14, fy, "照片")
    exit_left = _draw_exit_button(d, RIGHT, fy, right=True)

    stamp = _footer_stamp(weather, now)
    f_stamp = font("regular", 18)
    stamp_w = d.textlength(stamp, font=f_stamp)
    stamp_right = exit_left - 14
    d.text((stamp_right, fy), stamp, font=f_stamp, fill=INK4, anchor="rm")

    if _visible(cfg, "quote"):
        left_lim = pager_end + 16
        right_lim = stamp_right - stamp_w - 16
        avail = max(120, right_lim - left_lim)
        quote = "「" + pick_quote(cfg, now) + "」"
        # 20 → 18 → 17 逐档降字号，尽量保住完整句子；仍超出才逐字截断。
        f_q = font("regular", 20)
        for _size in (20, 18, 17):
            f_q = font("regular", _size)
            if d.textlength(quote, font=f_q) <= avail:
                break
        # 必须是 [:-2]：quote 末尾是「」」，用 [:-1] 去掉引号又补回引号，
        # 字符串和长度都不变 → 无限循环（页脚区域变窄时必现）。
        while d.textlength(quote, font=f_q) > avail and len(quote) > 4:
            quote = quote[:-2] + "」"
        if quote != "「」":
            d.text(((left_lim + right_lim) // 2, fy), quote, font=f_q, fill=INK6, anchor="mm")

    return img


def _render_landscape(cfg: dict, weather: dict, now: dt.datetime,
                      page: int = 1, total_pages: int = 1) -> Image.Image:
    """横屏专用排版：1024×758，左栏日期/天气，右栏待办/便签，页脚横贯底部。"""
    LW, LH = 1024, 758
    img = Image.new("RGB", (LW, LH), WHITE)
    d = ImageDraw.Draw(img)
    PAD_L, RIGHT_L = 36, LW - 36
    show_date = _visible(cfg, "date")
    show_weather = _visible(cfg, "weather")
    show_todos = _visible(cfg, "todos")
    show_notes = _visible(cfg, "notes")

    # 左右分栏线
    COL = 470
    d.rectangle((COL, 30, COL, LH - 70), fill=RULE)

    # ── 左栏：日期 + 天气
    ly = 40
    if show_date:
        d.text((PAD_L, ly), f"{now.month}月{now.day}日", font=font("light", 68), fill=INK9, anchor="la")
        ly += 84
        lunar = lunar_label(now)
        small = " · ".join(x for x in [lunar, WEEK_CN[now.weekday()]] if x)
        d.text((PAD_L + 2, ly), small, font=font("regular", 24), fill=INK6, anchor="la")
        ly += 56

    if show_weather:
        now_w = weather["now"]
        city = weather.get("place", cfg["location"]["city"])
        d.text((PAD_L, ly), city, font=font("regular", 30), fill=INK6, anchor="la")
        d.text((PAD_L, ly + 52), f"{now_w['temp']}°", font=font("semibold", 118), fill=INK9, anchor="la")
        draw_icon(d, now_w["kind"], PAD_L + 200, ly + 60, 60, INK9)
        rng = f"{now_w.get('min', '')}° / {now_w.get('max', '')}°"
        d.text((PAD_L + 4, ly + 178), rng, font=font("regular", 30), fill=INK6, anchor="la")
        ly += 216
        # 两日预报
        f_lab, f_tmp = font("regular", 24), font("semibold", 24)
        items = [(day["kind"], day["label"], f"{day['max']}°", f"/{day['min']}°")
                 for day in (weather.get("days") or [])[:2]]
        for i, (kind, lab, hi, lo) in enumerate(items):
            yy = ly + i * 44
            draw_icon(d, kind, PAD_L, yy - 4, 30, INK6)
            tx = PAD_L + 40
            d.text((tx, yy), lab, font=f_lab, fill=INK6, anchor="la")
            tx += d.textlength(lab, font=f_lab) + 12
            d.text((tx, yy), hi, font=f_tmp, fill=INK9, anchor="la")
            tx += d.textlength(hi, font=f_tmp)
            d.text((tx, yy), lo, font=f_tmp, fill=INK4, anchor="la")

    # ── 右栏：待办 + 便签
    rx = COL + 30
    r_right = RIGHT_L - 10
    ry = 40
    f_h2 = font("semibold", 28)
    f_badge = font("semibold", 20)

    if show_todos:
        todos = cfg.get("todos", [])[:MAX_TODOS]
        done_n = sum(1 for t in todos if t.get("done"))
        pending_n = len(todos) - done_n
        d.text((rx, ry), "待办", font=f_h2, fill=INK9, anchor="la")
        badge = f"{pending_n} / {len(todos)}"
        bw = d.textlength(badge, font=f_badge)
        bx = rx + d.textlength("待办", font=f_h2) + 14
        d.rounded_rectangle((bx, ry + 2, bx + bw + 18, ry + 32), radius=4, fill=INK9)
        d.text((bx + 9, ry + 17), badge, font=f_badge, fill=WHITE, anchor="lm")

        row_h = 46
        ry += 46
        f_item = font("regular", 25)
        todo_max_w = r_right - (rx + 30) - 8
        for t in todos:
            cy = ry + row_h // 2
            if t.get("done"):
                d.rounded_rectangle((rx, cy - 7, rx + 15, cy + 7), radius=3, fill=INK6)
                d.line((rx + 4, cy, rx + 7, cy + 4, rx + 12, cy - 4), fill=WHITE, width=2)
                col = INK4
            else:
                d.rectangle((rx, cy - 6, rx + 14, cy + 6), outline=INK9, width=2)
                col = INK9
            shown_text = ellipsize(d, t["text"], f_item, todo_max_w)
            d.text((rx + 30, cy), shown_text, font=f_item, fill=col, anchor="lm")
            if t.get("done"):
                tw = d.textlength(shown_text, font=f_item)
                d.line((rx + 30, cy, rx + 30 + tw, cy), fill=INK4, width=1)
            d.rectangle((rx, ry + row_h - 1, r_right, ry + row_h), fill=RULE)
            ry += row_h

    if show_notes:
        notes = cfg.get("notes")
        if notes is None:
            old = cfg.get("note") or {}
            notes = [old] if old.get("text") else []
        notes = [n for n in notes if (n or {}).get("text")][:1]
        if notes:
            ny = ry + 20
            d.text((rx, ny), "便签", font=f_h2, fill=INK9, anchor="la")
            f_note = font("regular", 21)
            note_max_w = r_right - rx - 40
            card_top = ny + 40
            bottom = LH - 66
            for n in notes:
                lines = wrap(d, n.get("text", ""), f_note, note_max_w)[:6]
                card_h = 12 + len(lines) * 27 + 12
                if card_top + card_h > bottom:
                    break
                d.rounded_rectangle((rx, card_top, r_right, card_top + card_h), radius=4, fill=PANEL)
                tyy = card_top + 12
                for line in lines:
                    d.text((rx + 18, tyy), line, font=f_note, fill=INK9, anchor="la")
                    tyy += 27
                card_top += card_h + 12

    # ── 页脚（贴底）：与竖屏完全同序 ——「更新」+ 翻页 + 短语 + 更新时间 +「退出」
    # 横屏逻辑画布会整体旋转：landscape 转 90°、landscape_flip 转 -90°。
    # 无论哪种旋转，逻辑左端都落到用户手持时的左下、逻辑右端都落到右下，
    # 因此按钮顺序照抄竖屏即可保证「更新左下、退出右下」在三个方向一致。
    fy = LH - 34
    upd_end = _draw_update_button(d, PAD_L, fy, right=False)
    pager_end = _draw_page_switch(d, upd_end + 14, fy, "照片")

    stamp = _footer_stamp(weather, now)
    f_stamp = font("regular", 18)
    stamp_w = d.textlength(stamp, font=f_stamp)

    exit_left = _draw_exit_button(d, RIGHT_L, fy, right=True)
    stamp_right = exit_left - 14
    d.text((stamp_right, fy), stamp, font=f_stamp, fill=INK4, anchor="rm")

    if _visible(cfg, "quote"):
        left_lim = pager_end + 16
        right_lim = stamp_right - stamp_w - 16
        avail = max(120, right_lim - left_lim)
        quote = "「" + pick_quote(cfg, now) + "」"
        f_q = font("regular", 20)
        for _size in (20, 18, 17):
            f_q = font("regular", _size)
            if d.textlength(quote, font=f_q) <= avail:
                break
        # 必须是 [:-2]：quote 末尾是「」」，用 [:-1] 去掉引号又补回引号，
        # 字符串和长度都不变 → 无限循环（页脚区域变窄时必现）。
        while d.textlength(quote, font=f_q) > avail and len(quote) > 4:
            quote = quote[:-2] + "」"
        if quote != "「」":
            d.text(((left_lim + right_lim) // 2, fy), quote, font=f_q, fill=INK6, anchor="mm")
    return img


def device_size(cfg: dict) -> tuple[int, int]:
    """返回 eips 实际输出分辨率（始终竖屏：短边×长边）。

    Kindle 物理屏是竖的，eips 无法旋转。横屏排版会在 _apply_device 里
    整体旋转 90° 后填进竖屏画布，因此输出永远是「短边×长边」，
    避免横图直接铺到竖屏导致的右侧裁切。
    """
    dev = cfg.get("device") or {}
    w, h = int(dev.get("width") or W), int(dev.get("height") or H)
    return (min(w, h), max(w, h))


def _apply_device(img: Image.Image, cfg: dict, orient: str = "portrait") -> Image.Image:
    """把布局图落到物理竖屏画布：横屏排版先旋转 90°，再缩放到输出分辨率。"""
    tw, th = device_size(cfg)
    if orient in ("landscape", "landscape_flip"):
        # 横版排版(宽>高)整体旋转成竖版，内容完整、横持 Kindle 阅读
        img = img.rotate(90 if orient == "landscape" else -90, expand=True)
    if img.size != (tw, th):
        img = img.resize((tw, th), Image.LANCZOS)
    return img


def _draw_page_switch(d, x: float, y: float, label: str, size: int = 18,
                      width: int = 152) -> float:
    """在页脚「翻页」热区画一个切页按钮（PAGER_ZONE）。

    宽度刻意沿用原「上一页/下一页」按钮组的跨度（约 152px），这样物理热区
    touch-watch.sh 的 PAGER_ZONE 不用改，点这个按钮就切换看板/照片页。
    """
    f = font("regular", size)
    h = size + 8
    d.rounded_rectangle((x, y - h / 2, x + width, y + h / 2), radius=3,
                        outline=INK9, width=2)
    d.text((x + width / 2, y), label, font=f, fill=INK9, anchor="mm")
    return x + width


def _draw_pager(d, x: float, y: float, prev_on: bool, next_on: bool, size: int = 18) -> float:
    """在页脚行左侧画「上一页 / 下一页」两个按钮，返回整组右缘 x。

    描边圆角小框即可：使能态用主墨色 INK9，禁用态整体降到浅灰（边框 RULE、
    文字 INK4），墨水屏上区分足够明显，且不用填黑块。
    """
    f = font("regular", size)
    pad_x, gap = 9, 8
    h = size + 8
    for text, on in (("上一页", prev_on), ("下一页", next_on)):
        w = d.textlength(text, font=f) + pad_x * 2
        d.rounded_rectangle((x, y - h / 2, x + w, y + h / 2), radius=3,
                            outline=INK9 if on else RULE, width=2)
        d.text((x + w / 2, y), text, font=f, fill=INK9 if on else INK4, anchor="mm")
        x += w + gap
    return x - gap


def _footer_stamp(weather: dict, now: dt.datetime) -> str:
    """页脚「更新于」= 看板本次渲染时间，不是天气抓取时间。

    原来取 weather["updated"]，天气走缓存时它不变，手动点「更新」后右下角
    纹丝不动，看起来像没刷新。改成渲染时刻后每次重画都会前进；只显示 HH:MM
    是为了省出页脚宽度给短语。精确到秒，这样同一分钟内连点也能看出变化。
    """
    return "更新于 " + now.strftime("%H:%M:%S")


# ---------------------------------------------------------------- 手动更新按钮

# 按钮画在页脚行两端：三个方向都是「更新」左下、「退出」右下（横屏的逻辑
# 左右经旋转后正好对应手持视角的左下/右下），顺序与竖屏一致，避免误触。
# 三方向物理触摸热区见 touch-watch.sh；独占模式下 framework 被冻结，点任意
# 位置都不会被书库接管，只有「退出」会解冻。


def _draw_update_button(d, x: float, y: float, size: int = 18, right: bool = True) -> float:
    """在页脚行画「更新」按钮。

    right=True  → x 是按钮右缘，返回左缘（贴行尾，竖屏/横屏都用于「退出」）
    right=False → x 是按钮左缘，返回右缘（贴行首，竖屏/横屏都用于「更新」）

    视觉与「上一页/下一页」保持一致：圆角描边 + 主墨色文字。它始终使能，
    点击触发一次手动刷新；恒定绘制，不受模块开关影响。
    """
    f = font("regular", size)
    pad_x = 9
    h = size + 8
    text = "更新"
    w = d.textlength(text, font=f) + pad_x * 2
    if right:
        x0 = x - w
        edge = x - w
    else:
        x0 = x
        edge = x + w
    d.rounded_rectangle((x0, y - h / 2, x0 + w, y + h / 2), radius=3,
                        outline=INK9, width=2)
    d.text((x0 + w / 2, y), text, font=f, fill=INK9, anchor="mm")
    return edge


def _draw_exit_button(d, x: float, y: float, size: int = 18, right: bool = True) -> float:
    """在页脚行画「退出」按钮——独占模式下唯一能离开看板、回到书库首页的入口。

    坐标语义与 _draw_update_button 一致：
      right=True  → x 是按钮右缘，返回左缘（竖屏/横屏都贴右下角）
      right=False → x 是按钮左缘，返回右缘（保留给对称布局用）

    刻意与「更新」分居两端，避免误触退出；它是唯一会解冻 framework 的按钮。
    物理热区见 kindle/touch-watch.sh 的 EXIT_ZONE（三方向各一组）。
    """
    f = font("regular", size)
    pad_x = 9
    h = size + 8
    text = "退出"
    w = d.textlength(text, font=f) + pad_x * 2
    if right:
        x0 = x - w
        edge = x - w
    else:
        x0 = x
        edge = x + w
    d.rounded_rectangle((x0, y - h / 2, x0 + w, y + h / 2), radius=3,
                        outline=INK6, width=2)
    d.text((x0 + w / 2, y), text, font=f, fill=INK6, anchor="mm")
    return edge


# ---------------------------------------------------------------- 通用文字页（供 /api/image 使用）

def _fit_font(d, text: str, max_w: float, weight: str, start: int, minimum: int = 24):
    """从 start 起逐级缩小，直到文字宽度放得下。"""
    s = start
    while s > minimum and d.textlength(text, font=font(weight, s)) > max_w:
        s -= 2
    return font(weight, max(minimum, s))


def render_text_page(*, title: str = "", sub: str = "", body: str = "",
                     footer: str = "", align: str = "left", size: int = 28,
                     w: int = W, h: int = H, invert: bool = False) -> Image.Image:
    """把一组文字排成一页 Kindle 画面：标题 / 副标题 / 正文 / 页脚。

    正文自动换行、自动缩字号、超高时截断；整体垂直居中。
    """
    bg = INK9 if invert else WHITE
    fg = WHITE if invert else INK9
    muted = (196, 196, 196) if invert else INK6
    faint = (140, 140, 140) if invert else INK4
    rule = (88, 88, 88) if invert else RULE

    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)

    pad = max(24, round(w * 0.042))
    content_w = w - pad * 2
    center = align == "center"
    ax = w / 2 if center else pad
    anchor_x = "ma" if center else "la"

    y = pad

    # 标题
    if title:
        f_t = _fit_font(d, title, content_w, "light", max(34, round(h * 0.055)))
        d.text((ax, y), title, font=f_t, fill=fg, anchor=anchor_x)
        y += round(f_t.size * 1.32)

    # 副标题
    if sub:
        f_s = _fit_font(d, sub, content_w, "regular", max(20, round(size * 0.72)), 14)
        d.text((ax, y), sub, font=f_s, fill=muted, anchor=anchor_x)
        y += round(f_s.size * 1.75)

    if title or sub:
        y += 14
        d.rectangle((pad, y, w - pad, y + 1), fill=rule)
        y += 26

    # 正文可用高度（给页脚留位置）
    footer_top = h - pad - (34 if footer else 0)

    lines: list[str] = []
    f_body = font("regular", size)
    lh = round(size * 1.5)
    if body:
        s = max(14, min(size, 64))
        while True:
            f_body = font("regular", s)
            lh = round(s * 1.5)
            lines = []
            for para in body.replace("\r\n", "\n").split("\n"):
                lines.extend(wrap(d, para, f_body, content_w) if para.strip() else [""])
            if len(lines) * lh <= footer_top - y or s <= 14:
                break
            s -= 2

        # 实在放不下就截断
        room = max(1, (footer_top - y) // lh)
        if len(lines) > room:
            lines = lines[:room]
            lines[-1] = (lines[-1][:-1] + "…") if lines[-1] else "…"

        # 垂直居中
        block_h = len(lines) * lh
        ly = y + max(0, (footer_top - y - block_h) // 2)
        for line in lines:
            if line:
                d.text((ax, ly), line, font=f_body, fill=fg, anchor=anchor_x)
            ly += lh

    # 页脚
    if footer:
        f_f = _fit_font(d, footer, content_w, "regular", max(18, round(size * 0.62)), 12)
        d.text((ax, h - pad), footer, font=f_f, fill=faint,
               anchor="ms" if center else "ls")

    return img


def _fs16(g: Image.Image) -> Image.Image:
    """手写 Floyd-Steinberg 抖动到固定 16 级灰阶（0,17,…,255）。

    不用 PIL 的 quantize：FASTOCTREE 按整图直方图建调色板，全白页面会把
    浅灰面板(242)和白底(255)并成一级，卡片底色丢失；palette= 参数在
    Pillow 13 下的映射也不可靠。约 1.2s/帧，照片页才值得开。
    """
    w, h = g.size
    px = list(g.getdata())
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x
            old = px[i]
            new = min(255, max(0, (old + 8) // 17 * 17))
            px[i] = new
            err = old - new
            if err:
                if x + 1 < w:
                    px[i + 1] += err * 7 // 16
                if y + 1 < h:
                    dn = i + w
                    if x > 0:
                        px[dn - 1] += err * 3 // 16
                    px[dn] += err * 5 // 16
                    if x + 1 < w:
                        px[dn + 1] += err * 1 // 16
    return Image.frombytes("L", (w, h), bytes(min(255, max(0, p)) for p in px))


def to_eink_png(img: Image.Image, dither: bool = False) -> Image.Image:
    """压到 16 级灰阶（0,17,…,255），输出 8bit 灰度（L 模式）。

    - dither=False（默认）：直接取最近灰阶。适合文字/色块页面，干净锐利。
    - dither=True：Floyd-Steinberg 抖动。适合照片等有连续渐变的页面。
    - 两种方式都输出 8bit 灰度。若存 16 色调色板，PNG 是 4bit 索引图，
      Kindle 的 eips 会报 "8bit only" 拒绝显示。
    """
    g = img.convert("L")
    if dither:
        return _fs16(g)
    return g.point(lambda v: min(255, max(0, (v + 8) // 17 * 17)))
