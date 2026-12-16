#!/usr/bin/env python3
"""
Asia Trip 2026 — Sleek Dark-Mode Daily Photo & Route Map Card Generator.
Usage:
  python3 render_maps.py              # render all days in days.json
  python3 render_maps.py 02_dec18     # render only matching day id(s)
"""
import json
import math
import io
import os
import sys
import hashlib
from concurrent.futures import ThreadPoolExecutor
import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DAYS_JSON = os.path.join(BASE_DIR, "days.json")
OUT_DIR = os.path.join(BASE_DIR, "maps")
CACHE_DIR = os.path.join(BASE_DIR, ".tile_cache")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)

W, H = 1080, 1920
MAP_TOP = 185
MAP_H = 960
MAP_BOT = MAP_TOP + MAP_H

PIN_COLORS = {
    "start":   ((56, 189, 248), (15, 23, 42)),      # Cyan
    "food":    ((251, 146, 60), (28, 25, 23)),      # Orange
    "transit": ((251, 191, 36), (28, 25, 23)),      # Amber
    "photo":   ((250, 204, 21), (20, 18, 10)),      # Bright Gold
    "gimbal":  ((232, 121, 249), (30, 12, 36)),     # Neon Magenta
    "work":    ((52, 211, 153), (10, 32, 24)),      # Emerald (Daniel @ Google HK)
    "solo":    ((244, 114, 182), (38, 16, 28)),     # Rose Pink (Michelle Solo)
}

FONT_PATHS = {
    "bold": "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
    "med": "/usr/share/fonts/truetype/ubuntu/Ubuntu-M.ttf",
    "reg": "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
    "mono": "/usr/share/fonts/truetype/ubuntu/UbuntuMono-B.ttf",
}

def load_font(name, size):
    return ImageFont.truetype(FONT_PATHS[name], size)

def latlon_to_tile_xy(lat, lon, z):
    lat_rad = math.radians(lat)
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return x, y

def fetch_single_tile(args):
    z, tx, ty, tile_px = args
    cache_path = os.path.join(CACHE_DIR, f"esri_dark_{z}_{tx}_{ty}.png")
    if os.path.exists(cache_path):
        try:
            tile = Image.open(cache_path).convert("RGBA")
            if tile.size != (tile_px, tile_px):
                tile = tile.resize((tile_px, tile_px), Image.LANCZOS)
            return (tx, ty, tile)
        except Exception:
            pass

    headers = {"User-Agent": "Mozilla/5.0 (compatible; AsiaTripPlanner/1.0)"}
    base_url = f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{ty}/{tx}"
    ref_url = f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{ty}/{tx}"
    try:
        r1 = requests.get(base_url, headers=headers, timeout=10)
        if r1.status_code == 200:
            tile = Image.open(io.BytesIO(r1.content)).convert("RGBA")
            try:
                r2 = requests.get(ref_url, headers=headers, timeout=8)
                if r2.status_code == 200:
                    ref = Image.open(io.BytesIO(r2.content)).convert("RGBA")
                    tile = Image.alpha_composite(tile, ref)
            except Exception:
                pass
            tile.save(cache_path, "PNG")
            if tile.size != (tile_px, tile_px):
                tile = tile.resize((tile_px, tile_px), Image.LANCZOS)
            return (tx, ty, tile)
    except Exception as e:
        print(f"Tile err {z}/{tx}/{ty}: {e}")
    return (tx, ty, None)

