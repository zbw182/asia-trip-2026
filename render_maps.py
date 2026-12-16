#!/usr/bin/env python3
"""
Asia Trip 2026 — Minimal Light-Mode Daily Photo & Route Map Card Generator.
"""
import json
import math
import io
import os
import sys
import re
from concurrent.futures import ThreadPoolExecutor
import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DAYS_JSON = os.path.join(BASE_DIR, "days.json")
OUT_DIR = os.path.join(BASE_DIR, "maps")
CACHE_DIR = os.path.join(BASE_DIR, ".tile_cache_light")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)

W, H = 1080, 1920
MAP_TOP = 180
MAP_H = 920
MAP_BOT = MAP_TOP + MAP_H

# Clean, high-contrast minimal light-theme palette
BG_COLOR = (252, 252, 253, 255)
INK_DARK = (15, 23, 42, 255)
INK_MUTED = (100, 116, 139, 255)
BORDER_LIGHT = (226, 232, 240, 255)

# (accent_color, soft_tint_bg)
PIN_COLORS = {
    "start":   ((2, 132, 199),   (240, 249, 255)),  # Crisp Sky Blue
    "food":    ((234, 88, 12),   (255, 247, 237)),  # Warm Terracotta/Orange
    "transit": ((217, 119, 6),   (255, 251, 235)),  # Amber
    "photo":   ((180, 130, 0),   (254, 252, 232)),  # Rich Gold
    "gimbal":  ((147, 51, 234),  (250, 245, 255)),  # Vivid Purple
    "work":    ((5, 150, 105),   (236, 253, 245)),  # Emerald (Daniel Work)
    "solo":    ((219, 39, 119),  (253, 242, 248)),  # Rose Pink (Michelle Solo)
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
    cache_path = os.path.join(CACHE_DIR, f"esri_light_{z}_{tx}_{ty}.png")
    if os.path.exists(cache_path):
        try:
            tile = Image.open(cache_path).convert("RGBA")
            if tile.size != (tile_px, tile_px):
                tile = tile.resize((tile_px, tile_px), Image.LANCZOS)
            return (tx, ty, tile)
        except Exception:
            pass

    headers = {"User-Agent": "Mozilla/5.0 (compatible; AsiaTripPlanner/1.0)"}
    base_url = f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{ty}/{tx}"
    ref_url = f"https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{ty}/{tx}"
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

def fetch_light_map(center_lat, center_lon, zoom, width, height):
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
    stitched = Image.new("RGBA", (canvas_w, canvas_h), (241, 245, 249, 255))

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
    cropped = ImageEnhance.Contrast(cropped).enhance(1.08)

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
    s = re.sub(r"\s*\([^\x00-\x7F]+\)", "", s)
    s = s.replace("★", "*").replace("→", "->").replace("é", "e")
    return s

def render_day(day):
    img = Image.new("RGBA", (W, H), BG_COLOR)
    c_lat, c_lon = day["center"]
    map_img, proj = fetch_light_map(c_lat, c_lon, day["zoom"], W, MAP_H)
    img.paste(map_img.convert("RGBA"), (0, MAP_TOP))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # Crisp route lines (white casing + clean colored stroke for maximum legibility on light map!)
    walk_color = (2, 132, 199, 245)      # Sky Blue
    transit_color = (217, 119, 6, 240)   # Amber
    solo_color = (219, 39, 119, 235)     # Rose Pink
    work_color = (5, 150, 105, 225)      # Emerald

    for seg in day["segments"]:
        pts = [proj(lat, lon) for lat, lon in seg["pts"]]
        who = seg.get("who", "together")
        # White halo casing under line
        if seg["type"] == "walk":
            draw_solid_polyline(odraw, pts, (255, 255, 255, 210), width=9)
        if who == "michelle":
            if seg["type"] == "walk":
                draw_solid_polyline(odraw, pts, solo_color, width=5)
            else:
                draw_dashed_polyline(odraw, pts, solo_color, width=5, dash=14, gap=10)
        elif who == "daniel":
            draw_solid_polyline(odraw, pts, work_color, width=4)
        else:
            if seg["type"] == "walk":
                draw_solid_polyline(odraw, pts, walk_color, width=5)
            else:
                draw_dashed_polyline(odraw, pts, transit_color, width=5, dash=14, gap=10)

    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    # Subtle optional dots on the map (small hollow gray-blue circles)
    for opt in day.get("optionals", []):
        ox, oy = proj(opt["lat"], opt["lon"])
        if 20 < ox < W - 20 and MAP_TOP + 20 < oy < MAP_BOT - 20:
            draw.ellipse([ox - 8, oy - 8, ox + 8, oy + 8], fill=(255, 255, 255, 245), outline=(100, 116, 139, 220), width=2)

    stops = day["stops"]
    f_pin = load_font("bold", 21)
    f_map_lbl = load_font("bold", 18)

    for s in stops:
        px, py = proj(s["lat"], s["lon"])
        col, tint = PIN_COLORS[s["kind"]]
        r = 21 if s["kind"] in ("photo", "gimbal") else 18

        if s["kind"] in ("photo", "gimbal"):
            draw.ellipse([px - r - 6, py - r - 6, px + r + 6, py + r + 6], outline=(*col, 170), width=3)

        draw.ellipse([px - r, py - r, px + r, py + r], fill=(*col, 255), outline=(255, 255, 255, 255), width=3)
        num_txt = str(s["num"])
        bbox = draw.textbbox((0, 0), num_txt, font=f_pin)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((px - tw / 2, py - th / 2 - 3), num_txt, font=f_pin, fill=(255, 255, 255, 255))

        lx, ly = px + s.get("dx", 24), py + s.get("dy", -42)
        prefix = "CAM · " if s["kind"] == "photo" else ("RS4 30m · " if s["kind"] == "gimbal" else "")
        full_lbl = sanitize_ascii(prefix + s["label"])
        lb = draw.textbbox((0, 0), full_lbl, font=f_map_lbl)
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        pad_x, pad_y = 11, 6
        lx = max(16, min(W - lw - pad_x * 2 - 16, lx))
        ly = max(MAP_TOP + 14, min(MAP_BOT - lh - pad_y * 2 - 14, ly))

        pill_bg = (255, 255, 255, 245) if s["kind"] not in ("photo", "gimbal") else (*tint, 252)
        border_w = 2 if s["kind"] in ("photo", "gimbal") else 1
        draw_rounded_rect(draw, [lx, ly, lx + lw + pad_x * 2, ly + lh + pad_y * 2], 10, fill=pill_bg, outline=(*col, 220), width=border_w)
        draw.text((lx + pad_x, ly + pad_y - 2), full_lbl, font=f_map_lbl, fill=(*col, 255) if s["kind"] in ("photo", "gimbal") else INK_DARK)

    # --- HEADER ---
    draw.rectangle([0, 0, W, MAP_TOP], fill=BG_COLOR)
    f_h1 = load_font("bold", 42)
    f_h2 = load_font("med", 21)
    f_pill = load_font("mono", 16)

    draw.text((38, 22), sanitize_ascii(day["city_tag"]), font=f_h1, fill=INK_DARK)
    draw.text((38, 76), sanitize_ascii(day["date_label"]), font=f_h2, fill=INK_MUTED)

    photo_count = sum(1 for s in stops if s["kind"] == "photo")
    if day.get("workday"):
        badges = [
            (f"SUNSET {day['sunset']}", (161, 98, 7), (254, 252, 232)),
            (f"RS4 · {day['gimbal_time']}", (147, 51, 234), (250, 245, 255)),
            ("SPLIT: WORK + SOLO", (219, 39, 119), (253, 242, 248)),
        ]
    else:
        badges = [
            (f"SUNSET {day['sunset']}", (161, 98, 7), (254, 252, 232)),
            (f"RS4 MINI · {day['gimbal_time']}", (147, 51, 234), (250, 245, 255)),
            (f"{photo_count} PHOTO SPOT{'S' if photo_count != 1 else ''}", (2, 132, 199), (240, 249, 255)),
        ]
    bx, by = 38, 118
    for txt, col, bg in badges:
        tb = draw.textbbox((0, 0), txt, font=f_pill)
        tw = tb[2] - tb[0]
        draw_rounded_rect(draw, [bx, by, bx + tw + 24, by + 34], 17, fill=(*bg, 255), outline=(*col, 150), width=1)
        draw.text((bx + 12, by + 8), txt, font=f_pill, fill=(*col, 255))
        bx += tw + 34

    draw.line([(0, MAP_TOP), (W, MAP_TOP)], fill=BORDER_LIGHT, width=2)
    draw.line([(0, MAP_BOT), (W, MAP_BOT)], fill=BORDER_LIGHT, width=2)

    # --- RS4 MINI GIMBAL CARD ---
    g_top = MAP_BOT + 16
    g_bot = g_top + 114
    draw_rounded_rect(draw, [32, g_top, W - 32, g_bot], 16, fill=(250, 245, 255, 255), outline=(192, 132, 252, 255), width=2)
    f_gt = load_font("bold", 21)
    f_med = load_font("med", 19)
    f_gb = load_font("reg", 18)
    draw.text((52, g_top + 13), f"DJI RS4 MINI · 30-MIN CINEMATIC WINDOW ({day['gimbal_time']})", font=f_gt, fill=(126, 34, 206, 255))
    draw.text((52, g_top + 46), sanitize_ascii(day["gimbal_loc"]), font=f_med, fill=INK_DARK)
    draw.text((52, g_top + 76), sanitize_ascii(day["gimbal_tip"]), font=f_gb, fill=(71, 85, 105, 255))

    # --- TIMELINE LIST ---
    opt_h = 84 if day.get("optionals") else 0
    list_top = g_bot + 16
    avail_h = (H - 64 - opt_h) - list_top
    row_h = min(94, avail_h // max(len(stops), 1))
    f_time = load_font("mono", 18)
    f_title = load_font("bold", 22)
    f_tip = load_font("reg", 18)
    f_tag = load_font("mono", 14)

    for idx, s in enumerate(stops):
        ry = list_top + idx * row_h
        col, tint = PIN_COLORS[s["kind"]]
        box_h = min(row_h - 8, 78)
        bg_fill = (*tint, 255) if s["kind"] in ("photo", "gimbal", "solo", "work") else (255, 255, 255, 255)
        border_col = (*col, 130) if s["kind"] in ("photo", "gimbal", "solo", "work") else BORDER_LIGHT
        draw_rounded_rect(draw, [32, ry, W - 32, ry + box_h], 12, fill=bg_fill, outline=border_col, width=1)

        cx, cy = 62, ry + box_h // 2
        draw.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], fill=(*col, 255))
        nt = str(s["num"])
        nb = draw.textbbox((0, 0), nt, font=f_time)
        draw.text((cx - (nb[2] - nb[0]) / 2, cy - (nb[3] - nb[1]) / 2 - 2), nt, font=f_time, fill=(255, 255, 255, 255))

        draw.text((92, ry + box_h // 2 - 9), s["time"], font=f_time, fill=INK_MUTED)

        tx = 196
        title_txt = sanitize_ascii(s["title"])
        draw.text((tx, ry + 10), title_txt, font=f_title, fill=INK_DARK)
        ttb = draw.textbbox((0, 0), title_txt, font=f_title)
        tag_x = tx + (ttb[2] - ttb[0]) + 12
        tagb = draw.textbbox((0, 0), s["tag"], font=f_tag)
        tag_w = tagb[2] - tagb[0]
        if tag_x + tag_w + 18 < W - 40:
            draw_rounded_rect(draw, [tag_x, ry + 12, tag_x + tag_w + 14, ry + 32], 7, fill=(255, 255, 255, 255), outline=(*col, 170), width=1)
            draw.text((tag_x + 7, ry + 15), s["tag"], font=f_tag, fill=(*col, 255))

        draw.text((tx, ry + 41), sanitize_ascii(s["tip"]), font=f_tip, fill=INK_MUTED)

    # --- OPTIONAL STRIP ---
    if day.get("optionals"):
        oy = H - 64 - opt_h + 6
        draw_rounded_rect(draw, [32, oy, W - 32, oy + 68], 12, fill=(248, 250, 252, 255), outline=BORDER_LIGHT, width=1)
        opts_summary = "  |  ".join(sanitize_ascii(f"{o['title']} ({o['near'].split('·')[-1].strip()})") for o in day["optionals"])
        draw.text((48, oy + 10), "OPTIONAL (IF EXTRA TIME):", font=load_font("mono", 15), fill=INK_MUTED)
        draw.text((48, oy + 35), opts_summary[:95], font=load_font("med", 17), fill=INK_DARK)

    # --- FOOTER LEGEND ---
    fy = H - 52
    draw.line([(32, fy - 10), (W - 32, fy - 10)], fill=BORDER_LIGHT, width=2)
    f_leg = load_font("med", 17)

    draw.line([(40, fy + 14), (76, fy + 14)], fill=(2, 132, 199, 255), width=5)
    draw.text((84, fy + 4), "Walk", font=f_leg, fill=INK_DARK)

    draw_dashed_polyline(draw, [(154, fy + 14), (194, fy + 14)], (217, 119, 6, 255), width=5, dash=10, gap=6)
    draw.text((202, fy + 4), "Transit", font=f_leg, fill=INK_DARK)

    draw.ellipse([292, fy + 6, 308, fy + 22], fill=(180, 130, 0, 255))
    draw.text((316, fy + 4), "Photo", font=f_leg, fill=(161, 98, 7, 255))

    draw.ellipse([392, fy + 6, 408, fy + 22], fill=(147, 51, 234, 255))
    draw.text((416, fy + 4), "RS4 30m", font=f_leg, fill=(147, 51, 234, 255))

    draw.ellipse([512, fy + 6, 528, fy + 22], fill=(219, 39, 119, 255))
    draw.text((536, fy + 4), "Michelle", font=f_leg, fill=(219, 39, 119, 255))

    draw.ellipse([630, fy + 6, 646, fy + 22], fill=(234, 88, 12, 255))
    draw.text((654, fy + 4), "Food", font=f_leg, fill=(234, 88, 12, 255))

    draw.text((W - 195, fy + 6), "ASIA TRIP 2026", font=load_font("mono", 16), fill=INK_MUTED)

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