def fetch_dark_map(center_lat, center_lon, zoom, width, height):
    cx, cy = latlon_to_tile_xy(center_lat, center_lon, zoom)
    tile_px = 420

    half_w_tiles = (width / 2.0) / tile_px + 1
    half_h_tiles = (height / 2.0) / tile_px + 1

    x_min = int(math.floor(cx - half_w_tiles))
    x_max = int(math.ceil(cx + half_w_tiles))
    y_min = int(math.floor(cy - half_h_tiles))
    y_max = int(math.ceil(cy + half_h_tiles))

    canvas_w = (x_max - x_min + 1) * tile_px
    canvas_h = (y_max - y_min + 1) * tile_px
    stitched = Image.new("RGBA", (canvas_w, canvas_h), (16, 20, 28, 255))

    tasks = [(zoom, tx, ty, tile_px) for tx in range(x_min, x_max + 1) for ty in range(y_min, y_max + 1)]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for tx, ty, tile in ex.map(fetch_single_tile, tasks):
            if tile is not None:
                stitched.paste(tile, ((tx - x_min) * tile_px, (ty - y_min) * tile_px))

    center_px_x = (cx - x_min) * tile_px
    center_px_y = (cy - y_min) * tile_px
    left = int(round(center_px_x - width / 2.0))
    top = int(round(center_px_y - height / 2.0))
    cropped = stitched.crop((left, top, left + width, top + height)).convert("RGB")
    cropped = ImageEnhance.Contrast(cropped).enhance(1.22)
    cropped = ImageEnhance.Brightness(cropped).enhance(0.95)

    def project(lat, lon):
        tx, ty = latlon_to_tile_xy(lat, lon, zoom)
        px = (tx - x_min) * tile_px - left
        py = (ty - y_min) * tile_px - top + MAP_TOP
        return (px, py)

    return cropped, project

def draw_dashed_polyline(draw, pts, color, width=5, dash=14, gap=10):
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        dist = math.hypot(x2 - x1, y2 - y1)
        if dist == 0:
            continue
        dx, dy = (x2 - x1) / dist, (y2 - y1) / dist
        pos = 0.0
        while pos < dist:
            seg_end = min(pos + dash, dist)
            draw.line([(x1 + dx * pos, y1 + dy * pos), (x1 + dx * seg_end, y1 + dy * seg_end)], fill=color, width=width)
            pos += dash + gap

def draw_solid_polyline(draw, pts, color, width=6):
    for i in range(len(pts) - 1):
        draw.line([pts[i], pts[i + 1]], fill=color, width=width)
    for p in pts[1:-1]:
        r = width // 2
        draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=color)

def draw_rounded_rect(draw, box, radius, fill, outline=None, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)

def sanitize_ascii(s):
    # Ensure Ubuntu font has zero missing glyph boxes (keep CJK out of PIL text unless DejaVu/Noto)
    # Strip any CJK parentheticals on the PNG card (the HTML webpage keeps Chinese names for Amap!)
    import re
    s = re.sub(r"\s*\([^\x00-\x7F]+\)", "", s)
    s = s.replace("★", "*").replace("→", "->").replace("é", "e")
    return s

def render_day(day):
    img = Image.new("RGBA", (W, H), (11, 15, 23, 255))
    c_lat, c_lon = day["center"]
    map_img, proj = fetch_dark_map(c_lat, c_lon, day["zoom"], W, MAP_H)
    img.paste(map_img.convert("RGBA"), (0, MAP_TOP))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for i in range(65):
        a = int(165 * (1 - i / 65.0))
        odraw.line([(0, MAP_TOP + i), (W, MAP_TOP + i)], fill=(11, 15, 23, a))
        odraw.line([(0, MAP_BOT - 1 - i), (W, MAP_BOT - 1 - i)], fill=(11, 15, 23, a))

    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)

    walk_color = (56, 189, 248, 240)
    walk_glow = (56, 189, 248, 95)
    transit_color = (251, 191, 36, 230)
    solo_color = (244, 114, 182, 235)
    solo_glow = (244, 114, 182, 85)
    work_color = (52, 211, 153, 225)

    for seg in day["segments"]:
        pts = [proj(lat, lon) for lat, lon in seg["pts"]]
        who = seg.get("who", "together")
        if who == "michelle":
            if seg["type"] == "walk":
                draw_solid_polyline(gdraw, pts, solo_glow, width=12)
                draw_solid_polyline(odraw, pts, solo_color, width=5)
            else:
                draw_dashed_polyline(odraw, pts, solo_color, width=5, dash=14, gap=10)
        elif who == "daniel":
            draw_solid_polyline(odraw, pts, work_color, width=4)
        else:
            if seg["type"] == "walk":
                draw_solid_polyline(gdraw, pts, walk_glow, width=14)
                draw_solid_polyline(odraw, pts, walk_color, width=5)
            else:
                draw_dashed_polyline(odraw, pts, transit_color, width=5, dash=14, gap=10)

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=6))
    img = Image.alpha_composite(img, glow_layer)
    img = Image.alpha_composite(img, overlay)

    stops = day["stops"]
    halo_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hdraw = ImageDraw.Draw(halo_layer)
    for s in stops:
        px, py = proj(s["lat"], s["lon"])
        col, _ = PIN_COLORS[s["kind"]]
        if s["kind"] == "photo":
            hdraw.ellipse([px - 40, py - 40, px + 40, py + 40], fill=(*col, 115))
        elif s["kind"] == "gimbal":
            hdraw.ellipse([px - 46, py - 46, px + 46, py + 46], fill=(*col, 135))
        else:
            hdraw.ellipse([px - 26, py - 26, px + 26, py + 26], fill=(*col, 70))
    halo_layer = halo_layer.filter(ImageFilter.GaussianBlur(radius=10))
    img = Image.alpha_composite(img, halo_layer)

    draw = ImageDraw.Draw(img)
    f_pin = load_font("bold", 22)
    f_map_lbl = load_font("bold", 19)

    for s in stops:
        px, py = proj(s["lat"], s["lon"])
        col, _ = PIN_COLORS[s["kind"]]
        r = 22 if s["kind"] in ("photo", "gimbal") else 18

        if s["kind"] in ("photo", "gimbal"):
            draw.ellipse([px - r - 6, py - r - 6, px + r + 6, py + r + 6], outline=(*col, 230), width=3)

        draw.ellipse([px - r, py - r, px + r, py + r], fill=(*col, 255), outline=(11, 15, 23, 255), width=3)
        num_txt = str(s["num"])
        bbox = draw.textbbox((0, 0), num_txt, font=f_pin)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((px - tw / 2, py - th / 2 - 3), num_txt, font=f_pin, fill=(11, 15, 23, 255))

        lx, ly = px + s.get("dx", 24), py + s.get("dy", -42)
        prefix = "CAM · " if s["kind"] == "photo" else ("RS4 30m · " if s["kind"] == "gimbal" else "")
        full_lbl = sanitize_ascii(prefix + s["label"])
        lb = draw.textbbox((0, 0), full_lbl, font=f_map_lbl)
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        pad_x, pad_y = 12, 7
        lx = max(16, min(W - lw - pad_x * 2 - 16, lx))
        ly = max(MAP_TOP + 14, min(MAP_BOT - lh - pad_y * 2 - 14, ly))

        pill_bg = (12, 18, 30, 238) if s["kind"] not in ("photo", "gimbal") else (22, 16, 32, 248)
        border_w = 2 if s["kind"] in ("photo", "gimbal") else 1
        draw_rounded_rect(draw, [lx, ly, lx + lw + pad_x * 2, ly + lh + pad_y * 2], 10, fill=pill_bg, outline=(*col, 240), width=border_w)
        draw.text((lx + pad_x, ly + pad_y - 2), full_lbl, font=f_map_lbl, fill=(*col, 255) if s["kind"] in ("photo", "gimbal") else (241, 245, 249, 255))

    # --- HEADER ---
    draw.rectangle([0, 0, W, MAP_TOP], fill=(11, 15, 23, 255))
    f_h1 = load_font("bold", 44)
    f_h2 = load_font("med", 22)
    f_pill = load_font("mono", 17)

    draw.text((40, 24), sanitize_ascii(day["city_tag"]), font=f_h1, fill=(248, 250, 252, 255))
    draw.text((40, 80), sanitize_ascii(day["date_label"]), font=f_h2, fill=(148, 163, 184, 255))

    photo_count = sum(1 for s in stops if s["kind"] == "photo")
    if day.get("workday"):
        badges = [
            (f"SUNSET {day['sunset']}", (250, 204, 21), (42, 36, 12)),
            (f"RS4 · {day['gimbal_time']}", (232, 121, 249), (44, 18, 52)),
            ("SPLIT: WORK + SOLO", (244, 114, 182), (42, 16, 30)),
        ]
    else:
        badges = [
            (f"SUNSET {day['sunset']}", (250, 204, 21), (42, 36, 12)),
            (f"RS4 MINI · {day['gimbal_time']}", (232, 121, 249), (44, 18, 52)),
            (f"{photo_count} PHOTO SPOT{'S' if photo_count != 1 else ''}", (56, 189, 248), (15, 36, 54)),
        ]
    bx, by = 40, 124
    for txt, col, bg in badges:
        tb = draw.textbbox((0, 0), txt, font=f_pill)
        tw = tb[2] - tb[0]
        draw_rounded_rect(draw, [bx, by, bx + tw + 24, by + 36], 18, fill=(*bg, 255), outline=(*col, 210), width=2)
        draw.text((bx + 12, by + 8), txt, font=f_pill, fill=(*col, 255))
        bx += tw + 36

    draw.line([(0, MAP_TOP), (W, MAP_TOP)], fill=(30, 41, 59, 255), width=2)
    draw.line([(0, MAP_BOT), (W, MAP_BOT)], fill=(30, 41, 59, 255), width=2)

    # --- RS4 MINI GIMBAL HERO CARD ---
    g_top = MAP_BOT + 18
    g_bot = g_top + 122
    draw_rounded_rect(draw, [32, g_top, W - 32, g_bot], 18, fill=(32, 16, 42, 255), outline=(232, 121, 249, 230), width=2)
    f_gt = load_font("bold", 22)
    f_med = load_font("med", 20)
    f_gb = load_font("reg", 19)
    draw.text((54, g_top + 15), f"DJI RS4 MINI · 30-MIN CINEMATIC WINDOW ({day['gimbal_time']})", font=f_gt, fill=(240, 171, 252, 255))
    draw.text((54, g_top + 51), sanitize_ascii(day["gimbal_loc"]), font=f_med, fill=(248, 250, 252, 255))
    draw.text((54, g_top + 82), sanitize_ascii(day["gimbal_tip"]), font=f_gb, fill=(203, 213, 225, 255))

    # --- TIMELINE LIST (dynamic spacing for 4-7 stops) ---
    list_top = g_bot + 22
    avail_h = (H - 72) - list_top
    row_h = min(104, avail_h // max(len(stops), 1))
    f_time = load_font("mono", 19)
    f_title = load_font("bold", 23)
    f_tip = load_font("reg", 19)
    f_tag = load_font("mono", 15)

    for idx, s in enumerate(stops):
        ry = list_top + idx * row_h
        col, _ = PIN_COLORS[s["kind"]]
        box_h = min(row_h - 10, 82)
        if s["kind"] in ("photo", "gimbal"):
            rbg = (28, 25, 16, 255) if s["kind"] == "photo" else (30, 16, 38, 255)
            draw_rounded_rect(draw, [32, ry, W - 32, ry + box_h], 13, fill=rbg, outline=(*col, 135), width=1)
        elif s["kind"] == "solo":
            draw_rounded_rect(draw, [32, ry, W - 32, ry + box_h], 13, fill=(32, 16, 26, 255), outline=(*col, 135), width=1)
        elif s["kind"] == "work":
            draw_rounded_rect(draw, [32, ry, W - 32, ry + box_h], 13, fill=(12, 28, 22, 255), outline=(*col, 135), width=1)
        else:
            draw_rounded_rect(draw, [32, ry, W - 32, ry + box_h], 13, fill=(17, 23, 35, 255), outline=(30, 41, 59, 255), width=1)

        cx, cy = 64, ry + box_h // 2
        draw.ellipse([cx - 17, cy - 17, cx + 17, cy + 17], fill=(*col, 255))
        nt = str(s["num"])
        nb = draw.textbbox((0, 0), nt, font=f_time)
        draw.text((cx - (nb[2] - nb[0]) / 2, cy - (nb[3] - nb[1]) / 2 - 2), nt, font=f_time, fill=(11, 15, 23, 255))

        draw.text((96, ry + box_h // 2 - 10), s["time"], font=f_time, fill=(148, 163, 184, 255))

        tx = 204
        title_txt = sanitize_ascii(s["title"])
        draw.text((tx, ry + 10), title_txt, font=f_title, fill=(248, 250, 252, 255))
        ttb = draw.textbbox((0, 0), title_txt, font=f_title)
        tag_x = tx + (ttb[2] - ttb[0]) + 14
        tagb = draw.textbbox((0, 0), s["tag"], font=f_tag)
        tag_w = tagb[2] - tagb[0]
        if tag_x + tag_w + 20 < W - 40:
            draw_rounded_rect(draw, [tag_x, ry + 12, tag_x + tag_w + 16, ry + 34], 8, fill=(15, 23, 42, 255), outline=(*col, 200), width=1)
            draw.text((tag_x + 8, ry + 15), s["tag"], font=f_tag, fill=(*col, 255))

        draw.text((tx, ry + 42), sanitize_ascii(s["tip"]), font=f_tip, fill=(148, 163, 184, 255))

    # --- FOOTER LEGEND ---
    fy = H - 56
    draw.line([(32, fy - 12), (W - 32, fy - 12)], fill=(30, 41, 59, 255), width=2)
    f_leg = load_font("med", 18)

    draw.line([(40, fy + 14), (78, fy + 14)], fill=(56, 189, 248, 255), width=5)
    draw.text((88, fy + 3), "Walk", font=f_leg, fill=(203, 213, 225, 255))

    draw_dashed_polyline(draw, [(165, fy + 14), (208, fy + 14)], (251, 191, 36, 255), width=5, dash=10, gap=6)
    draw.text((218, fy + 3), "Transit", font=f_leg, fill=(203, 213, 225, 255))

    draw.ellipse([315, fy + 6, 331, fy + 22], fill=(250, 204, 21, 255))
    draw.text((341, fy + 3), "Photo Spot", font=f_leg, fill=(250, 204, 21, 255))

    draw.ellipse([470, fy + 6, 486, fy + 22], fill=(232, 121, 249, 255))
    draw.text((496, fy + 3), "RS4 Mini 30m", font=f_leg, fill=(232, 121, 249, 255))

    draw.ellipse([650, fy + 6, 666, fy + 22], fill=(251, 146, 60, 255))
    draw.text((676, fy + 3), "Viral Food", font=f_leg, fill=(251, 146, 60, 255))

    draw.text((W - 205, fy + 5), "ASIA TRIP 2026", font=load_font("mono", 17), fill=(100, 116, 139, 255))

    out_path = os.path.join(OUT_DIR, f"{day['id']}.png")
    img.convert("RGB").save(out_path, "PNG", optimize=True)
    print(f"Rendered {day['id']}.png ({os.path.getsize(out_path)//1024} KB)")

def main():
    with open(DAYS_JSON) as f:
        days = json.load(f)
    filters = sys.argv[1:]
    for d in days:
        if not filters or any(flt in d["id"] for flt in filters):
            render_day(d)

if __name__ == "__main__":
    main()
