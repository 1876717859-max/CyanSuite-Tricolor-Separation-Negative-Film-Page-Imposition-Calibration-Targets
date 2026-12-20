#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
出片工具.pyw —— 蓝晒分离叠印：引擎 + 界面，一个文件

双击 = 打开图形界面（推荐）。
命令行（把照片拖到 出片工具.bat 上也是走这里）：
    python 出片工具.pyw split 照片.jpg
    python 出片工具.pyw split a.jpg --extra b.jpg c.jpg d.jpg --plan G,G,G,G
    python 出片工具.pyw split 照片.jpg --plan C,M,Y,P
    python 出片工具.pyw template --plan C,M,Y,T --out 模板.pdf
    python 出片工具.pyw config / lut / preset ...

四格计划：C 青 · M 品红 · Y 黄 · G 全通道黑白 · T 时间条 · D 密度+锐度 · P 试印靶 · B 留白
"""

import sys

eng = sys.modules[__name__]      # 让界面代码用 eng.XXX 调到本文件的引擎部分


import argparse
import csv
import json
import math
import os
import sys
from dataclasses import dataclass
from typing import Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_NAME = "设置.json"
PRESET_DIR = os.path.join(HERE, "曲线预设")
MM2PT = 72.0 / 25.4

PAPERS = {
    "A0": (841.0, 1189.0), "A1": (594.0, 841.0), "A2": (420.0, 594.0),
    "A3": (297.0, 420.0), "A4": (210.0, 297.0), "A5": (148.0, 210.0),
    "A6": (105.0, 148.0),
    "B0": (1000.0, 1414.0), "B1": (707.0, 1000.0), "B2": (500.0, 707.0),
    "B3": (353.0, 500.0), "B4": (250.0, 353.0), "B5": (176.0, 250.0),
    "B6": (125.0, 176.0),
    "C0": (917.0, 1297.0), "C1": (648.0, 917.0), "C2": (458.0, 648.0),
    "C3": (324.0, 458.0), "C4": (229.0, 324.0), "C5": (162.0, 229.0),
    "C6": (114.0, 162.0),
    "LETTER": (215.9, 279.4), "A3+": (329.0, 483.0),
}

PANEL_MODES = ("gray", "times", "density", "test", "blank")
MODE_TITLE = {"gray": "全通道黑白图像", "times": "曝光时间测试条",
              "density": "密度阶梯", "test": "试印靶", "blank": "空白留白"}

DEFAULT_CFG = {
    "纸张": "A3", "列": 2, "行": 2,
    "版面宽": 135.0, "版面高": 195.0,
    "图像宽": 125.0, "图像高": 176.0,
    "出血宽": None, "出血高": None,
    "第4格": "gray", "计划": "tri", "背景": "white", "出血底": "black",
    "曲线预设": None,
    "曲线": {"C": "lut_c.json", "M": "lut_m.json", "Y": "lut_y.json",
             "MONO": "lut_mono.json"},
}

PAGE_W, PAGE_H = 297.0, 420.0
PANEL_W, PANEL_H = 135.0, 195.0
IMG_W, IMG_H = 125.0, 176.0
COLS, ROWS = 2, 2
MARGIN_X = 13.5
BAND_Y = 15.0
SX = 5.0
SY = 9.5
KX = KY = KH = KW = KB = KS = 1.0
BAND_DARK = True
CFG = dict(DEFAULT_CFG)


def is_dark(letter):
    """这一格是不是黑底白标（有图的格 + 留白格）"""
    return BAND_DARK and letter in "CMYGB"

CH_NAMES = ("CYAN", "MAGENTA", "YELLOW")
CH_LETTER = ("C", "M", "Y")
CH_OF = {"C": 0, "M": 1, "Y": 2}


# ---------------------------------------------------------------- 配置
def parse_size(v, name="尺寸"):
    if isinstance(v, (list, tuple)) and len(v) == 2:
        return float(v[0]), float(v[1])
    if v is None:
        raise ValueError("%s 没填" % name)
    s = str(v).lower().replace("*", "x").replace("×", "x").replace(" ", "")
    parts = s.split("x")
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass
    raise ValueError("%s 格式不对：%r（应形如 135x195）" % (name, v))


def apply_config(cfg):
    global PAGE_W, PAGE_H, PANEL_W, PANEL_H, IMG_W, IMG_H, COLS, ROWS
    global MARGIN_X, BAND_Y, SX, SY, KX, KY, KH, KW, KB, KS, CFG, BAND_DARK

    paper = cfg.get("纸张", "A3")
    if isinstance(paper, str) and paper.strip().upper() in PAPERS:
        pw, ph = PAPERS[paper.strip().upper()]
    else:
        pw, ph = parse_size(paper, "纸张")

    IMG_W, IMG_H = parse_size((cfg.get("图像宽", 125.0), cfg.get("图像高", 176.0)), "图像")
    COLS, ROWS = int(cfg.get("列", 2)), int(cfg.get("行", 2))
    PAGE_W, PAGE_H = pw, ph

    bx, by = cfg.get("出血宽"), cfg.get("出血高")
    if bx is not None and by is not None and float(bx) >= 0 and float(by) >= 0:
        SX, SY = float(bx), float(by)
        PANEL_W, PANEL_H = IMG_W + 2 * SX, IMG_H + 2 * SY
    else:
        PANEL_W, PANEL_H = parse_size((cfg.get("版面宽", 135.0), cfg.get("版面高", 195.0)), "版面")
        SX, SY = (PANEL_W - IMG_W) / 2.0, (PANEL_H - IMG_H) / 2.0

    if COLS < 1 or ROWS < 1:
        raise ValueError("行列数必须 ≥ 1")
    if COLS * PANEL_W >= PAGE_W:
        raise ValueError("排版放不下：%d 列 × %gmm = %gmm，超过纸宽 %gmm"
                         % (COLS, PANEL_W, COLS * PANEL_W, PAGE_W))
    if ROWS * PANEL_H >= PAGE_H:
        raise ValueError("排版放不下：%d 行 × %gmm = %gmm，超过纸高 %gmm"
                         % (ROWS, PANEL_H, ROWS * PANEL_H, PAGE_H))

    MARGIN_X = (PAGE_W - COLS * PANEL_W) / 2.0
    BAND_Y = (PAGE_H - ROWS * PANEL_H) / 2.0

    if MARGIN_X < 4.0:
        raise ValueError("左右留白只有 %.1fmm，至少要 4mm：把版面改窄或减少列数" % MARGIN_X)
    if BAND_Y < 8.0:
        raise ValueError("上下留白只有 %.1fmm，至少要 8mm（要放标题）：改小版面或减少行数" % BAND_Y)
    if SX < 3.0:
        raise ValueError("左右出血只有 %.1fmm，至少要 3mm：加出血或把图像改窄" % SX)
    if SY < 5.0:
        raise ValueError("上下出血只有 %.1fmm，至少要 5mm：加出血或把图像改矮" % SY)

    KX, KY = SX / 5.0, SY / 9.5
    KH, KW = IMG_H / 176.0, IMG_W / 125.0
    KB = BAND_Y / 15.0
    KS = min(KX, KY)
    BAND_DARK = str(cfg.get("出血底", "black")).lower() in ("black", "黑", "1", "true")
    CFG = dict(cfg)
    CFG["纸张"] = paper
    return CFG


def load_config(path=None):
    path = path or os.path.join(HERE, CFG_NAME)
    cfg = dict(DEFAULT_CFG)
    cfg["曲线"] = dict(DEFAULT_CFG["曲线"])
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                user = json.load(f)
            for k, v in user.items():
                if str(k).startswith("_"):
                    continue
                if k == "曲线" and isinstance(v, dict):
                    cfg["曲线"].update(v)
                else:
                    cfg[k] = v
        except Exception as e:
            sys.exit("读取 %s 失败：%s" % (path, e))
    return cfg


def paper_label():
    p = CFG.get("纸张", "A3")
    if isinstance(p, (list, tuple)):
        return "%gx%g mm" % (float(p[0]), float(p[1]))
    return str(p)


def _paper_save(p):
    if isinstance(p, (list, tuple)):
        for k, v in PAPERS.items():
            if abs(v[0] - float(p[0])) < 0.05 and abs(v[1] - float(p[1])) < 0.05:
                return k
        return [float(p[0]), float(p[1])]
    return p


def save_config(cfg, path=None):
    path = path or os.path.join(HERE, CFG_NAME)
    out = {
        "_说明": "单位 mm。纸张可写 A3/A4/A3+/A2/LETTER 或 297x420。"
                 "出血宽/高填数字时，版面会自动由 图像+2×出血 推出。"
                 "计划：tri / multi / 自定义 C,M,Y,P。",
        "纸张": _paper_save(cfg.get("纸张", "A3")), "列": cfg.get("列", 2), "行": cfg.get("行", 2),
        "版面宽": cfg.get("版面宽", 135.0), "版面高": cfg.get("版面高", 195.0),
        "图像宽": cfg.get("图像宽", 125.0), "图像高": cfg.get("图像高", 176.0),
        "出血宽": cfg.get("出血宽"), "出血高": cfg.get("出血高"),
        "第4格": cfg.get("第4格", "gray"), "计划": cfg.get("计划", "tri"),
        "背景": cfg.get("背景", "white"),
        "曲线预设": cfg.get("曲线预设"), "曲线": cfg.get("曲线", DEFAULT_CFG["曲线"]),
        "输出目录": cfg.get("输出目录"),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------- 曲线
def preset_path(name):
    return os.path.join(PRESET_DIR, "%s.json" % name)


def list_presets():
    if not os.path.isdir(PRESET_DIR):
        return []
    return sorted(os.path.splitext(f)[0] for f in os.listdir(PRESET_DIR)
                  if f.lower().endswith(".json"))


def load_preset(name):
    p = preset_path(name)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for k in ("C", "M", "Y", "MONO"):
        v = data.get(k)
        if isinstance(v, list) and len(v) == 256:
            out[k] = [int(round(x)) & 0xFF for x in v]
    return out or None


def save_preset(name, luts):
    os.makedirs(PRESET_DIR, exist_ok=True)
    data = {"_说明": "256 个 0-255 输出灰阶，对应输入 0..255", "名称": name}
    for k in ("C", "M", "Y", "MONO"):
        data[k] = [int(round(v)) & 0xFF for v in luts[k]] if luts.get(k) else list(range(256))
    with open(preset_path(name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return preset_path(name)


def lut_file_path(name):
    return name if os.path.isabs(name) else os.path.join(HERE, name)


def load_lut(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return [int(round(v)) & 0xFF for v in data["lut"]]


LUT_OVERRIDE = {}


def set_lut_override(key, lut):
    """界面里手画的曲线：优先于预设和文件"""
    if lut is None:
        LUT_OVERRIDE.pop(key, None)
    else:
        LUT_OVERRIDE[key] = [int(round(v)) & 0xFF for v in lut]


def active_lut(key, cfg=None):
    cfg = CFG if cfg is None else cfg
    if LUT_OVERRIDE.get(key):
        return LUT_OVERRIDE[key]
    pname = cfg.get("曲线预设")
    if pname:
        pre = load_preset(pname)
        if pre and pre.get(key):
            return pre[key]
    path = (cfg.get("曲线") or {}).get(key)
    if path:
        p = lut_file_path(path)
        if os.path.exists(p):
            return load_lut(p)
    return None


def clear_overrides():
    LUT_OVERRIDE.clear()


def curve_summary(cfg=None):
    cfg = CFG if cfg is None else cfg
    return {k: ("线性" if active_lut(k, cfg) is None else "已加载")
            for k in ("C", "M", "Y", "MONO")}


# ---------------------------------------------------------------- 图元
@dataclass
class Prim:
    kind: str
    pts: Tuple = ()
    width: float = 0.0
    gray: float = 0.0
    text: str = ""
    size: float = 0.0
    bold: bool = False
    dash: float = 0.0


def L(x1, y1, x2, y2, w=0.2, g=0.0, dash=0.0):
    return Prim("line", (x1, y1, x2, y2), w, g, dash=dash)


def R(x, y, w, h, g=0.0, stroke=None, sw=0.2, dash=0.0):
    p = Prim("rect", (x, y, w, h), (sw if stroke is not None else 0.0),
             (g if stroke is None else stroke), dash=dash)
    p.fill = None if stroke is not None else g
    return p


def T(x, y, s, size=2.4, g=0.0, bold=False):
    return Prim("text", (x, y), 0.0, g, text=s, size=size, bold=bold)


def ring(cx, cy, r, n=28, w=0.2, g=0.0):
    return [L(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n),
              cx + r * math.cos(2 * math.pi * (i + 1) / n),
              cy + r * math.sin(2 * math.pi * (i + 1) / n), w, g)
            for i in range(n)]


def reg_cross(cx, cy, arm=None, r=None):
    arm = 2.4 * KS if arm is None else arm
    r = 1.5 * KS if r is None else r
    return ([L(cx - arm, cy, cx + arm, cy, 0.25), L(cx, cy - arm, cx, cy + arm, 0.25)]
            + ring(cx, cy, r, w=0.22))


def panel_origin(idx):
    return (MARGIN_X + (idx % COLS) * PANEL_W, BAND_Y + (idx // COLS) * PANEL_H)


def image_rect(idx):
    x, y = panel_origin(idx)
    return (x + SX, y + SY)


def panel_base(dx, dy, dark=False):
    """裁切虚线 + 图像框 + 四角定位十字（十字整只在出血带里，不压图、不贴边）"""
    g = 1.0 if dark else 0.0
    P = [R(dx + 0.14, dy + 0.14, PANEL_W - 0.28, PANEL_H - 0.28,
           stroke=(0.95 if dark else 0.45), sw=0.24, dash=4.0),
         R(dx + SX, dy + SY, IMG_W, IMG_H, stroke=(0.85 if dark else 0.32), sw=0.14)]
    ox, oy = min(2.3, SX * 0.50), min(2.3, SY * 0.40)
    arm = 1.45
    for cx, cy in ((dx + SX - ox, dy + SY - oy),
                   (dx + PANEL_W - SX + ox, dy + SY - oy),
                   (dx + SX - ox, dy + PANEL_H - SY + oy),
                   (dx + PANEL_W - SX + ox, dy + PANEL_H - SY + oy)):
        P += [L(cx - arm, cy, cx + arm, cy, 0.20, g),
              L(cx, cy - arm, cx, cy + arm, 0.20, g)]
        P += ring(cx, cy, 0.85, n=20, w=0.18, g=g)
    return P


def panel_letter(dx, dy, letter, dark=False, i=0, ladder=True):
    """上出血区：通道缩写 + 一条连续密度色阶；四格按 26mm 递进，完全错开不重叠"""
    g = 1.0 if dark else 0.0
    g2 = 0.66 if dark else 0.42
    x = dx + SX + i * 26.0
    y = dy + SY - 2.7
    P = [T(x, y, letter, 5.9 * KX, g, bold=True)]
    if ladder:
        lx = x + 4.4 * KX + 2.4
        hh = 3.0
        lw = 13.0
        n = 30
        for k in range(n):
            v = 1.0 - (k / (n - 1.0)) * 0.88
            P.append(R(lx + k * lw / n, y - hh, lw / n + 0.06, hh,
                       v if dark else 1.0 - v + 0.1))
        P.append(R(lx, y - hh, lw, hh, stroke=(0.9 if dark else 0.35), sw=0.1))
        P.append(T(lx, y + 1.15 * KY, "0 - 100", 1.15 * KX, g2))
    return P


def panel_caption(dx, dy, l1, l2, l3=None, dark=False, i=0, size_txt=""):
    """下出血区：左边按 26mm 错开写通道全称 + 次序，最右边写尺寸（四格对齐）"""
    by = dy + SY + IMG_H
    g1 = 1.0 if dark else 0.0
    g2 = 0.82 if dark else 0.42
    x = dx + SX + i * 26.0
    P = [T(x, by + 4.7 * KY, l1, 2.1 * KY, g1, bold=True),
         T(x, by + 7.2 * KY, l2, 1.8 * KY, g2)]
    if size_txt:
        w = len(size_txt) * 1.75 * KY * 0.56
        P.append(T(dx + PANEL_W - 6.0 - w, by + 5.9 * KY, size_txt, 1.75 * KY, g2))
    return P


# ---------------------------------------------------------------- 第4格内容
def mono_placeholder(dx, dy, g=0.2):
    x, y = dx + SX + 8.0, dy + SY + 68.0 * KH
    return [T(x, y, "FULL-CHANNEL MONO IMAGE", 3.6 * KS, g),
            T(x, y + 9.0 * KS, "GRAYSCALE OF THE SAME PHOTO", 2.4 * KS, min(1.0, g + 0.2)),
            T(x, y + 14.5 * KS, "ONE EXPOSURE - CUT OUT AND EXPOSE ALONE", 2.2 * KS,
              min(1.0, g + 0.3)),
            T(x, y + 20.0 * KS, "DO NOT STACK IT ONTO THE 3-COLOUR PRINT", 2.2 * KS,
              min(1.0, g + 0.3))]


def grad_strip(x, y, w, h, segs=200, g0=1.0, g1=0.0,
               ticks=(0, 25, 50, 75, 100)):
    """完全连续的灰度渐变条（200 段，看不出阶梯）"""
    P = []
    for i in range(segs):
        d = i / (segs - 1.0)
        P.append(R(x + i * w / segs, y, w / segs + 0.08, h, g0 + (g1 - g0) * d))
    P.append(R(x, y, w, h, stroke=0.55, sw=0.14))
    for t in ticks:
        tx = x + w * t / 100.0
        P.append(L(tx, y + h, tx, y + h + 1.4 * KH, 0.16, 0.5))
        dx_t = 0.0
        if t == 0:
            dx_t = 0.0
        elif t == 100:
            dx_t = 4.2 * KX
        else:
            dx_t = 1.6 * KX
        P.append(T(tx - dx_t, y + h + 3.4 * KH, str(t), 1.2 * KH, 0.4))
    return P
def conc_group(cx, cy, s, n, w=None):
    """同心圆锐度靶：环间距 s，共 n 环"""
    w = max(0.09, s * 0.45) if w is None else w
    P = []
    for i in range(n):
        r = s * (i + 1)
        P += ring(cx, cy, r, n=max(18, min(44, int(2 * math.pi * r))), w=w)
    return P


def conc_taper(cx, cy, rmax, s_max=0.85, s_min=0.10, power=2.0):
    """一个同心圆靶：最外 0.85mm，往里按二次曲线越来越密，最内 0.10mm"""
    n = 10
    ss = []
    while n < 260:
        ss = [s_min + (s_max - s_min) * (1.0 - i / float(n)) ** power
              for i in range(n)]
        if sum(ss) >= rmax:
            break
        n += 1
    total = sum(ss)
    if total > rmax and total > 0:
        k = rmax / total
        ss = [x * k for x in ss]
    P, r = [], 0.0
    for sp in ss:
        r += sp
        seg = max(20, min(30, int(2 * math.pi * r / max(sp, 0.12))))
        P += ring(cx, cy, r, n=seg, w=max(0.07, min(0.30, sp * 0.40)))
    return P
def font_ramp(x, y, w, h, g=0.0, sizes=None):
    """字号阶梯：同一句字从大到小排，右边标实际毫米"""
    if sizes is None:
        sizes = (4.4, 3.8, 3.2, 2.7, 2.3, 1.9, 1.6, 1.3, 1.0, 0.8)
    txt = "ABCDEFGHIJ 0123456789"
    adv = [max(s * 1.62, 1.6) for s in sizes]
    total = sum(adv)
    k = min(1.0, h / total) if total > 0 else 1.0
    cy = y + (h - total * k) / 2.0
    P = []
    for s0, a in zip(sizes, adv):
        sz = s0 * KH * k
        P.append(T(x, cy + sz, txt, sz, g))
        tw = len(txt) * sz * 0.52
        if x + tw + 1.5 < x + w:
            P.append(T(x + tw + 1.5, cy + sz, "%.1f mm" % s0,
                       max(0.62, sz * 0.6), 0.45 if g < 0.5 else 0.75))
        cy += a * k
    return P
def conc_target(x, y, w, h, groups=3):
    """一排同心圆靶，从大到小（越细越难分辨）"""
    P = []
    gw = w / groups
    specs = ((0.85, 6), (0.55, 7), (0.36, 5))
    for g in range(groups):
        s_, n_ = specs[g % len(specs)]
        cx = x + gw * g + gw / 2.0
        cy = y + h / 2.0
        rmax = s_ * n_
        scale = min(1.0, (h / 2.0 - 0.6) / rmax, (gw / 2.0 - 1.0) / rmax)
        P += conc_group(cx, cy, s_ * scale, n_)
    return P


def tgt_times(dx, dy):
    """曝光时间测试条：6 条 x 10 列，格子全部留白，自己涂布/遮挡/写时间"""
    P = [T(dx + SX + 1.0, dy + SY + 3.6 * KH,
           "EXPOSURE TIME TEST  -  all cells blank: coat, cover all but one column, write seconds below",
           1.75 * KH, bold=True)]
    top = dy + SY + 6.2 * KH
    avail = IMG_H - 9.4 * KH
    n = 6
    gap = 2.4 * KH
    strip_h = (avail - (n - 1) * gap) / n
    up_h = strip_h * 0.60
    lo_h = strip_h - up_h
    cell_w = (IMG_W - 7.0) / 10.0
    x0 = dx + SX + 3.5
    for s in range(n):
        y = top + s * (strip_h + gap)
        P.append(T(x0 - 2.0, y + up_h * 0.62, "S%d" % (s + 1), 1.3 * KH, 0.5))
        for c in range(10):
            x = x0 + c * cell_w
            # 上格：纯白，只有细框，留着涂布曝光
            P.append(R(x, y, cell_w, up_h, stroke=0.55, sw=0.16))
            P.append(T(x + 0.7, y + 2.4 * KH, str(c + 1), 1.3 * KH, 0.55))
            # 下格：写秒数的空栏
            P.append(R(x, y + up_h, cell_w, lo_h, stroke=0.4, sw=0.11, dash=0.7 * KH))
            P.append(T(x + 0.7, y + up_h + lo_h - 1.1 * KH, "____ s", 1.2 * KH, 0.62))
    P.append(T(x0 - 2.0, dy + SY + IMG_H - 1.0 * KH,
               "same lamp distance, same coating thickness, one column per exposure",
               1.45 * KH, 0.45))
    return P


def tgt_density(dx, dy):
    """密度 + 锐度测试页：楔子 / 连续渐变 / 同心圆 / 涂层 / 字号，排满整格"""
    x0 = dx + SX + 3.0
    W = IMG_W - 6.0
    o = dy + SY

    def Y(v):
        return o + v * KH

    P = [T(x0, Y(4.6), "DENSITY  &  SHARPNESS  -  CALIBRATION TARGET", 2.7 * KH, bold=True)]
    P.append(L(x0, Y(6.4), x0 + W, Y(6.4), 0.12, 0.45))

    # A ---- 21 阶细楔
    n = 21
    step = W / n
    P.append(T(x0, Y(9.4), "A   21-STEP FINE WEDGE    5% per step", 1.55 * KH, 0.3))
    y, h = Y(10.8), 28.0 * KH
    for i in range(n):
        d = i / (n - 1.0)
        P.append(R(x0 + i * step, y, step, h, 1.0 - d))
        if i:
            P.append(L(x0 + i * step, y, x0 + i * step, y + h, 0.07, 0.0))
    P.append(R(x0, y, W, h, stroke=0.55, sw=0.16))
    for i in range(0, n, 2):
        tx = x0 + i * step
        P.append(L(tx, y + h, tx, y + h + 1.2 * KH, 0.16, 0.5))
        P.append(T(tx + 0.3, Y(41.2), str(i * 5), 1.2 * KH, 0.35))
    P.append(T(x0 + W * 0.52, Y(41.2), "0 = prints deepest blue     100 = paper stays white",
               1.3 * KH, 0.5))

    # B ---- 完全连续渐变
    P.append(T(x0, Y(45.4), "B   CONTINUOUS  RAMP  (200 steps, no banding)", 1.55 * KH, 0.3))
    P += grad_strip(x0, Y(46.8), W, 13.0 * KH)

    # C ---- 11 阶粗楔
    P.append(T(x0, Y(66.4), "C   COARSE 11-STEP WEDGE   10% per step", 1.55 * KH, 0.3))
    y2, h2 = Y(67.8), 10.0 * KH
    step2 = W / 11
    for i in range(11):
        d = i / 10.0
        P.append(R(x0 + i * step2, y2, step2, h2, 1.0 - d))
        if i:
            P.append(L(x0 + i * step2, y2, x0 + i * step2, y2 + h2, 0.07, 0.0))
    P.append(R(x0, y2, W, h2, stroke=0.55, sw=0.16))
    for i in range(11):
        P.append(T(x0 + i * step2 + 0.6, Y(80.6), str(i * 10), 1.2 * KH, 0.35))

    # D ---- 同心圆（外稀内密）+ F 字号
    P.append(T(x0, Y(84.6), "D   SHARPNESS  -  rings tighten inward", 1.55 * KH, 0.3))
    P.append(T(x0 + W * 0.46, Y(84.6), "F   TYPE  SIZE  -  how small can it read?",
               1.55 * KH, 0.3))
    P.append(L(x0 + W * 0.44, Y(86.0), x0 + W * 0.44, Y(140.0), 0.12, 0.5))
    P += conc_taper(x0 + W * 0.22, Y(111.0), 24.0)
    P.append(T(x0 + 2.0, Y(137.6), "outer 0.85 mm  ->  inner 0.10 mm", 1.25 * KH, 0.5))
    P.append(T(x0 + 2.0, Y(140.2), "finest separate ring = your limit", 1.25 * KH, 0.55))
    P += font_ramp(x0 + W * 0.47, Y(87.0), W * 0.51, 50.0 * KH, 0.0)

    P.append(T(x0, Y(144.0), "E   COATING  CHECK  -  streaks here = uneven brushing",
               1.55 * KH, 0.3))
    P.append(R(x0, Y(145.6), W, 13.0 * KH, 0.45))
    P.append(R(x0, Y(145.6), W, 13.0 * KH, stroke=0.55, sw=0.16))
    P.append(T(x0, Y(162.0), "expose this sheet alone first, then compare with the real print",
               1.4 * KH, 0.5))
    return P
def tgt_proof(dx, dy):
    """试印靶 v3：密度、分辨率、套准、字号、实心块、渐变、对位角标"""
    x0 = dx + SX + 3.0
    W = IMG_W - 6.0
    o = dy + SY

    def Y(v):
        return o + v * KH

    P = [T(x0, Y(4.6), "TEST TARGET  -  PROOF & CALIBRATION", 2.6 * KH, bold=True)]
    P.append(L(x0, Y(6.4), x0 + W, Y(6.4), 0.12, 0.45))

    n = 21
    step = W / n
    P.append(T(x0, Y(9.2), "A   21-STEP FINE WEDGE    5% per step", 1.5 * KH, 0.3))
    y, h = Y(10.6), 19.0 * KH
    for i in range(n):
        d = i / (n - 1.0)
        P.append(R(x0 + i * step, y, step, h, 1.0 - d))
        if i:
            P.append(L(x0 + i * step, y, x0 + i * step, y + h, 0.07, 0.0))
    P.append(R(x0, y, W, h, stroke=0.55, sw=0.16))
    for i in range(0, n, 2):
        P.append(T(x0 + i * step + 0.3, Y(32.4), str(i * 5), 1.2 * KH, 0.35))

    P.append(T(x0, Y(36.4),
               "B   RESOLUTION   0.10 / 0.12 / 0.15 / 0.18 / 0.25 / 0.35 / 0.5 / 0.7 / 1.0 mm",
               1.5 * KH, 0.3))
    bw = (W - 4.0) / 3.0
    pitches = (0.10, 0.12, 0.15, 0.18, 0.25, 0.35, 0.5, 0.7, 1.0)
    for bi, (kind, label) in enumerate((("h", "H - HORIZONTAL LINES"),
                                        ("v", "V - VERTICAL LINES"),
                                        ("d", "D - OBLIQUE LINES"))):
        bx = x0 + bi * (bw + 2.0)
        P.append(T(bx, Y(39.4), label, 1.3 * KH, 0.4))
        for pi, pitch in enumerate(pitches):
            gy = Y(40.6 + pi * 3.0)
            P.append(R(bx, gy, bw, 2.6 * KH, stroke=0.12, sw=0.07))
            if kind == "h":
                for b in range(min(6, max(1, int(2.4 * KH / (pitch * 2))))):
                    P.append(R(bx + 0.7, gy + 0.2 + b * pitch * 2, bw - 3.4, pitch, 0.0))
            elif kind == "v":
                for b in range(min(26, max(1, int((bw - 3.4) / (pitch * 2))))):
                    P.append(R(bx + 0.7 + b * pitch * 2, gy + 0.2, pitch, 2.2 * KH, 0.0))
            else:
                for b in range(max(1, int((bw - 1.4) / (pitch * 2.83)))):
                    x1 = bx + 0.8 + b * pitch * 2.83
                    P.append(L(x1, gy + 0.15, x1 + 2.15 * KH, gy + 2.45 * KH,
                               w=pitch, g=0.0))
            P.append(T(bx + bw - 3.3, gy + 1.7 * KH, "%.2f" % pitch, 1.0 * KH, 0.55))

    P.append(T(x0, Y(73.0), "C1  REGISTRATION", 1.5 * KH, 0.3))
    cw = W * 0.24
    cx, cy = x0 + cw / 2.0, Y(84.0)
    P += reg_cross(cx, cy, arm=2.0 * KH, r=1.1 * KH)
    P += ring(cx, cy, 4.6 * KH, w=0.2) + ring(cx, cy, 6.8 * KH, w=0.15)

    tx = x0 + cw + 2.0
    P.append(T(tx, Y(73.0), "C2  TYPE  SIZE", 1.5 * KH, 0.3))
    P.append(L(tx, Y(74.4), tx, Y(96.0), 0.12, 0.5))
    P += font_ramp(tx + 1.0, Y(75.4), W - cw - 3.0, 20.0 * KH, 0.0,
                   sizes=(3.6, 3.0, 2.5, 2.1, 1.8, 1.5, 1.3, 1.1, 0.9, 0.8))

    P.append(T(x0, Y(99.4), "D   SOLID  PATCHES  -  does 100% block UV?", 1.5 * KH, 0.3))
    dy2 = Y(100.8)
    dw = (W - 5 * 2.0) / 6.0
    for i, d in enumerate((0.0, 0.15, 0.35, 0.55, 0.8, 1.0)):
        P.append(R(x0 + i * (dw + 2.0), dy2, dw, 14.0 * KH, d))
        P.append(T(x0 + i * (dw + 2.0), Y(117.2), "%d%%" % int(d * 100), 1.3 * KH, 0.35))

    P.append(T(x0, Y(121.4), "E   HALFTONE  PATCHES  &  CONTINUOUS RAMP", 1.5 * KH, 0.3))
    hy = Y(122.8)
    hw = W * 0.34
    for gi, dens in enumerate((0.2, 0.5, 0.8)):
        P.append(R(x0 + gi * (hw / 3 + 0.8), hy, hw / 3 - 0.8, 9.0 * KH, dens))
        P.append(T(x0 + gi * (hw / 3 + 0.8), Y(133.4), "%d%%" % int(dens * 100),
                   1.15 * KH, 0.35))
    P += grad_strip(x0 + hw + 2.0, hy, W - hw - 2.0, 9.0 * KH)

    P.append(T(x0, Y(137.4), "F   CORNER  MARKS  -  line up with the 4 panel crosses",
               1.5 * KH, 0.3))
    my = Y(143.5)
    for k2 in range(4):
        mx = x0 + k2 * (W / 4) + W / 8
        P.append(L(mx - 3.4 * KH, my, mx + 3.4 * KH, my, 0.22))
        P.append(L(mx, my - 3.4 * KH, mx, my + 3.4 * KH, 0.22))
        P += ring(mx, my, 1.8 * KH, w=0.16)

    P.append(T(x0, Y(150.2), "G   SHARPNESS  RINGS  -  rings tighten inward",
               1.5 * KH, 0.3))
    P += conc_taper(x0 + W * 0.30, Y(162.5), 11.5)
    P.append(T(x0 + W * 0.55, Y(157.0), "outer 0.85 mm  ->  inner 0.10 mm",
               1.3 * KH, 0.5))
    P.append(T(x0 + W * 0.55, Y(160.0), "the finest ring still visible",
               1.3 * KH, 0.55))
    P.append(T(x0 + W * 0.55, Y(163.0), "is your sharpness limit.", 1.3 * KH, 0.55))
    return P


# ---------------------------------------------------------------- 四格计划
PLAN_LETTERS = ("C", "M", "Y", "G", "T", "D", "P", "B")
SPARE_TO_LETTER = {"gray": "G", "times": "T", "density": "D", "test": "P", "blank": "B"}
LETTER_TO_SPARE = {v: k for k, v in SPARE_TO_LETTER.items()}
LETTER_NAME = {"C": "CYAN", "M": "MAGENTA", "Y": "YELLOW", "G": "MONO",
               "T": "TIME TEST", "D": "DENSITY", "P": "PROOF", "B": "BLANK"}
GLYPH = {"C": "C", "M": "M", "Y": "Y", "G": "G", "T": "T", "D": "D", "P": "P", "B": "-"}


def default_plan(layout="tri", spare="gray", quad_ch=None):
    if layout == "quad":
        return [CH_LETTER[quad_ch or 0]] * 4
    return ["C", "M", "Y", SPARE_TO_LETTER.get(spare, "G")]


def parse_plan(spec, spare="gray"):
    if not spec:
        return default_plan("tri", spare)
    spec = str(spec).strip()
    low = spec.lower()
    if low == "tri":
        return default_plan("tri", spare)
    if low == "multi":
        return ["G", "G", "G", "G"]
    if low.startswith("quad"):
        ch = spec.split(":")[1].strip().upper() if ":" in spec else "C"
        if ch not in ("C", "M", "Y"):
            raise ValueError("quad 只能指定 C/M/Y")
        return [ch] * 4
    toks = [t.strip().upper() for t in spec.split(",")]
    if len(toks) != 4:
        raise ValueError("计划要正好 4 项，用逗号隔开，例如 C,M,Y,P（现在 %d 项）" % len(toks))
    for t in toks:
        if not t or t[0] not in PLAN_LETTERS or (len(t) > 1 and not t[1:].isdigit()):
            raise ValueError("看不懂这一项：%r（可用 C M Y G T D P B，G 后可跟图号如 G0）" % t)
    return toks


def token_letter(tok):
    return tok[0]


def token_image(tok, idx):
    return int(tok[1:]) if len(tok) > 1 and tok[1:].isdigit() else idx


def plan_desc(plan):
    names = []
    for idx, t in enumerate(plan):
        if token_letter(t) == "G":
            names.append("MONO %d" % (token_image(t, idx) + 1))
        else:
            names.append(LETTER_NAME[token_letter(t)])
    return " + ".join(names)


def panel_content(letter, img_idx, dx, dy, idx, npanels=4):
    if letter in ("C", "M", "Y"):
        ch = CH_OF[letter]
        return (GLYPH[letter],
                ("CHANNEL %s  (%s)" % (letter, CH_NAMES[ch]),
                 "PANEL %d/%d" % (idx + 1, npanels),
                 None), [])
    if letter == "G":
        return ("G",
                ("FULL CHANNEL  -  MONO  %d" % (img_idx + 1),
                 "PANEL %d/%d    SINGLE EXPOSURE" % (idx + 1, npanels), None),
                mono_placeholder(dx, dy, 1.0 if is_dark("G") else 0.2))
    if letter == "T":
        return ("T", ("EXPOSURE TIME TEST",
                      "PANEL %d/%d" % (idx + 1, npanels), None),
                tgt_times(dx, dy))
    if letter == "D":
        return ("D", ("DENSITY + SHARPNESS", "PANEL %d/%d" % (idx + 1, npanels), None),
                tgt_density(dx, dy))
    if letter == "P":
        return ("P", ("TEST TARGET", "PANEL %d/%d" % (idx + 1, npanels), None),
                tgt_proof(dx, dy))
    return ("-", ("BLANK PANEL", "PANEL %d/%d" % (idx + 1, npanels), None), [])


# ---------------------------------------------------------------- 整页
def sheet_prims(plan=None, layout="tri", quad_ch=None, spare="gray", version="v6.0"):
    if plan is None:
        plan = default_plan(layout, spare, quad_ch)
    plan = list(plan)
    P = []
    sub = plan_desc(plan)
    head = "CYANOTYPE SHEET  -  " + ("C + M + Y" if plan[:3] == ["C", "M", "Y"] else sub.upper())
    P.append(T(MARGIN_X, 6.0 * KB, head, 3.9 * KB, bold=True))
    P.append(T(MARGIN_X, 10.5 * KB,
               "%s  ·  %d-UP %d x %d  ·  PANEL %g x %g mm  ·  IMAGE %g x %g mm  ·  "
               "BLEED %g / %g mm" % (paper_label(), COLS * ROWS, COLS, ROWS,
                                     PANEL_W, PANEL_H, IMG_W, IMG_H, SX, SY), 2.25 * KB))
    P.append(T(MARGIN_X, 13.7 * KB,
               "PRINT AT 100%   NO 'FIT TO PAGE'   GRAYSCALE / BLACK INK ONLY   "
               "INKJET TRANSPARENCY   EMULSION SIDE TOWARD PAPER", 2.0 * KB, 0.15))

    for idx, tok in enumerate(plan):
        letter = token_letter(tok)
        img_idx = token_image(tok, idx)
        dx, dy = panel_origin(idx)
        glyph, (l1, l2, l3), body = panel_content(letter, img_idx, dx, dy, idx)
        dark = is_dark(letter)
        if dark:
            P.append(R(dx, dy, PANEL_W, PANEL_H, 0.0))
        P += panel_base(dx, dy, dark)
        P += panel_letter(dx, dy, glyph, dark, i=idx,
                          ladder=letter in ("C", "M", "Y", "G"))
        P += panel_caption(dx, dy, l1, l2, l3, dark, i=idx,
                           size_txt="%g x %g mm" % (IMG_W, IMG_H))
        P += body

    bar = min(100.0, PAGE_W - 2 * MARGIN_X - 2.0)
    bx, by = MARGIN_X, PAGE_H - 12.0
    P.append(L(bx, by, bx + bar, by, 0.3))
    for i in range(int(bar // 10) + 1):
        hgt = 3.2 if i % 5 == 0 else 1.8
        P.append(L(bx + i * 10.0, by, bx + i * 10.0, by - hgt, 0.25))
        P.append(T(bx + i * 10.0 - (1.4 if i * 10 >= bar else 0.0), by - hgt - 1.4,
                   str(i * 10), 1.9))
    P.append(T(bx + bar + 4.0, by - 1.0,
               "SCALE BAR - AFTER PRINTING MUST MEASURE 100 mm", 2.2 * KB, bold=True))
    P.append(T(bx + bar + 4.0, by + 4.0,
               "if not 100 mm the printer is scaling: re-print with scaling OFF", 1.9 * KB, 0.25))
    P.append(T(MARGIN_X, PAGE_H - 3.0, "PLAN: %s" % ",".join(plan), 2.3 * KB, bold=True))
    P.append(T(PAGE_W * 0.808, PAGE_H - 3.0, "%s  ·  cyanotype_sep.py" % version, 1.85 * KB, 0.3))
    return P


# ---------------------------------------------------------------- PDF
def pdf_escape(s):
    return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def pdf_content(prims, page_h):
    out = []
    for p in prims:
        if p.kind == "rect":
            x, y, w, h = p.pts
            g = getattr(p, "fill", None)
            if g is not None:
                out.append("%.3f g %.3f %.3f %.3f %.3f re f" % (
                    g, x * MM2PT, (page_h - y - h) * MM2PT, w * MM2PT, h * MM2PT))
            elif p.width:
                dash = "[%.2f %.2f] 0 d " % (p.dash * MM2PT, p.dash * MM2PT) if p.dash else "[] 0 d "
                out.append("%.3f G %.3f w %s%.3f %.3f %.3f %.3f re S" % (
                    p.gray, p.width * MM2PT, dash,
                    x * MM2PT, (page_h - y - h) * MM2PT, w * MM2PT, h * MM2PT))
        elif p.kind == "line":
            x1, y1, x2, y2 = p.pts
            dash = "[%.2f %.2f] 0 d " % (p.dash * MM2PT, p.dash * MM2PT) if p.dash else "[] 0 d "
            out.append("%.3f G %.3f w %s%.3f %.3f m %.3f %.3f l S" % (
                p.gray, p.width * MM2PT, dash,
                x1 * MM2PT, (page_h - y1) * MM2PT, x2 * MM2PT, (page_h - y2) * MM2PT))
        elif p.kind == "text":
            x, y = p.pts
            out.append("BT /%s %.3f Tf %.3f g %.3f %.3f Td (%s) Tj ET" % (
                "F2" if p.bold else "F1", p.size * MM2PT, p.gray,
                x * MM2PT, (page_h - y) * MM2PT, pdf_escape(p.text)))
    out.append("[] 0 d")
    return ("\n".join(out) + "\n").encode("latin-1", "replace")


def build_pdf(pages, path):
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"}
    kids, nxt = [], 5
    for content in pages:
        cnum, pnum = nxt, nxt + 1
        nxt += 2
        objs[cnum] = (b"<< /Length %d >>\nstream\n" % len(content)) + content + b"\nendstream"
        objs[pnum] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] "
                      "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
                      % (PAGE_W * MM2PT, PAGE_H * MM2PT, cnum)).encode()
        kids.append(pnum)
    objs[2] = ("<< /Type /Pages /Kids [%s] /Count %d >>"
               % (" ".join("%d 0 R" % k for k in kids), len(kids))).encode()
    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = {}
    for num in range(1, nxt):
        offs[num] = len(buf)
        buf += ("%d 0 obj\n" % num).encode() + objs[num] + b"\nendobj\n"
    xref = len(buf)
    buf += ("xref\n0 %d\n" % nxt).encode() + b"0000000000 65535 f \n"
    for num in range(1, nxt):
        buf += ("%010d 00000 n \n" % offs[num]).encode()
    buf += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (nxt, xref)).encode()
    with open(path, "wb") as f:
        f.write(buf)
    return len(buf)


# ---------------------------------------------------------------- 位图
def _font(size_mm, dpi):
    from PIL import ImageFont
    px = max(1, int(round(size_mm / 25.4 * dpi)))
    for cand in (r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyh.ttc",
                 r"C:\Windows\Fonts\arial.ttf"):
        if os.path.exists(cand):
            try:
                return ImageFont.truetype(cand, px)
            except OSError:
                pass
    return ImageFont.load_default()


def _dashed_line(d, seg, period, lw, col):
    x1, y1, x2, y2 = seg
    length = math.hypot(x2 - x1, y2 - y1)
    if length < 1e-6:
        return
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    for i in range(int(length // max(1, period * 2)) + 1):
        s = i * period * 2
        e = min(s + period, length)
        d.line([x1 + ux * s, y1 + uy * s, x1 + ux * e, y1 + uy * e], fill=col, width=lw)


def _dashed_rect(d, box, period, lw, col):
    x1, y1, x2, y2 = box
    _dashed_line(d, (x1, y1, x2, y1), period, lw, col)
    _dashed_line(d, (x2, y1, x2, y2), period, lw, col)
    _dashed_line(d, (x2, y2, x1, y2), period, lw, col)
    _dashed_line(d, (x1, y2, x1, y1), period, lw, col)


def render_bitmap(prims, dpi, page_w=None, page_h=None):
    from PIL import Image, ImageDraw
    page_w = PAGE_W if page_w is None else page_w
    page_h = PAGE_H if page_h is None else page_h
    W = int(round(page_w / 25.4 * dpi))
    H = int(round(page_h / 25.4 * dpi))
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    k = dpi / 25.4
    for p in prims:
        if p.kind == "rect":
            x, y, w, h = p.pts
            box = [x * k, y * k, (x + w) * k, (y + h) * k]
            g = getattr(p, "fill", None)
            if g is not None:
                d.rectangle(box, fill=int(round(g * 255)))
            elif p.width:
                lw = max(1, int(round(p.width * k)))
                if p.dash:
                    _dashed_rect(d, box, int(round(p.dash * k)), lw, int(p.gray * 255))
                else:
                    d.rectangle(box, outline=int(p.gray * 255), width=lw)
        elif p.kind == "line":
            x1, y1, x2, y2 = p.pts
            lw = max(1, int(round(p.width * k)))
            col = int(p.gray * 255)
            if p.dash:
                _dashed_line(d, (x1 * k, y1 * k, x2 * k, y2 * k), int(round(p.dash * k)), lw, col)
            else:
                d.line([x1 * k, y1 * k, x2 * k, y2 * k], fill=col, width=lw)
        elif p.kind == "text":
            x, y = p.pts
            d.text((x * k, y * k), p.text, font=_font(p.size, dpi),
                   fill=int(p.gray * 255), anchor="ls")
    return img


# ---------------------------------------------------------------- 照片
def flatten_alpha(im, bg="white"):
    """把带透明通道的图压到纯色底上，避免透明区出层纹"""
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        color = (255, 255, 255, 255) if bg == "white" else (0, 0, 0, 255)
        base = Image.new("RGBA", im.size, color)
        im = Image.alpha_composite(base, im)
    return im.convert("RGB")


def prepare_photo(im, dpi, fit="cover", bg="white", rot=0):
    """开图 -> 摆正 -> 旋转 -> 压平透明 -> 裁/补到图像区尺寸"""
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im)
    if rot:
        im = im.rotate(-int(rot) % 360, expand=True)   # 正数 = 顺时针
    im = flatten_alpha(im, bg)
    iw = max(1, int(round(IMG_W / 25.4 * dpi)))
    ih = max(1, int(round(IMG_H / 25.4 * dpi)))
    return contain_pad(im, iw, ih) if fit == "contain" else cover_crop(im, iw, ih)


def cover_crop(im, tw, th):
    from PIL import Image
    sw, sh = im.size
    s = max(tw / sw, th / sh)
    im = im.resize((max(tw, int(round(sw * s))), max(th, int(round(sh * s)))), Image.LANCZOS)
    l, t = (im.width - tw) // 2, (im.height - th) // 2
    return im.crop((l, t, l + tw, t + th))


def contain_pad(im, tw, th):
    from PIL import Image
    sw, sh = im.size
    s = min(tw / sw, th / sh)
    im = im.resize((max(1, int(round(sw * s))), max(1, int(round(sh * s)))), Image.LANCZOS)
    canvas = Image.new("RGB", (tw, th), (255, 255, 255))
    canvas.paste(im, ((tw - im.width) // 2, (th - im.height) // 2))
    return canvas


def separate(im, ch, lut=None, mirror=True):
    from PIL import ImageOps
    g = ImageOps.invert(im.getchannel(ch))
    if lut:
        g = g.point(lut)
    if mirror:
        g = ImageOps.mirror(g)
    return g.convert("L")


def mono_film(im, lut=None, mirror=True):
    from PIL import ImageOps
    g = ImageOps.invert(ImageOps.grayscale(im))
    if lut:
        g = g.point(lut)
    if mirror:
        g = ImageOps.mirror(g)
    return g.convert("L")


def compose_plan(pool, dpi, plan, mirror=True):
    """pool: 已准备到图像区尺寸的图片列表; plan: 4 个 token。返回整张 A3。"""
    sheet = render_bitmap(sheet_prims(plan=plan), dpi)
    k = dpi / 25.4
    luts = {c: active_lut(c) for c in ("C", "M", "Y", "MONO")}
    n = max(1, len(pool))
    for idx, tok in enumerate(plan):
        letter = token_letter(tok)
        if letter not in ("C", "M", "Y", "G"):
            continue
        src = pool[token_image(tok, idx) % n]
        film = mono_film(src, luts["MONO"], mirror) if letter == "G" \
            else separate(src, CH_OF[letter], luts[letter], mirror)
        ix, iy = image_rect(idx)
        sheet.paste(film, (int(round(ix * k)), int(round(iy * k))))
    return sheet


def make_demo_image(w=1200, h=1600):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(im)
    bars = [(255, 255, 255), (255, 255, 0), (255, 0, 255), (0, 255, 255),
            (0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 0, 0)]
    bw = w // len(bars)
    for i, c in enumerate(bars):
        d.rectangle([i * bw, 0, (i + 1) * bw - 1, int(h * 0.16)], fill=c)
    for y in range(int(h * 0.18), int(h * 0.72)):
        g = int(255 * (y - h * 0.18) / (h * 0.54))
        d.line([(0, y), (w, y)], fill=(g, g, g), width=1)
    for i in range(6):
        cx, r = int(w * (0.15 + i * 0.14)), int(w * 0.06)
        d.ellipse([cx - r, int(h * 0.80) - r, cx + r, int(h * 0.80) + r],
                  fill=[(220, 60, 30), (240, 170, 40), (60, 160, 90),
                        (40, 110, 180), (150, 80, 160), (30, 30, 30)][i])
    return im


# ---------------------------------------------------------------- 命令
def save_sheet(sheet, name, args, dpi):
    ext = "tif" if args.format == "tiff" else "png"
    os.makedirs(args.outdir, exist_ok=True)
    path = os.path.join(args.outdir, "%s.%s" % (name, ext))
    if ext == "tif":
        sheet.save(path, "TIFF", compression="tiff_lzw", dpi=(dpi, dpi))
    else:
        sheet.save(path, "PNG", dpi=(dpi, dpi))
    print("出片: %s  %dx%d px  %d dpi" % (path, sheet.width, sheet.height, dpi))
    return path


def cmd_template(args):
    try:
        plan = parse_plan(args.plan, args.spare or CFG.get("第4格", "gray"))
    except ValueError as e:
        sys.exit(str(e))
    build_pdf([pdf_content(sheet_prims(plan=plan), PAGE_H)], args.out)
    print("模板 PDF: %s  (1 页)" % args.out)
    print("计划      : %s" % plan_desc(plan))
    print("%s · 版面 %gx%g · 图像 %gx%g · 出血 %g/%g"
          % (paper_label(), PANEL_W, PANEL_H, IMG_W, IMG_H, SX, SY))
    if args.preview:
        img = render_bitmap(sheet_prims(plan=plan), args.preview_dpi)
        img.save(args.preview, "PNG")
        print("预览图  : %s  (%dx%d)" % (args.preview, *img.size))


def cmd_split(args):
    from PIL import Image
    if not args.demo and not args.photo:
        sys.exit("要么给照片路径（split 照片.jpg），要么加 --demo 用合成测试图")
    try:
        plan = parse_plan(args.plan, args.spare or CFG.get("第4格", "gray"))
    except ValueError as e:
        sys.exit(str(e))
    if args.layout == "quad":
        plan = default_plan("quad", quad_ch=CH_OF.get(args.channel or "C", 0))

    dpi = args.dpi
    pool = []
    raw = str(getattr(args, "rotate", "") or "").replace("，", ",")
    rots = [int(float(x)) for x in raw.split(",") if x.strip() != ""]
    if args.demo:
        pool = [prepare_photo(make_demo_image(), dpi, args.fit, args.bg,
                              rots[0] if rots else 0)]
    else:
        for k, p in enumerate([args.photo] + list(args.extra or [])):
            with Image.open(p) as im:
                rot = rots[k] if k < len(rots) else 0
                pool.append(prepare_photo(im, dpi, args.fit, args.bg, rot))

    if args.layout == "quad":
        out = []
        for ci, chl in enumerate(("C", "M", "Y")):
            sheet = compose_plan(pool, dpi, [chl] * 4, args.mirror)
            out.append(save_sheet(sheet, "%d_%s_x%d"
                                  % (ci + 1, CH_NAMES[CH_OF[chl]].lower(), COLS * ROWS),
                                  args, dpi))
        print("\n四联成品。打印务必 100% 不缩放。")
        return out

    sheet = compose_plan(pool, dpi, plan, args.mirror)
    stem = "demo" if args.demo else os.path.splitext(os.path.basename(args.photo))[0]
    stem = stem.strip(" _-") or "image"
    tag = "".join(token_letter(t) for t in plan)
    name = stem if stem.startswith("A3_") else "A3_%s_%s" % (tag, stem)
    out = [save_sheet(sheet, name, args, dpi)]
    print("\n计划: %s" % plan_desc(plan))
    print("各格几何一致，可逐格曝光对位。打印务必 100% 不缩放。")
    return out


def cmd_lut(args):
    xs, ys = [], []
    with open(args.csv, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if len(row) < 2:
                continue
            try:
                xs.append(float(row[0]))
                ys.append(float(row[1]))
            except ValueError:
                continue
    if len(xs) < 3:
        sys.exit("至少需要 3 组数据点")
    order = sorted(range(len(xs)), key=lambda i: ys[i])
    y_s, x_s = [ys[i] for i in order], [xs[i] for i in order]
    lut = []
    for g in range(256):
        t = g / 255.0
        if t <= y_s[0]:
            v = x_s[0]
        elif t >= y_s[-1]:
            v = x_s[-1]
        else:
            v = x_s[-1]
            for j in range(len(y_s) - 1):
                if y_s[j] <= t <= y_s[j + 1]:
                    f = (t - y_s[j]) / max(1e-9, y_s[j + 1] - y_s[j])
                    v = x_s[j] + f * (x_s[j + 1] - x_s[j])
                    break
        lut.append(max(0.0, min(255.0, v)))
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"points": len(xs), "lut": [round(v, 2) for v in lut]}, f, indent=1)
    print("校准表: %s  (%d 点 -> 256 级)" % (args.out, len(xs)))


def cmd_config(args):
    cfg = load_config(args.config)
    touched = False
    for key, attr in (("纸张", "paper"), ("第4格", "panel4"),
                      ("背景", "background"), ("计划", "plan_cfg")):
        v = getattr(args, attr, None)
        if v:
            cfg[key] = v
            touched = True
    if args.panel:
        cfg["版面宽"], cfg["版面高"] = parse_size(args.panel, "版面")
        cfg["出血宽"] = cfg["出血高"] = None
        touched = True
    if args.image:
        cfg["图像宽"], cfg["图像高"] = parse_size(args.image, "图像")
        touched = True
    if args.bleed:
        cfg["出血宽"], cfg["出血高"] = parse_size(args.bleed, "出血")
        touched = True
    if touched:
        print("已写入 %s" % save_config(cfg, args.config))
    apply_config(cfg)
    print("纸张      : %s  (%g x %g mm)" % (paper_label(), PAGE_W, PAGE_H))
    print("版面      : %d 列 x %d 行,  每版 %g x %g mm" % (COLS, ROWS, PANEL_W, PANEL_H))
    print("图像区    : %g x %g mm  (比例 %.3f)" % (IMG_W, IMG_H, IMG_W / IMG_H))
    print("出血      : %g x %g mm %s" % (SX, SY,
          "(由出血反推版面)" if cfg.get("出血宽") is not None else "(由版面算出血)"))
    print("留白      : 左右 %g mm,  上下 %g mm" % (MARGIN_X, BAND_Y))
    print("第4格     : %s (%s)" % (cfg.get("第4格"), MODE_TITLE.get(cfg.get("第4格"), "?")))
    print("计划      : %s" % cfg.get("计划", "tri"))
    print("透明背景  : %s" % cfg.get("背景"))
    print("曲线预设  : %s" % (cfg.get("曲线预设") or "（未用预设，按文件）"))
    for k, v in curve_summary(cfg).items():
        print("    %-4s %s" % (k, v))


def cmd_preset(args):
    if args.action == "list":
        names = list_presets()
        print("预设目录: %s" % PRESET_DIR)
        if not names:
            print("  （空）")
        for n in names:
            pre = load_preset(n) or {}
            have = " ".join(k for k in ("C", "M", "Y", "MONO") if pre.get(k))
            print("  - %-20s %s" % (n, have))
        print("当前: %s" % (CFG.get("曲线预设") or "（未用预设）"))
        return
    if args.action == "use":
        cfg = load_config(args.config)
        cfg["曲线预设"] = None if args.name in (None, "默认", "default", "linear") else args.name
        if cfg["曲线预设"] and not os.path.exists(preset_path(cfg["曲线预设"])):
            sys.exit("没有这个预设：%s" % cfg["曲线预设"])
        save_config(cfg, args.config)
        print("已切换到：%s" % (cfg["曲线预设"] or "默认（按文件）"))
        return
    if args.action == "reset":
        cfg = load_config(args.config)
        cfg["曲线预设"] = None
        cfg["曲线"] = dict(DEFAULT_CFG["曲线"])
        save_config(cfg, args.config)
        print("已恢复默认：不用预设，曲线文件回到 lut_c/m/y/mono.json")
        return
    if args.action == "save":
        if not args.name:
            sys.exit("需要预设名：preset save --name 我的纸")
        luts = {k: active_lut(k) for k in ("C", "M", "Y", "MONO")}
        if not any(luts.values()):
            sys.exit("当前没有任何曲线（都是线性）。先 lut 生成或 preset import")
        cfg = load_config(args.config)
        cfg["曲线预设"] = args.name
        save_config(cfg, args.config)
        print("已保存预设：%s（并设为当前）" % save_preset(args.name, luts))
        return
    if args.action == "import":
        folder = args.path
        if not folder or not os.path.isdir(folder):
            sys.exit("需要一个文件夹，里面有 lut_c / lut_m / lut_y / lut_mono.json")
        luts = {}
        for key, stem in (("C", "c"), ("M", "m"), ("Y", "y"), ("MONO", "mono")):
            p = os.path.join(folder, "lut_%s.json" % stem)
            luts[key] = load_lut(p) if os.path.exists(p) else None
        if not any(luts.values()):
            sys.exit("这个文件夹里没找到 lut_c/lut_m/lut_y/lut_mono.json")
        name = args.name or os.path.basename(os.path.normpath(folder))
        cfg = load_config(args.config)
        cfg["曲线预设"] = name
        save_config(cfg, args.config)
        print("已导入为预设：%s（并设为当前）" % save_preset(name, luts))
        print("有曲线的通道：%s" % " ".join(k for k in ("C", "M", "Y", "MONO") if luts[k]))
        return


# ---------------------------------------------------------------- CLI


def cli_main():
    ap = argparse.ArgumentParser(description="三色蓝晒分离叠印模板 v5")

    def add_common(p):
        p.add_argument("--config", default=None, help="设置文件路径")
        p.add_argument("--paper", default=None, help="纸张：A3 / A4 / 297x420")
        p.add_argument("--panel", default=None, help="版面尺寸：135x195")
        p.add_argument("--image", default=None, help="图像区尺寸：125x176")
        p.add_argument("--bleed", default=None, help="出血：5x9.5（给了就反推版面）")
        p.add_argument("--panel4", default=None, choices=PANEL_MODES, help="第4格内容")
        p.add_argument("--plan-cfg", dest="plan_cfg", default=None,
                       help="存进设置的计划：tri / multi / C,M,Y,P")
        p.add_argument("--background", default=None, choices=["white", "black"],
                       help="透明图压底颜色")

    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("template")
    add_common(t)
    t.add_argument("--plan", default=None, help="四格计划，同 split")
    t.add_argument("--spare", choices=PANEL_MODES, default=None)
    t.add_argument("--out", default="模板.pdf")
    t.add_argument("--preview", default="")
    t.add_argument("--preview-dpi", type=int, default=120)
    t.set_defaults(func=cmd_template)

    s = sub.add_parser("split")
    add_common(s)
    s.add_argument("photo", nargs="?")
    s.add_argument("--demo", action="store_true", help="用合成测试图（不看照片）")
    s.add_argument("--extra", nargs="*", default=None,
                   help="额外照片，配合 --plan G,G,G,G 一图一格")
    s.add_argument("--plan", default=None,
                   help="四格计划：tri / multi / quad:C / 自定义 C,M,Y,P（G 后可跟图号 G0）")
    s.add_argument("--layout", choices=["tri", "quad"], default="tri")
    s.add_argument("--channel", choices=["C", "M", "Y"], default=None,
                   help="配合 --layout quad 指定通道")
    s.add_argument("--spare", choices=PANEL_MODES, default=None)
    s.add_argument("--outdir", default="底片")
    s.add_argument("--rotate", default="", help="每张照片顺时针旋转角度，逗号分隔，如 90,0,180")
    s.add_argument("--dpi", type=int, default=600)
    s.add_argument("--format", choices=["tiff", "png"], default="tiff")
    s.add_argument("--fit", choices=["cover", "contain"], default="cover")
    s.add_argument("--bg", choices=["white", "black"], default=None)
    s.add_argument("--no-mirror", dest="mirror", action="store_false")
    s.add_argument("--mono", action="store_true")
    s.add_argument("--lut-c", default=None)
    s.add_argument("--lut-m", default=None)
    s.add_argument("--lut-y", default=None)
    s.add_argument("--lut-mono", default=None)
    s.set_defaults(func=cmd_split, mirror=True)

    u = sub.add_parser("lut")
    u.add_argument("csv")
    u.add_argument("--out", default="lut.json")
    u.set_defaults(func=cmd_lut)

    c = sub.add_parser("config")
    add_common(c)
    c.set_defaults(func=cmd_config)

    r = sub.add_parser("preset")
    r.add_argument("action", choices=["list", "use", "save", "reset", "import"])
    r.add_argument("name", nargs="?")
    r.add_argument("path", nargs="?")
    r.add_argument("--config", default=None)
    r.set_defaults(func=cmd_preset)

    args = ap.parse_args()

    cfg = load_config(args.config)
    for key, attr in (("纸张", "paper"), ("第4格", "panel4"),
                      ("背景", "background"), ("计划", "plan_cfg")):
        v = getattr(args, attr, None)
        if v:
            cfg[key] = v
    if getattr(args, "panel", None):
        cfg["版面宽"], cfg["版面高"] = parse_size(args.panel, "版面")
        cfg["出血宽"] = cfg["出血高"] = None
    if getattr(args, "image", None):
        cfg["图像宽"], cfg["图像高"] = parse_size(args.image, "图像")
    if getattr(args, "bleed", None):
        cfg["出血宽"], cfg["出血高"] = parse_size(args.bleed, "出血")
    try:
        apply_config(cfg)
    except ValueError as e:
        sys.exit("设置有问题：%s" % e)
    if getattr(args, "spare", None):
        cfg["第4格"] = args.spare
    args.spare = cfg.get("第4格", "gray")
    if getattr(args, "bg", None) is None:
        args.bg = cfg.get("背景", "white")
    if getattr(args, "plan", None) is None:
        p = cfg.get("计划")
        if p and p != "tri":
            args.plan = p

    args.func(args)


import queue
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk

LETTER_LABEL = [
    ("C", "C 青"), ("M", "M 品红"), ("Y", "Y 黄"), ("G", "G 全通道黑白"),
    ("T", "T 曝光时间条"), ("D", "D 密度/锐度"), ("P", "P 试印靶"), ("B", "B 留白"),
]
LETTER_OF_LABEL = {lab: code for code, lab in LETTER_LABEL}
LABEL_OF_LETTER = {code: lab for code, lab in LETTER_LABEL}
P4_LABEL = [("gray", "全通道黑白图像"), ("times", "曝光时间测试条"),
            ("density", "密度 + 锐度测试"), ("test", "试印靶"), ("blank", "空白留白")]
P4_CODE = {lab: code for code, lab in P4_LABEL}
P4_LAB = {code: lab for code, lab in P4_LABEL}

CH_COLOR = {"C": "#0e93ac", "M": "#c2185b", "Y": "#b8912a", "MONO": "#3d3d3d"}
CH_NAME = {"C": "C 青版", "M": "M 品红版", "Y": "Y 黄版", "MONO": "MONO 全通道黑白"}
CH_FROM_PHOTO = {"C": 0, "M": 1, "Y": 2, "MONO": None}

ROT_LABEL = ["自动", "不转", "顺时针 90°", "转 180°", "逆时针 90°"]
ROT_DEG = {"不转": 0, "顺时针 90°": 90, "转 180°": 180, "逆时针 90°": 270}


def std_name(w, h):
    for k, v in eng.PAPERS.items():
        if abs(v[0] - w) < 0.05 and abs(v[1] - h) < 0.05:
            return k
    return CUSTOM


SIZE_ITEMS = [(("%-6s %g x %g" % (k, v[0], v[1])).strip(), k, v)
              for k, v in eng.PAPERS.items()]
SIZE_BY_LABEL = {}
for _lab, _nm, (_w, _h) in SIZE_ITEMS:
    SIZE_BY_LABEL[_lab] = (_nm, _w, _h)
    SIZE_BY_LABEL.setdefault(_nm, (_nm, _w, _h))
LABEL_OF_NAME = {nm: lab for lab, nm, _ in SIZE_ITEMS}
SIZE_LABELS = [lab for lab, _, _ in SIZE_ITEMS]

BLEED_ITEMS = [("5 x 9.5   默认", (5.0, 9.5)), ("4 x 7     A4 用", (4.0, 7.0)),
               ("8 x 12    宽边", (8.0, 12.0))]
BLEED_BY_LABEL = {lab: v for lab, v in BLEED_ITEMS}
BLEED_LABELS = [lab for lab, _ in BLEED_ITEMS]

PAPER_PRESETS = {"A4": (210.0, 297.0), "A3": (297.0, 420.0), "A3+": (329.0, 483.0),
                 "A2": (420.0, 594.0), "LETTER": (215.9, 279.4)}
IMG_PRESETS = [("125 x 176   35mm 竖（默认）", (125.0, 176.0)),
               ("88 x 124    A4 用", (88.0, 124.0)),
               ("140 x 200   稍大", (140.0, 200.0)),
               ("150 x 150   方形", (150.0, 150.0)),
               ("180 x 120   横构图", (180.0, 120.0))]
BLEED_PRESETS = [("5 x 9.5   默认", (5.0, 9.5)),
                 ("4 x 7     A4 用", (4.0, 7.0)),
                 ("8 x 12    宽边", (8.0, 12.0))]
CUSTOM = "自定义"


class UserError(Exception):
    pass


# ------------------------------------------------------------------ 曲线编辑器
class ZoomCanvas(tk.Canvas):
    """能滚轮缩放、拖拽平移、旋转 90° 的预览画布"""

    def __init__(self, master, w, h, bg="#f4f4f4", **kw):
        super().__init__(master, width=w, height=h, bg=bg,
                         highlightthickness=1, highlightbackground="#bbb", **kw)
        self._src = None
        self._ph = None
        self._z = 1.0
        self._ang = 0
        self._cx = 0.0
        self._cy = 0.0
        self._msg = ""
        self._drag = None
        self._need_fit = True
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Double-Button-1>", lambda e: self.fit())
        self.bind("<Configure>", self._on_config)

    # ------------------------------------------------ 对外
    def set_message(self, txt):
        self._src = None
        self._msg = txt
        self._render()

    def set_image(self, im, keep=False):
        im = im if im.mode == "L" else im.convert("L")
        same = keep and self._src is not None and self._src.size == im.size
        self._src = im
        self._msg = ""
        if same:
            self._render()
        else:
            self._ang = 0
            self.fit()

    def fit(self):
        if self._src is None:
            return self._render()
        w, h = self.winfo_width(), self.winfo_height()
        if w < 12 or h < 12:
            self._need_fit = True
            return
        im = self._rot()
        self._z = max(0.02, min(w / float(im.width), h / float(im.height)) * 0.985)
        self._cx, self._cy = im.width / 2.0, im.height / 2.0
        self._need_fit = False
        self._render()

    def zoom(self, f, cx=None, cy=None):
        if self._src is None:
            return
        w, h = self.winfo_width(), self.winfo_height()
        px = w / 2.0 if cx is None else cx
        py = h / 2.0 if cy is None else cy
        sx = self._cx + (px - w / 2.0) / self._z
        sy = self._cy + (py - h / 2.0) / self._z
        self._z = max(0.05, min(24.0, self._z * f))
        self._cx = sx - (px - w / 2.0) / self._z
        self._cy = sy - (py - h / 2.0) / self._z
        self._render()

    def rotate(self, d=90):
        if self._src is None:
            return
        self._ang = (self._ang + d) % 360
        self.fit()

    # ------------------------------------------------ 内部
    def _rot(self):
        return self._src if not self._ang else self._src.rotate(self._ang, expand=True)

    def _press(self, e):
        self._drag = (e.x, e.y, self._cx, self._cy)

    def _move(self, e):
        if not self._drag or self._src is None:
            return
        x0, y0, cx0, cy0 = self._drag
        self._cx = cx0 - (e.x - x0) / self._z
        self._cy = cy0 - (e.y - y0) / self._z
        self._render()

    def _wheel(self, e):
        self.zoom(1.18 if e.delta > 0 else 1 / 1.18, e.x, e.y)

    def _render(self):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("all")
        if self._src is None:
            if self._msg:
                self.create_text(max(w, 20) // 2, max(h, 20) // 2, text=self._msg,
                                 fill="#999", font=("Microsoft YaHei", 9),
                                 justify="center")
            return
        if w < 12 or h < 12:
            self._need_fit = True
            return
        im = self._rot()
        z = max(0.01, min(40.0, self._z))
        vw, vh = w / z, h / z
        x0 = self._cx - vw / 2.0
        y0 = self._cy - vh / 2.0
        if vw < im.width:
            x0 = min(max(0.0, x0), im.width - vw)
        else:
            x0 = (im.width - vw) / 2.0
        if vh < im.height:
            y0 = min(max(0.0, y0), im.height - vh)
        else:
            y0 = (im.height - vh) / 2.0
        self._cx, self._cy = x0 + vw / 2.0, y0 + vh / 2.0
        out = Image.new("L", (int(w), int(h)), 235)
        ix0, iy0 = max(0, int(x0)), max(0, int(y0))
        ix1 = min(im.width, int(x0 + vw) + 1)
        iy1 = min(im.height, int(y0 + vh) + 1)
        if ix1 > ix0 and iy1 > iy0:
            sub = im.crop((ix0, iy0, ix1, iy1))
            tw = max(1, int(round(sub.width * z)))
            th = max(1, int(round(sub.height * z)))
            sub = sub.resize((tw, th), Image.LANCZOS)
            out.paste(sub, (int(round((ix0 - x0) * z)), int(round((iy0 - y0) * z))))
        self._ph = ImageTk.PhotoImage(out)
        self.create_image(w // 2, h // 2, image=self._ph)
        self.create_text(6, 5, anchor="nw", text="%d%%" % round(z * 100),
                         fill="#666", font=("Consolas", 8))
        if self._ang:
            self.create_text(w - 6, 5, anchor="ne", text="%d°" % self._ang,
                             fill="#666", font=("Consolas", 8))

    def _on_config(self, e=None):
        if self._need_fit or self._src is None:
            self._need_fit = False
            self.fit()
        else:
            self._render()


class CurveEditor(tk.Canvas):
    """可打点拖拽的曲线；背景有网格、对角参考线、实时光圈直方图"""

    PAD_L, PAD_R, PAD_T, PAD_B = 34, 12, 12, 30

    def __init__(self, master, key, color, on_change=None, w=452, h=268):
        super().__init__(master, width=w, height=h, bg="white",
                         highlightthickness=1, highlightbackground="#c8c8c8")
        self.key = key
        self.color = color
        self.on_change = on_change
        self.points = [[0, 0], [255, 255]]
        self.hist = None
        self._drag = None
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._delete_at)
        self.bind("<Button-3>", self._delete_at)
        self.bind("<Configure>", lambda e: self.redraw())

    # --- 坐标换算
    def _plot(self):
        w = int(self["width"])
        h = int(self["height"])
        return (self.PAD_L, self.PAD_T, w - self.PAD_R, h - self.PAD_B)

    def _to_px(self, x, y):
        l, t, r, b = self._plot()
        return (l + x / 255.0 * (r - l), b - y / 255.0 * (b - t))

    def _to_val(self, px, py):
        l, t, r, b = self._plot()
        x = (px - l) / max(1, (r - l)) * 255.0
        y = (b - py) / max(1, (b - t)) * 255.0
        return max(0.0, min(255.0, x)), max(0.0, min(255.0, y))

    # --- 数据
    def set_points(self, pts):
        pts = sorted([[float(a), float(b)] for a, b in pts], key=lambda p: p[0])
        if not pts:
            pts = [[0, 0], [255, 255]]
        pts[0][0] = 0.0
        pts[-1][0] = 255.0
        self.points = pts
        self.redraw()

    def points_from_lut(self, lut, n=9):
        if not lut:
            return [[0, 0], [255, 255]]
        pts = []
        for i in range(n):
            x = round(i * 255.0 / (n - 1))
            pts.append([x, lut[x]])
        return pts

    def build_lut(self):
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        n = len(xs)
        if n == 1:
            return [int(round(ys[0]))] * 256
        h = [max(1e-6, xs[i + 1] - xs[i]) for i in range(n - 1)]
        d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
        m = [0.0] * n
        m[0], m[-1] = d[0], d[-1]
        for i in range(1, n - 1):
            if d[i - 1] * d[i] <= 0:
                m[i] = 0.0
            else:
                w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
                m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
        out = []
        k = 0
        for x in range(256):
            while k < n - 2 and x > xs[k + 1]:
                k += 1
            hh = h[k]
            tt = min(1.0, max(0.0, (x - xs[k]) / hh))
            t2, t3 = tt * tt, tt * tt * tt
            v = ((2 * t3 - 3 * t2 + 1) * ys[k] + (t3 - 2 * t2 + tt) * hh * m[k]
                 + (-2 * t3 + 3 * t2) * ys[k + 1] + (t3 - t2) * hh * m[k + 1])
            out.append(max(0, min(255, int(round(v)))))
        return out

    def set_hist(self, hist):
        self.hist = hist
        self.redraw()

    # --- 画
    def redraw(self):
        self.delete("all")
        l, t, r, b = self._plot()
        pw, ph = r - l, b - t
        if pw < 20 or ph < 20:
            return

        if self.hist:
            mx = max(self.hist) or 1
            for i in range(256):
                v = self.hist[i] / mx
                x0 = l + i / 256.0 * pw
                x1 = l + (i + 1) / 256.0 * pw
                y0 = b - v * ph
                self.create_rectangle(x0, y0, x1, b, fill="#e8eef2", outline="")

        for frac in (0.25, 0.5, 0.75):
            x = l + frac * pw
            y = b - frac * ph
            self.create_line(x, t, x, b, fill="#ececec")
            self.create_line(l, y, r, y, fill="#ececec")
        self.create_line(l, b, r, t, fill="#d8d8d8", dash=(4, 3))
        self.create_rectangle(l, t, r, b, outline="#bbbbbb")

        # 横轴色阶条
        for i in range(64):
            v = int(round(i / 63.0 * 255))
            self.create_rectangle(l + i * pw / 64.0, b + 4, l + (i + 1) * pw / 64.0 + 0.5, b + 16,
                                  fill="#%02x%02x%02x" % (v, v, v), outline="")
        self.create_rectangle(l, b + 4, r, b + 16, outline="#aaa")
        # 纵轴色阶条
        for i in range(64):
            v = int(round(i / 63.0 * 255))
            self.create_rectangle(6, b - (i + 1) * ph / 64.0, 17, b - i * ph / 64.0 + 0.5,
                                  fill="#%02x%02x%02x" % (v, v, v), outline="")
        self.create_rectangle(6, t, 17, b, outline="#aaa")

        for v in (0, 64, 128, 192, 255):
            x, y = self._to_px(v, v)
            self.create_text(l + v / 255.0 * pw, b + 22, text=str(v), fill="#888",
                             font=("Consolas", 7))

        lut = self.build_lut()
        pts_px = []
        for i in range(0, 256):
            pts_px += list(self._to_px(i, lut[i]))
        self.create_line(*pts_px, fill=self.color, width=2)

        for i, (x, y) in enumerate(self.points):
            px, py = self._to_px(x, y)
            rr = 5 if i else 4
            self.create_oval(px - rr, py - rr, px + rr, py + rr,
                             fill="white", outline=self.color, width=2)
        self.create_text(l + 4, t + 2, anchor="nw", text="输出", fill="#999",
                         font=("Microsoft YaHei", 7))
        self.create_text(r - 2, b + 22, anchor="e", text="输入", fill="#999",
                         font=("Microsoft YaHei", 7))

    # --- 交互
    def _nearest(self, px, py):
        best, bd = None, 1e9
        for i, (x, y) in enumerate(self.points):
            qx, qy = self._to_px(x, y)
            d = (qx - px) ** 2 + (qy - py) ** 2
            if d < bd:
                best, bd = i, d
        return best, math.sqrt(bd)

    def _press(self, e):
        i, dist = self._nearest(e.x, e.y)
        if dist <= 9 and i is not None:
            self._drag = i
            return
        x, y = self._to_val(e.x, e.y)
        pts = self.points
        k = 0
        while k < len(pts) and pts[k][0] < x:
            k += 1
        if k == 0:
            k = 1
        if k >= len(pts):
            k = len(pts) - 1
        if abs(pts[k - 1][0] - x) < 2.0 and k - 1 <= len(pts) - 1:
            self._drag = k - 1
        else:
            pts.insert(k, [x, y])
            self._drag = k
        self.redraw()
        self._changed()

    def _motion(self, e):
        if self._drag is None:
            return
        i = self._drag
        x, y = self._to_val(e.x, e.y)
        if i == 0:
            x = 0.0
        elif i == len(self.points) - 1:
            x = 255.0
        else:
            lo = self.points[i - 1][0] + 2
            hi = self.points[i + 1][0] - 2
            x = max(lo, min(hi, x))
        self.points[i][0] = x
        self.points[i][1] = y
        self.redraw()
        self._changed()

    def _release(self, e):
        self._drag = None

    def _delete_at(self, e):
        i, dist = self._nearest(e.x, e.y)
        if i is None or dist > 12 or i == 0 or i == len(self.points) - 1:
            return
        self.points.pop(i)
        self.redraw()
        self._changed()

    def _changed(self):
        if self.on_change:
            self.on_change(self.key, self.build_lut())


# ------------------------------------------------------------------ 主窗口
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("蓝晒出片工具 v6  ·  三色分离 / 全通道黑白 / 自定义四格")
        self.geometry("1260x900")
        self.minsize(1120, 780)

        self.cfg = eng.load_config()
        try:
            eng.apply_config(self.cfg)
        except ValueError as e:
            messagebox.showerror("设置有问题", "%s\n\n先按默认 A3 打开。" % e)
            self.cfg = dict(eng.DEFAULT_CFG)
            eng.apply_config(self.cfg)
        eng.clear_overrides()

        self.q = queue.Queue()
        self.paths = [None, None, None, None]
        self._cache = {}
        self._hist = {}
        self._preview_job = None
        self._preview_busy = False
        self._tk_img = None
        self._exporting = False
        self._editing = "C"

        self._build_vars()
        self._build_ui()
        self._refresh_rows()
        self._load_curves_into_editor()
        self.after(80, self._poll)
        self._schedule_preview(immediate=True)
        self.log("就绪。左边是四格预览和输出目录，右边四个标签页：内容 / 尺寸 / 曲线 / 出片。")

    # ------------------------------------------------------------ 变量
    def _build_vars(self):
        c = self.cfg
        self.mode = tk.StringVar(value="tri")
        self.p4 = tk.StringVar(value=P4_LAB.get(c.get("第4格", "gray"), "全通道黑白图像"))
        self.letters = [tk.StringVar(value=v) for v in ("C", "M", "Y", "G")]
        self.photo_txt = [tk.StringVar(value="（未选）") for _ in range(4)]
        self.rot = [tk.StringVar(value="自动") for _ in range(4)]

        self.outdir = tk.StringVar(value=c.get("输出目录") or os.path.join(HERE, "底片"))
        self.outdir_txt = tk.StringVar(value="")
        self.dpi = tk.StringVar(value="600")
        self.fmt = tk.StringVar(value="tiff")
        self.fit = tk.StringVar(value="cover")
        self.bg = tk.StringVar(value=c.get("背景", "white"))
        self.mirror = tk.BooleanVar(value=True)

        paper = c.get("纸张", "A3")
        try:
            if isinstance(paper, str) and paper.upper() in eng.PAPERS:
                nm = paper.upper()
            else:
                nm = std_name(float(paper[0]), float(paper[1]))
        except Exception:
            nm = CUSTOM
        self.v_paper = tk.StringVar(value=LABEL_OF_NAME.get(nm, CUSTOM))
        self.v_page_w = tk.StringVar(value="297")
        self.v_page_h = tk.StringVar(value="420")
        self.v_cols = tk.StringVar(value=str(c.get("列", 2)))
        self.v_rows = tk.StringVar(value=str(c.get("行", 2)))
        self.v_pw = tk.StringVar(value="%g" % float(c.get("版面宽", 135.0)))
        self.v_ph = tk.StringVar(value="%g" % float(c.get("版面高", 195.0)))
        self.v_iw = tk.StringVar(value="%g" % float(c.get("图像宽", 125.0)))
        self.v_ih = tk.StringVar(value="%g" % float(c.get("图像高", 176.0)))
        self.v_bw = tk.StringVar(value="5")
        self.v_bh = tk.StringVar(value="9.5")
        self.v_src = tk.StringVar(value="panel")
        self.v_geo = tk.StringVar(value="")
        self.v_panel = tk.StringVar(
            value=LABEL_OF_NAME.get(std_name(float(c.get("版面宽", 135.0)),
                                             float(c.get("版面高", 195.0))), CUSTOM))
        self.v_img = tk.StringVar(
            value=LABEL_OF_NAME.get(std_name(float(c.get("图像宽", 125.0)),
                                             float(c.get("图像高", 176.0))), CUSTOM))
        self.v_bleed = tk.StringVar(value=CUSTOM)
        self.v_band = tk.StringVar(
            value="黑底白标" if str(c.get("出血底", "black")).lower() in ("black", "黑") else "白底黑标")
        for lab, (w, h) in BLEED_ITEMS:
            if abs(w - float(c.get("版面宽", 135)) + float(c.get("图像宽", 125))) < 9 and \
               abs(h - float(c.get("版面高", 195)) + float(c.get("图像高", 176))) < 19:
                pass
        self.curve_state = {k: tk.StringVar(value="") for k in ("C", "M", "Y", "MONO")}
        self.curve_panel_txt = tk.StringVar(value="1")
        self._pools = {}
        self.preset_name = tk.StringVar(value=c.get("曲线预设") or "（跟随文件）")

    # ------------------------------------------------------------ 界面
    def _build_ui(self):
        root = ttk.Frame(self, padding=8)
        root.pack(fill="both", expand=True)
        left = ttk.Frame(root)
        left.pack(side="left", fill="y")
        right = ttk.Frame(root)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))

        box = ttk.LabelFrame(left, text="四格预览", padding=6)
        box.pack(fill="x")
        tb = ttk.Frame(box)
        tb.pack(fill="x", pady=(0, 4))
        ttk.Button(tb, text="－", width=3,
                   command=lambda: self.canvas.zoom(1 / 1.4)).pack(side="left")
        ttk.Button(tb, text="＋", width=3,
                   command=lambda: self.canvas.zoom(1.4)).pack(side="left", padx=(2, 6))
        ttk.Button(tb, text="适应", width=5,
                   command=lambda: self.canvas.fit()).pack(side="left")
        ttk.Button(tb, text="旋转", width=5,
                   command=lambda: self.canvas.rotate(90)).pack(side="left", padx=4)
        ttk.Button(tb, text="整图预览", command=self.show_full).pack(side="right")
        self.canvas = ZoomCanvas(box, 400, 560)
        self.canvas.pack()
        self.canvas.set_message("正在生成预览…")

        # 输出目录（显眼，随时能改）
        od = ttk.LabelFrame(left, text="输出文件夹", padding=6)
        od.pack(fill="x", pady=(8, 4))
        self.lbl_outdir = ttk.Label(od, textvariable=self.outdir_txt, width=44,
                                    anchor="w", foreground="#0a6")
        self.lbl_outdir.pack(side="left")
        ttk.Button(od, text="改…", width=5, command=self.pick_outdir).pack(side="right", padx=(4, 0))
        ttk.Button(od, text="打开", width=6, command=self.open_outdir).pack(side="right")
        self._refresh_outdir_text()

        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=(4, 4))
        self.btn_export = ttk.Button(bar, text="开始出片", command=self.do_export)
        self.btn_export.pack(side="left")
        ttk.Button(bar, text="刷新预览",
                   command=lambda: self._schedule_preview(True)).pack(side="left", padx=6)

        self.progress = ttk.Progressbar(left, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 6))

        lg = ttk.LabelFrame(left, text="日志", padding=4)
        lg.pack(fill="both", expand=True)
        self.logbox = tk.Text(lg, height=9, width=52, wrap="word",
                              font=("Consolas", 9), state="disabled")
        sb = ttk.Scrollbar(lg, command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=sb.set)
        self.logbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        self.tab_content = ttk.Frame(nb, padding=10)
        self.tab_size = ttk.Frame(nb, padding=10)
        self.tab_curve = ttk.Frame(nb, padding=6)
        self.tab_out = ttk.Frame(nb, padding=10)
        nb.add(self.tab_content, text="  1 · 内容  ")
        nb.add(self.tab_size, text="  2 · 尺寸  ")
        nb.add(self.tab_curve, text="  3 · 曲线  ")
        nb.add(self.tab_out, text="  4 · 出片  ")
        self._build_content_tab()
        self._build_size_tab()
        self._build_curve_tab()
        self._build_out_tab()

    # ------------------------------------------------------------ 内容页
    def _build_content_tab(self):
        f = self.tab_content
        ttk.Label(f, text="想做哪一种？", font=("Microsoft YaHei", 11, "bold")).grid(
            row=0, column=0, columnspan=7, sticky="w")
        for i, (val, txt) in enumerate([
                ("tri", "① 一张照片 → 三色蓝晒（C / M / Y）+ 第4格"),
                ("multi", "② 四张照片 → 各出一张全通道黑白（一图一格）"),
                ("plan", "③ 自定义：每一格放什么都自己定")]):
            ttk.Radiobutton(f, text=txt, value=val, variable=self.mode,
                            command=self._on_mode_change).grid(
                row=1 + i, column=0, columnspan=7, sticky="w", pady=2)

        ttk.Separator(f, orient="horizontal").grid(row=5, column=0, columnspan=7,
                                                   sticky="ew", pady=8)
        ttk.Label(f, text="每一格的内容", font=("Microsoft YaHei", 10, "bold")).grid(
            row=6, column=0, columnspan=7, sticky="w")
        self.rows = []
        for i in range(4):
            r = ttk.Frame(f)
            r.grid(row=7 + i, column=0, columnspan=7, sticky="w", pady=3)
            ttk.Label(r, text="格%d" % (i + 1), width=5,
                      font=("Microsoft YaHei", 9, "bold")).pack(side="left")
            cb = ttk.Combobox(r, textvariable=self.letters[i], width=16, state="readonly",
                              values=[lab for _, lab in LETTER_LABEL])
            cb.pack(side="left", padx=(0, 8))
            cb.bind("<<ComboboxSelected>>", lambda e, k=i: self._on_letter_change(k))
            lab = ttk.Label(r, text="照片：", width=5)
            lab.pack(side="left")
            ttk.Label(r, textvariable=self.photo_txt[i], width=24, relief="sunken",
                      anchor="w", padding=(4, 1)).pack(side="left")
            btn = ttk.Button(r, text="选图…", width=6, command=lambda k=i: self.pick_photo(k))
            btn.pack(side="left", padx=3)
            clr = ttk.Button(r, text="清空", width=5, command=lambda k=i: self.clear_photo(k))
            clr.pack(side="left")
            ttk.Label(r, text=" 旋转").pack(side="left")
            rc = ttk.Combobox(r, textvariable=self.rot[i], width=11, state="readonly",
                              values=ROT_LABEL)
            rc.pack(side="left", padx=(2, 0))
            rc.bind("<<ComboboxSelected>>", lambda e, k=i: self.on_rot(k))
            self.rows.append((cb, lab, btn, clr, rc))

        ttk.Label(f, text="第4格（①模式用）：").grid(row=11, column=0, sticky="w", pady=(10, 0))
        self.cb_p4 = ttk.Combobox(f, textvariable=self.p4, width=22, state="readonly",
                                  values=[lab for _, lab in P4_LABEL])
        self.cb_p4.grid(row=11, column=1, columnspan=2, sticky="w", pady=(10, 0))
        self.cb_p4.bind("<<ComboboxSelected>>", lambda e: self._on_p4_change())

        bb = ttk.Frame(f)
        bb.grid(row=12, column=0, columnspan=7, sticky="w", pady=(10, 0))
        ttk.Button(bb, text="整图预览（看底片实际样子）",
                   command=self.show_full).pack(side="left")
        self.lbl_plan = ttk.Label(bb, text="", foreground="#0a6")
        self.lbl_plan.pack(side="left", padx=12)

        ttk.Label(f, foreground="#777", wraplength=680, justify="left",
                  text="C/M/Y 是一张照片拆出来的三个通道，要三层叠印在同一张纸上；"
                       "G 是全通道黑白，单独晒一张；T/D/P 是测试靶，不贴照片；B 留白。\n"
                       "横拍的照片会自动转 90°；“自动”不放心就手动选一个角度，预览会立刻跟着转。").grid(
            row=13, column=0, columnspan=7, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------ 尺寸页
    def _build_size_tab(self):
        f = self.tab_size
        ttk.Label(f, text="纸张与版面（单位 mm）",
                  font=("Microsoft YaHei", 11, "bold")).grid(row=0, column=0, columnspan=7,
                                                            sticky="w")

        def row(r, title, combo_var, values, cb_attr, ew, eh, hint=""):
            ttk.Label(f, text=title).grid(row=r, column=0, sticky="e", pady=3)
            cb = ttk.Combobox(f, textvariable=combo_var, width=16, state="readonly",
                              values=values)
            setattr(self, "cb_" + cb_attr, cb)
            cb.grid(row=r, column=1, columnspan=2, sticky="w")
            cb.bind("<<ComboboxSelected>>", lambda e: self._on_size_preset(cb_attr))
            ttk.Label(f, text="宽").grid(row=r, column=3, sticky="e")
            e1 = ttk.Entry(f, textvariable=ew, width=7)
            e1.grid(row=r, column=4, sticky="w")
            ttk.Label(f, text="高").grid(row=r, column=5, sticky="w")
            e2 = ttk.Entry(f, textvariable=eh, width=7)
            e2.grid(row=r, column=6, sticky="w")
            if hint:
                ttk.Label(f, text=hint, foreground="#888").grid(row=r, column=7, sticky="w",
                                                               padx=(8, 0))
            return e1, e2

        self.e_page_w, self.e_page_h = row(1, "纸张", self.v_paper, SIZE_LABELS + [CUSTOM],
                                          "paper", self.v_page_w, self.v_page_h)
        ttk.Label(f, text="列 x 行").grid(row=2, column=0, sticky="e", pady=3)
        e = ttk.Frame(f)
        e.grid(row=2, column=1, columnspan=5, sticky="w")
        ttk.Combobox(e, textvariable=self.v_cols, width=4, state="readonly",
                     values=["1", "2", "3"]).pack(side="left")
        ttk.Label(e, text="x").pack(side="left", padx=4)
        ttk.Combobox(e, textvariable=self.v_rows, width=4, state="readonly",
                     values=["1", "2", "3"]).pack(side="left")

        ttk.Separator(f, orient="horizontal").grid(row=3, column=0, columnspan=7,
                                                    sticky="ew", pady=7)
        self.e_pw, self.e_ph = row(4, "版面", self.v_panel, SIZE_LABELS + [CUSTOM],
                                   "panel", self.v_pw, self.v_ph, "图像 + 2×出血")
        self.e_iw, self.e_ih = row(5, "图像", self.v_img, SIZE_LABELS + [CUSTOM],
                                   "image", self.v_iw, self.v_ih, "画面本身")
        self.e_bw, self.e_bh = row(6, "出血", self.v_bleed, BLEED_LABELS + [CUSTOM],
                                   "bleed", self.v_bw, self.v_bh, "四周余量")

        ttk.Separator(f, orient="horizontal").grid(row=7, column=0, columnspan=7,
                                                    sticky="ew", pady=7)
        ttk.Label(f, text="出血区").grid(row=8, column=0, sticky="e")
        bf = ttk.Frame(f)
        bf.grid(row=8, column=1, columnspan=6, sticky="w")
        ttk.Radiobutton(bf, text="黑底白标（挡住紫外，纸边干净，标记晒得出来）",
                        value="黑底白标", variable=self.v_band,
                        command=self._on_band).pack(side="left")
        ttk.Radiobutton(bf, text="白底黑标", value="白底黑标", variable=self.v_band,
                        command=self._on_band).pack(side="left", padx=(14, 0))

        ttk.Radiobutton(f, text="按版面算出血（改版面，出血自动跟着变）", value="panel",
                        variable=self.v_src, command=self._on_src).grid(
            row=9, column=0, columnspan=7, sticky="w", pady=(8, 0))
        ttk.Radiobutton(f, text="按出血算版面（改图像或出血，版面自动跟着变）", value="bleed",
                        variable=self.v_src, command=self._on_src).grid(
            row=10, column=0, columnspan=7, sticky="w")

        ttk.Label(f, textvariable=self.v_geo, foreground="#0a6", wraplength=760,
                  justify="left").grid(row=11, column=0, columnspan=7, sticky="w",
                                       pady=(10, 6))
        bbb = ttk.Frame(f)
        bbb.grid(row=12, column=0, columnspan=7, sticky="w")
        ttk.Button(bbb, text="应用并保存到设置.json", command=self.save_size).pack(side="left")
        ttk.Button(bbb, text="A3 默认", command=self.reset_size).pack(side="left", padx=8)
        ttk.Button(bbb, text="按这张纸自动缩一版",
                   command=self.fit_to_paper).pack(side="left")
        ttk.Label(f, foreground="#777", wraplength=760, justify="left",
                  text="纸张 / 版面 / 图像都能从 A0–A6、B0–B6、C0–C6 里直接选；选“自定义”才手填。"
                       "选标准尺寸会自动填好并锁住。").grid(
            row=13, column=0, columnspan=7, sticky="w", pady=(10, 0))

        for v in (self.v_iw, self.v_ih, self.v_pw, self.v_ph, self.v_bw, self.v_bh,
                  self.v_page_w, self.v_page_h):
            v.trace_add("write", lambda *a: self._recalc())
        self._on_paper(initial=True)

    # ------------------------------------------------------------ 曲线页
    def _build_curve_tab(self):
        f = self.tab_curve
        top = ttk.Frame(f)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, text="曲线预设").pack(side="left")
        self.cb_preset = ttk.Combobox(top, textvariable=self.preset_name, width=16,
                                      state="readonly")
        self.cb_preset.pack(side="left", padx=4)
        self.cb_preset.bind("<<ComboboxSelected>>", lambda e: self.apply_preset())
        ttk.Button(top, text="保存为预设…", command=self.save_preset_dialog).pack(side="left")
        ttk.Button(top, text="导入…", width=6, command=self.import_preset).pack(side="left", padx=4)
        ttk.Button(top, text="恢复默认", command=self.reset_curves).pack(side="left")

        sel = ttk.Frame(f)
        sel.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 4))
        self.chan_btns = {}
        for k in ("C", "M", "Y", "MONO"):
            b = tk.Button(sel, text=CH_NAME[k], font=("Microsoft YaHei", 9, "bold"),
                          fg=CH_COLOR[k], relief="raised", bd=2, padx=8, pady=2,
                          command=lambda kk=k: self.select_channel(kk))
            b.pack(side="left", padx=(0, 6))
            self.chan_btns[k] = b
        self.lbl_curve_state = ttk.Label(sel, textvariable=self.curve_state["C"])
        self.lbl_curve_state.pack(side="left", padx=8)

        self.editor = CurveEditor(f, "C", CH_COLOR["C"], on_change=self._on_curve_change)
        self.editor.grid(row=2, column=0, sticky="nw")

        pv = ttk.LabelFrame(f, text="正相预览", padding=4)
        pv.grid(row=2, column=1, sticky="nw", padx=(10, 0))
        sel2 = ttk.Frame(pv)
        sel2.pack(fill="x", pady=(0, 4))
        ttk.Label(sel2, text="看第").pack(side="left")
        cbp = ttk.Combobox(sel2, textvariable=self.curve_panel_txt, width=3,
                           state="readonly", values=["1", "2", "3", "4"])
        cbp.pack(side="left", padx=2)
        cbp.bind("<<ComboboxSelected>>", lambda e: self._update_hist())
        ttk.Label(sel2, text="格的照片").pack(side="left")
        self.pos_cv = ZoomCanvas(pv, 236, 300)
        self.pos_cv.pack()
        self.pos_cv.set_message("第1格没有照片\n换一格看看")

        bar = ttk.Frame(f)
        bar.grid(row=3, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Button(bar, text="这条改回线性", command=self.reset_one).pack(side="left")
        ttk.Button(bar, text="选曲线文件…", command=lambda: self.pick_lut(self._editing)).pack(
            side="left", padx=6)
        ttk.Button(bar, text="清空这条", command=lambda: self.clear_lut(self._editing)).pack(
            side="left")
        ttk.Label(bar, foreground="#777",
                  text="　拖动圆点；空白处点击加点；双击 / 右键删点").pack(side="left")

        ttk.Label(f, foreground="#777", wraplength=780, justify="left",
                  text="灰虚线 = 不校准。彩色线 = 这条通道实际用的曲线，越往左上底片越亮、印出来越浅。\n"
                       "浅蓝背景是当前照片这一通道的直方图，跟着照片和旋转实时变。\n"
                       "MONO 只作用在第4格“全通道黑白图像”，其他选项不受它影响。").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.cb_preset.configure(values=self._preset_values())
        self._refresh_curve_state()

    # ------------------------------------------------------------ 出片页
    def _build_out_tab(self):
        f = self.tab_out
        ttk.Label(f, text="输出设置", font=("Microsoft YaHei", 11, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text="输出文件夹").grid(row=1, column=0, sticky="e", pady=4)
        ttk.Entry(f, textvariable=self.outdir, width=48).grid(row=1, column=1, columnspan=2,
                                                              sticky="w")
        ttk.Button(f, text="选择文件夹…", command=self.pick_outdir).grid(row=1, column=3, sticky="w")

        ttk.Label(f, text="分辨率").grid(row=2, column=0, sticky="e", pady=4)
        df = ttk.Frame(f)
        df.grid(row=2, column=1, sticky="w")
        cbd = ttk.Combobox(df, textvariable=self.dpi, width=8, state="readonly",
                           values=["300", "600", "1200"])
        cbd.pack(side="left")
        ttk.Label(df, text="dpi").pack(side="left", padx=(4, 0))
        cbd.bind("<<ComboboxSelected>>", lambda e: self._on_dpi())
        ttk.Label(f, text="文件格式").grid(row=2, column=2, sticky="e")
        cbf = ttk.Combobox(f, textvariable=self.fmt, width=8, state="readonly",
                           values=["tiff", "png"])
        cbf.grid(row=2, column=3, sticky="w")
        cbf.bind("<<ComboboxSelected>>", lambda e: self._update_out_summary())

        ttk.Label(f, text="比例不符时").grid(row=3, column=0, sticky="e", pady=4)
        ttk.Combobox(f, textvariable=self.fit, width=12, state="readonly",
                     values=["cover", "contain"]).grid(row=3, column=1, sticky="w")
        ttk.Label(f, text="透明背景压成").grid(row=3, column=2, sticky="e")
        ttk.Combobox(f, textvariable=self.bg, width=8, state="readonly",
                     values=["white", "black"]).grid(row=3, column=3, sticky="w")

        ttk.Checkbutton(f, text="水平镜像（药膜面朝纸时必须勾选）",
                        variable=self.mirror).grid(row=4, column=0, columnspan=4,
                                                    sticky="w", pady=(6, 2))
        ttk.Label(f, foreground="#777", wraplength=660, justify="left",
                  text="cover = 铺满后裁掉多余（不留白边）；contain = 整张塞进去，补白边。\n"
                       "透明背景压白 = 透明处不晒（纸留白）；压黑 = 透明处全晒（深蓝）。"
                       "带透明的 PNG 若出现层纹，换另一种底色再出一次。").grid(
            row=5, column=0, columnspan=4, sticky="w", pady=(8, 12))
        ttk.Separator(f, orient="horizontal").grid(row=6, column=0, columnspan=4,
                                                    sticky="ew", pady=6)
        self.lbl_out_summary = ttk.Label(f, text="", wraplength=660, justify="left")
        self.lbl_out_summary.grid(row=7, column=0, columnspan=4, sticky="w")
        ttk.Button(f, text="开始出片", command=self.do_export).grid(row=8, column=0,
                                                                    sticky="w", pady=10)

    # ------------------------------------------------------------ 内容逻辑
    def _on_mode_change(self):
        self._refresh_rows()
        self._schedule_preview(True)

    def _on_letter_change(self, i):
        self._refresh_rows()
        self._schedule_preview(True)

    def _on_p4_change(self):
        self._refresh_rows()
        self._schedule_preview(True)

    def on_rot(self, i):
        self._schedule_preview(True)

    def letter_of(self, i):
        m = self.mode.get()
        if m == "tri":
            if i < 3:
                return ("C", "M", "Y")[i]
            return eng.SPARE_TO_LETTER.get(P4_CODE.get(self.p4.get(), "gray"), "G")
        if m == "multi":
            return "G"
        return LETTER_OF_LABEL.get(self.letters[i].get(), "B")

    def _refresh_rows(self):
        m = self.mode.get()
        for i, (cb, lab, btn, clr, rc) in enumerate(self.rows):
            if m == "tri":
                cb.configure(state="disabled")
                code = ("C", "M", "Y")[i] if i < 3 else eng.SPARE_TO_LETTER.get(
                    P4_CODE.get(self.p4.get(), "gray"), "G")
                self.letters[i].set(LABEL_OF_LETTER[code])
                need = (i == 0)
                btn.configure(state="normal" if need else "disabled")
                clr.configure(state="normal" if need else "disabled")
                rc.configure(state="readonly" if need else "disabled")
                lab.configure(text="照片：" if need else "同格1")
            elif m == "multi":
                cb.configure(state="disabled")
                self.letters[i].set(LABEL_OF_LETTER["G"])
                btn.configure(state="normal")
                clr.configure(state="normal")
                rc.configure(state="readonly")
                lab.configure(text="照片：")
            else:
                cb.configure(state="readonly")
                need = self.letter_of(i) in ("C", "M", "Y", "G")
                btn.configure(state="normal" if need else "disabled")
                clr.configure(state="normal" if need else "disabled")
                rc.configure(state="readonly" if need else "disabled")
                lab.configure(text="照片：" if need else "不需要")
        self.cb_p4.configure(state="readonly" if m == "tri" else "disabled")
        self._update_plan_label()
        self._update_out_summary()

    def _update_plan_label(self):
        try:
            plan, srcs, _ = self.build_plan(preview=True)
            self.lbl_plan.configure(text="当前计划：%s      用图 %d 张"
                                         % (eng.plan_desc(plan), len(srcs)))
        except Exception as e:
            self.lbl_plan.configure(text="计划有问题：%s" % e)

    def _on_dpi(self):
        """选完分辨率立刻生效并写到设置.json，不用再点别的"""
        self._update_out_summary()
        try:
            self.cfg["dpi"] = int(self.dpi.get())
            eng.save_config(self.cfg)
        except Exception:
            pass
        px = int(round(eng.PAGE_W / 25.4 * int(self.dpi.get())))
        py = int(round(eng.PAGE_H / 25.4 * int(self.dpi.get())))
        self.log("分辨率已设为 %s dpi —— A3 整页 %d x %d 像素" % (self.dpi.get(), px, py))

    def _update_out_summary(self):
        try:
            self.lbl_out_summary.configure(
                text="将输出到：%s\n%s dpi · %s · 每格 %g x %g mm，%dx%d 格"
                % (self.outdir.get(), self.dpi.get(), self.fmt.get(),
                   eng.IMG_W, eng.IMG_H, eng.COLS, eng.ROWS))
        except Exception:
            pass

    def _refresh_outdir_text(self):
        p = self.outdir.get()
        self.outdir_txt.set(p if len(p) <= 46 else "…" + p[-45:])

    def pick_photo(self, i):
        p = filedialog.askopenfilename(
            title="选照片（第 %d 格）" % (i + 1),
            filetypes=[("图片", "*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp"),
                       ("所有文件", "*.*")])
        if not p:
            return
        self.paths[i] = p
        self.photo_txt[i].set(os.path.basename(p))
        self._cache.pop(p, None)
        self._hist.clear()
        self._refresh_rows()
        self._schedule_preview(True)

    def clear_photo(self, i):
        self.paths[i] = None
        self.photo_txt[i].set("（未选）")
        self._hist.clear()
        self._refresh_rows()
        self._schedule_preview(True)

    # ------------------------------------------------------------ 计划
    def _auto_rot(self, path):
        """横着的照片、目标格子是竖的 -> 自动转 90°"""
        try:
            w, h = self._load(path).size
        except Exception:
            return 0
        return 90 if (w > h) != (eng.IMG_W > eng.IMG_H) else 0

    def _rot_of(self, i, path):
        lab = self.rot[i].get()
        if lab == "自动":
            return self._auto_rot(path)
        return ROT_DEG.get(lab, 0)

    def build_plan(self, preview=False):
        plan, srcs, rots = [], [], []

        def add(path, rot):
            key = (path, rot)
            if key not in srcs:
                srcs.append(key)
            return srcs.index(key)

        for i in range(4):
            letter = self.letter_of(i)
            if letter in ("C", "M", "Y", "G"):
                path = self.paths[0] if self.mode.get() == "tri" else self.paths[i]
                if path is None:
                    if not preview:
                        raise UserError("第 %d 格还没有选照片。" % (i + 1))
                    path = "__demo__"
                rot = self._rot_of(0 if self.mode.get() == "tri" else i, path)
                plan.append(letter + str(add(path, rot)))
            else:
                plan.append(letter)
        if not srcs and not preview:
            raise UserError("还没有选照片。")
        return plan, srcs, rots

    def _load(self, path):
        if path == "__demo__":
            return eng.make_demo_image()
        if path not in self._cache:
            im = Image.open(path)
            im.load()
            self._cache[path] = im
        return self._cache[path]

    # ------------------------------------------------------------ 预览 & 直方图
    def _schedule_preview(self, immediate=False):
        if self._preview_job:
            try:
                self.after_cancel(self._preview_job)
            except Exception:
                pass
        self._preview_job = self.after(20 if immediate else 420, self._start_preview)

    def _start_preview(self):
        self._preview_job = None
        if self._preview_busy:
            self._schedule_preview()
            return
        self._preview_busy = True
        dpi = 50
        try:
            plan, srcs, _ = self.build_plan(preview=True)
        except Exception as e:
            self._preview_busy = False
            self.log("预览失败：%s" % e)
            return
        fit, bg = self.fit.get(), self.bg.get()
        mirror = self.mirror.get()

        def work():
            try:
                pool = [eng.prepare_photo(self._load(p), dpi, fit, bg, r) for p, r in srcs]
                sheet = eng.compose_plan(pool, dpi, plan, mirror)
                self.q.put(("preview", sheet))
                pools = {}
                for pi, code in enumerate(plan):
                    if code and code[0] in "CMYG":
                        try:
                            pools[pi] = pool[int(code[1:])]
                        except Exception:
                            pass
                self.q.put(("pools", pools))
            except Exception:
                self.q.put(("log", "预览出错：\n" + traceback.format_exc()))
            finally:
                self.q.put(("preview_done", None))

        threading.Thread(target=work, daemon=True).start()

    def _show_preview(self, sheet):
        self._tk_img = sheet
        self.canvas.set_image(sheet.convert("L"), keep=True)

    def show_full(self):
        """整图预览：按 110dpi 拼一张，看旋转、标记、字是不是都到位"""
        win = tk.Toplevel(self)
        win.title("整图预览  ·  底片实际样子（含旋转）")
        barw = ttk.Frame(win)
        barw.pack(fill="x", padx=8, pady=(8, 0))
        ttk.Button(barw, text="－", width=3,
                   command=lambda: cv.zoom(1 / 1.4)).pack(side="left")
        ttk.Button(barw, text="＋", width=3,
                   command=lambda: cv.zoom(1.4)).pack(side="left", padx=(2, 6))
        ttk.Button(barw, text="适应", width=5,
                   command=lambda: cv.fit()).pack(side="left")
        ttk.Button(barw, text="旋转", width=5,
                   command=lambda: cv.rotate(90)).pack(side="left", padx=6)
        ttk.Label(barw, foreground="#777",
                  text="滚轮缩放 · 按住拖动平移 · 双击回到适应").pack(side="left", padx=8)
        cv = ZoomCanvas(win, 740, 1000, bg="#dddddd")
        cv.pack(padx=8, pady=8)
        cv.set_message("正在拼图…")
        try:
            plan, srcs, _ = self.build_plan(preview=True)
        except Exception as e:
            cv.delete("all")
            cv.create_text(370, 523, text="出错了：%s" % e, fill="#a00")
            return
        fit, bg, mirror = self.fit.get(), self.bg.get(), self.mirror.get()

        def work():
            try:
                pool = [eng.prepare_photo(self._load(p), 110, fit, bg, r) for p, r in srcs]
                self.q.put(("full", (win, cv, eng.compose_plan(pool, 110, plan, mirror))))
            except Exception:
                self.q.put(("log", "整图预览失败：\n" + traceback.format_exc()))

        threading.Thread(target=work, daemon=True).start()

    def _show_full(self, win, cv, sheet):
        win._img = sheet
        cv.set_image(sheet.convert("L"))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "preview":
                    self._show_preview(payload)
                elif kind == "pools":
                    self._pools = payload
                    self._update_hist()
                elif kind == "full":
                    self._show_full(*payload)
                elif kind == "preview_done":
                    self._preview_busy = False
                elif kind == "log":
                    self.log(payload)
                elif kind == "export_done":
                    self._export_finished(payload)
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def _update_hist(self):
        src = getattr(self, "_pools", {}).get(self._panel_idx())
        if src is None:
            try:
                self.editor.set_hist([])
            except Exception:
                pass
            self.pos_cv.set_message("第%d格没有照片\n换一格看看" % (self._panel_idx() + 1))
            return
        ch = CH_FROM_PHOTO[self._editing]
        g = ImageOps.grayscale(src) if ch is None else src.getchannel(ch)
        self.editor.set_hist(ImageOps.invert(g).histogram())
        self._update_pos()

    def _panel_idx(self):
        try:
            return max(0, min(3, int(self.curve_panel_txt.get()) - 1))
        except Exception:
            return 0

    def _update_pos(self):
        """曲线页右边的正相预览：这一格的照片套上当前曲线，看会晒成什么样"""
        src = getattr(self, "_pools", {}).get(self._panel_idx())
        if src is None:
            return
        try:
            ch = CH_FROM_PHOTO[self._editing]
            g = ImageOps.grayscale(src) if ch is None else src.getchannel(ch)
            lut = self.editor.build_lut()
            pos = ImageOps.invert(ImageOps.invert(g).point(lut))
            pos.thumbnail((380, 540), Image.LANCZOS)
            self._pos_img = pos
            self.pos_cv.set_image(pos, keep=True)
        except Exception:
            pass

    def log(self, s):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", s.rstrip() + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    # ------------------------------------------------------------ 尺寸
    def _on_src(self):
        self._apply_enable_states()
        self._recalc()

    def _on_paper(self, initial=False):
        hit = SIZE_BY_LABEL.get(self.v_paper.get())
        if hit:
            self.v_page_w.set("%g" % hit[1])
            self.v_page_h.set("%g" % hit[2])
        self._apply_enable_states()
        self._recalc()

    def _on_size_preset(self, which):
        var = {"paper": self.v_paper, "panel": self.v_panel, "image": self.v_img}[which]
        hit = SIZE_BY_LABEL.get(var.get())
        if hit:
            _, w, h = hit
            if which == "paper":
                self.v_page_w.set("%g" % w)
                self.v_page_h.set("%g" % h)
            elif which == "panel":
                self.v_src.set("panel")
                self.v_pw.set("%g" % w)
                self.v_ph.set("%g" % h)
            else:
                self.v_iw.set("%g" % w)
                self.v_ih.set("%g" % h)
        self._apply_enable_states()
        self._recalc()

    def _on_bleed_preset(self):
        hit = BLEED_BY_LABEL.get(self.v_bleed.get())
        if hit:
            self.v_src.set("bleed")
            self.v_bw.set("%g" % hit[0])
            self.v_bh.set("%g" % hit[1])
        self._apply_enable_states()
        self._recalc()

    def _on_band(self):
        self.cfg["出血底"] = "black" if self.v_band.get().startswith("黑") else "white"
        try:
            eng.apply_config(self.cfg)
            eng.save_config(self.cfg)
        except Exception as e:
            self.log("改不了出血底色：%s" % e)
            return
        self.log("出血区改成：%s" % self.v_band.get())
        self._schedule_preview(True)

    def _apply_enable_states(self):
        st = "disabled" if self.v_paper.get() in SIZE_BY_LABEL else "normal"
        self.e_page_w.configure(state=st)
        self.e_page_h.configure(state=st)

        from_bleed = self.v_src.get() == "bleed"
        st = "normal" if (self.v_panel.get() not in SIZE_BY_LABEL and not from_bleed) \
            else "disabled"
        self.e_pw.configure(state=st)
        self.e_ph.configure(state=st)

        st = "disabled" if self.v_img.get() in SIZE_BY_LABEL else "normal"
        self.e_iw.configure(state=st)
        self.e_ih.configure(state=st)

        from_panel = self.v_src.get() == "panel"
        st = "normal" if (self.v_bleed.get() not in BLEED_BY_LABEL and not from_panel) \
            else "disabled"
        self.e_bw.configure(state=st)
        self.e_bh.configure(state=st)

    def _paper_size(self):
        hit = SIZE_BY_LABEL.get(self.v_paper.get())
        if hit:
            return hit[1], hit[2]
        try:
            return float(self.v_page_w.get()), float(self.v_page_h.get())
        except ValueError:
            self.v_geo.set("纸张宽高要填数字")
            return None

    def _recalc(self):
        self._apply_enable_states()
        try:
            iw, ih = float(self.v_iw.get()), float(self.v_ih.get())
        except ValueError:
            self.v_geo.set("图像尺寸要填数字，例如 125 176")
            return
        if self.v_src.get() == "panel":
            try:
                pw, ph = float(self.v_pw.get()), float(self.v_ph.get())
            except ValueError:
                self.v_geo.set("版面尺寸要填数字，例如 135 195")
                return
            bw, bh = (pw - iw) / 2.0, (ph - ih) / 2.0
            self._set_silent(self.v_bw, "%g" % round(bw, 2))
            self._set_silent(self.v_bh, "%g" % round(bh, 2))
        else:
            try:
                bw, bh = float(self.v_bw.get()), float(self.v_bh.get())
            except ValueError:
                self.v_geo.set("出血尺寸要填数字，例如 5 9.5")
                return
            pw, ph = iw + 2 * bw, ih + 2 * bh
            self._set_silent(self.v_pw, "%g" % round(pw, 2))
            self._set_silent(self.v_ph, "%g" % round(ph, 2))

        paper = self._paper_size()
        if paper is None:
            return
        try:
            cols, rows = int(self.v_cols.get()), int(self.v_rows.get())
        except ValueError:
            cols, rows = 2, 2
        margin_x = (paper[0] - cols * pw) / 2.0
        band_y = (paper[1] - rows * ph) / 2.0
        warn = []
        if margin_x < 4:
            warn.append("左右留白 %.1fmm 太少（至少 4mm）" % margin_x)
        if band_y < 8:
            warn.append("上下留白 %.1fmm 太少（至少 8mm）" % band_y)
        if bw < 3:
            warn.append("左右出血 %.1fmm 太少（至少 3mm）" % bw)
        if bh < 5:
            warn.append("上下出血 %.1fmm 太少（至少 5mm）" % bh)
        msg = ("纸张 %g x %g · 每版 %g x %g · 图像 %g x %g · 出血 %g / %g\n"
               "留白：左右 %g mm，上下 %g mm · 比例 %.3f（建议 0.710）"
               % (paper[0], paper[1], pw, ph, iw, ih, bw, bh, margin_x, band_y, iw / ih))
        if warn:
            msg += "\n⚠ " + "；".join(warn)
        self.v_geo.set(msg)

    def _set_silent(self, var, val):
        if var.get() != val:
            var.set(val)

    def _collect_size(self):
        cfg = dict(self.cfg)
        hit = SIZE_BY_LABEL.get(self.v_paper.get())
        cfg["纸张"] = hit[0] if hit else [float(self.v_page_w.get()),
                                          float(self.v_page_h.get())]
        cfg["列"] = int(self.v_cols.get())
        cfg["行"] = int(self.v_rows.get())
        cfg["图像宽"] = float(self.v_iw.get())
        cfg["图像高"] = float(self.v_ih.get())
        cfg["版面宽"] = float(self.v_pw.get())
        cfg["版面高"] = float(self.v_ph.get())
        if self.v_src.get() == "bleed":
            cfg["出血宽"] = float(self.v_bw.get())
            cfg["出血高"] = float(self.v_bh.get())
        else:
            cfg["出血宽"] = cfg["出血高"] = None
        cfg["出血底"] = "black" if self.v_band.get().startswith("黑") else "white"
        return cfg

    def save_size(self):
        try:
            cfg = self._collect_size()
            eng.apply_config(cfg)
        except Exception as e:
            messagebox.showerror("尺寸不合适", str(e))
            return
        self.cfg = cfg
        eng.save_config(cfg)
        self.log("尺寸已保存：%s · 每版 %gx%g · 图像 %gx%g · 出血 %g/%g"
                 % (eng.paper_label(), eng.PANEL_W, eng.PANEL_H, eng.IMG_W, eng.IMG_H,
                    eng.SX, eng.SY))
        self._update_out_summary()
        self._schedule_preview(True)

    def fit_to_paper(self):
        paper = self._paper_size()
        if not paper:
            return
        try:
            cols, rows = int(self.v_cols.get()), int(self.v_rows.get())
        except ValueError:
            cols, rows = 2, 2
        ratio = 135.0 / 195.0
        avail_w = paper[0] / cols - 2 * 9.0
        avail_h = paper[1] / rows - 2 * 12.0
        if avail_w <= 20 or avail_h <= 20:
            messagebox.showwarning("放不下", "这张纸排 %dx%d 格太挤了。" % (cols, rows))
            return
        panel_h = min(avail_h, avail_w / ratio)
        panel_w = panel_h * ratio
        bw = 5.0 if panel_w - 10.0 > 40 else 3.5
        bh = 9.5 if panel_h - 19.0 > 60 else 6.0
        self.v_src.set("panel")
        self.v_panel.set(CUSTOM)
        self.v_img.set(CUSTOM)
        self.v_bleed.set(CUSTOM)
        self.v_bw.set("%g" % bw)
        self.v_bh.set("%g" % bh)
        self.v_pw.set("%g" % round(panel_w, 1))
        self.v_ph.set("%g" % round(panel_h, 1))
        self.v_iw.set("%g" % round(panel_w - 2 * bw, 1))
        self.v_ih.set("%g" % round(panel_h - 2 * bh, 1))
        self._apply_enable_states()
        self._recalc()
        self.log("已按 %gx%g 的纸缩一版：图像 %sx%s，版面 %sx%s"
                 % (paper[0], paper[1], self.v_iw.get(), self.v_ih.get(),
                    self.v_pw.get(), self.v_ph.get()))

    def reset_size(self):
        self.v_paper.set(LABEL_OF_NAME["A3"])
        self.v_panel.set(CUSTOM)
        self.v_img.set(LABEL_OF_NAME["B6"])
        self.v_bleed.set(CUSTOM)
        self.v_src.set("panel")
        self.v_cols.set("2")
        self.v_rows.set("2")
        self.v_pw.set("135")
        self.v_ph.set("195")
        self.v_iw.set("125")
        self.v_ih.set("176")
        self.v_bw.set("5")
        self.v_bh.set("9.5")
        self._apply_enable_states()
        self._recalc()

    # ------------------------------------------------------------ 曲线
    def _preset_values(self):
        return ["（跟随文件）"] + eng.list_presets()

    def _refresh_curve_state(self):
        for k in ("C", "M", "Y", "MONO"):
            lut = eng.active_lut(k, self.cfg)
            self.curve_state[k].set("已校准" if lut else "线性（不校准）")
        self.lbl_curve_state.configure(textvariable=self.curve_state[self._editing])

    def _load_curves_into_editor(self):
        self.select_channel(self._editing, redraw_only=True)

    def select_channel(self, key, redraw_only=False):
        self._editing = key
        for k, b in self.chan_btns.items():
            b.configure(relief="sunken" if k == key else "raised",
                        bd=3 if k == key else 2,
                        bg="#f0f0f0" if k == key else "#ffffff")
        self.editor.key = key
        self.editor.color = CH_COLOR[key]
        lut = eng.active_lut(key, self.cfg)
        self.editor.set_points(self.editor.points_from_lut(lut))
        self._update_hist()
        self.lbl_curve_state.configure(textvariable=self.curve_state[key])
        self.editor.redraw()
        self._update_hist()

    def _on_curve_change(self, key, lut):
        eng.set_lut_override(key, lut)
        self.curve_state[key].set("已校准（手调）")
        self._update_pos()
        self._schedule_preview()

    def reset_one(self):
        k = self._editing
        eng.set_lut_override(k, None)
        self.cfg.setdefault("曲线", {})[k] = None
        eng.save_config(self.cfg)
        self.editor.set_points([[0, 0], [255, 255]])
        self._refresh_curve_state()
        self.log("%s 已改回线性" % CH_NAME[k])
        self._schedule_preview(True)

    def pick_lut(self, key):
        p = filedialog.askopenfilename(title="选 %s 曲线 json" % key,
                                       filetypes=[("曲线 json", "*.json"), ("所有文件", "*.*")])
        if not p:
            return
        try:
            lut = eng.load_lut(p)
        except Exception as e:
            messagebox.showerror("读不了这个曲线文件", str(e))
            return
        eng.set_lut_override(key, lut)
        rel = os.path.relpath(p, HERE)
        self.cfg.setdefault("曲线", {})[key] = rel
        eng.save_config(self.cfg)
        self.editor.set_points(self.editor.points_from_lut(lut))
        self._refresh_curve_state()
        self.log("%s 曲线 = %s" % (key, rel))
        self._schedule_preview(True)

    def clear_lut(self, key):
        eng.set_lut_override(key, None)
        self.cfg.setdefault("曲线", {})[key] = None
        eng.save_config(self.cfg)
        self.editor.set_points([[0, 0], [255, 255]])
        self._refresh_curve_state()
        self.log("%s 曲线已清空（线性）" % key)
        self._schedule_preview(True)

    def apply_preset(self):
        name = self.preset_name.get()
        if name.startswith("（跟随"):
            self.cfg["曲线预设"] = None
        else:
            if eng.load_preset(name) is None:
                messagebox.showwarning("没有这个预设", "找不到 %s" % name)
                return
            self.cfg["曲线预设"] = name
        eng.clear_overrides()
        eng.save_config(self.cfg)
        self._refresh_curve_state()
        self.select_channel(self._editing)
        self.log("曲线预设：%s" % (self.cfg["曲线预设"] or "跟随文件"))
        self._schedule_preview(True)

    def save_preset_dialog(self):
        name = simpledialog.askstring("保存为预设", "预设名字（例如：阿诗185g / 我的灯）", parent=self)
        if not name:
            return
        name = name.strip().replace(os.sep, "_")
        luts = {k: eng.active_lut(k, self.cfg) for k in ("C", "M", "Y", "MONO")}
        if not any(luts.values()):
            if not messagebox.askyesno("都是线性", "现在四条曲线都是线性的，还要存吗？"):
                return
        eng.save_preset(name, luts)
        self.cfg["曲线预设"] = name
        eng.save_config(self.cfg)
        self.preset_name.set(name)
        self.cb_preset.configure(values=self._preset_values())
        self._refresh_curve_state()
        self.log("已保存预设：%s" % name)

    def import_preset(self):
        d = filedialog.askdirectory(title="选文件夹，里面放 lut_c / lut_m / lut_y / lut_mono.json")
        if not d:
            return
        luts = {}
        for key, stem in (("C", "c"), ("M", "m"), ("Y", "y"), ("MONO", "mono")):
            p = os.path.join(d, "lut_%s.json" % stem)
            if os.path.exists(p):
                try:
                    luts[key] = eng.load_lut(p)
                except Exception:
                    pass
        if not any(luts.values()):
            messagebox.showwarning("没找到曲线",
                                   "这个文件夹里没有 lut_c / lut_m / lut_y / lut_mono.json")
            return
        name = os.path.basename(os.path.normpath(d))
        eng.save_preset(name, luts)
        self.cfg["曲线预设"] = name
        eng.clear_overrides()
        eng.save_config(self.cfg)
        self.preset_name.set(name)
        self.cb_preset.configure(values=self._preset_values())
        self._refresh_curve_state()
        self.select_channel(self._editing)
        self.log("已导入预设 %s（%s）" % (name, " ".join(k for k in luts if luts[k])))

    def reset_curves(self):
        if not messagebox.askyesno("恢复默认曲线", "四条曲线都改回线性、并取消预设。继续？"):
            return
        self.cfg["曲线预设"] = None
        self.cfg["曲线"] = dict(eng.DEFAULT_CFG["曲线"])
        eng.clear_overrides()
        eng.save_config(self.cfg)
        self.preset_name.set("（跟随文件）")
        self._refresh_curve_state()
        self.select_channel(self._editing)
        self.log("已恢复默认曲线（全部线性）")
        self._schedule_preview(True)

    # ------------------------------------------------------------ 出片
    def pick_outdir(self):
        d = filedialog.askdirectory(title="选输出文件夹", initialdir=self.outdir.get() or HERE)
        if d:
            self.outdir.set(d)
            self.cfg["输出目录"] = d
            eng.save_config(self.cfg)
            self._refresh_outdir_text()
            self._update_out_summary()

    def open_outdir(self):
        d = self.outdir.get()
        os.makedirs(d, exist_ok=True)
        try:
            os.startfile(d)  # noqa: S606
        except Exception as e:
            messagebox.showinfo("输出文件夹", "%s\n(%s)" % (d, e))

    def do_export(self):
        if self._exporting:
            return
        try:
            cfg = self._collect_size()
            eng.apply_config(cfg)
        except Exception as e:
            messagebox.showerror("尺寸不合适", str(e))
            self.nb.select(self.tab_size)
            return
        self.cfg = cfg
        self.cfg["输出目录"] = self.outdir.get()
        self.cfg["背景"] = self.bg.get()
        eng.save_config(self.cfg)

        try:
            plan, srcs, _ = self.build_plan(preview=False)
        except UserError as e:
            messagebox.showerror("还没选照片", str(e))
            return

        outdir = self.outdir.get()
        try:
            os.makedirs(outdir, exist_ok=True)
        except Exception as e:
            messagebox.showerror("文件夹建不了", "%s\n%s" % (outdir, e))
            return

        photos = [p for p, _ in srcs]
        rots = [r for _, r in srcs]
        ns = argparse.Namespace(
            photo=photos[0] if photos else None,
            extra=(photos[1:] or None),
            rotate=",".join(str(r) for r in rots),
            plan=",".join(plan), layout="tri", channel=None,
            spare=eng.LETTER_TO_SPARE.get(plan[3][0], "gray"),
            outdir=outdir, dpi=int(self.dpi.get()), format=self.fmt.get(),
            fit=self.fit.get(), bg=self.bg.get(), mirror=self.mirror.get(),
            demo=(bool(photos) and photos[0] == "__demo__"),
            lut_c=None, lut_m=None, lut_y=None, lut_mono=None,
            config=None, paper=None, panel=None, image=None, bleed=None,
            panel4=None, background=None, plan_cfg=None,
        )
        self._exporting = True
        self.btn_export.configure(state="disabled")
        self.progress.start(12)
        self.log("开始出片：%s" % eng.plan_desc(plan))

        def work():
            buf = []
            old = sys.stdout
            try:
                class T:
                    def write(self, s):
                        if s.strip():
                            buf.append(s.rstrip())

                    def flush(self):
                        pass
                sys.stdout = T()
                eng.cmd_split(ns)
            except SystemExit as e:
                buf.append("出片失败：%s" % e)
            except Exception:
                buf.append(traceback.format_exc())
            finally:
                sys.stdout = old
                self.q.put(("export_done", "\n".join(buf)))

        threading.Thread(target=work, daemon=True).start()

    def _export_finished(self, text):
        self._exporting = False
        self.btn_export.configure(state="normal")
        self.progress.stop()
        self.log(text)
        if "出片:" in text:
            messagebox.showinfo("出片完成", "文件已存到：\n%s" % self.outdir.get())
        else:
            messagebox.showerror("出片失败", text[-800:] or "没有输出")

    def destroy(self):
        try:
            self.cfg["输出目录"] = self.outdir.get()
            self.cfg["背景"] = self.bg.get()
            eng.save_config(self.cfg)
        except Exception:
            pass
        super().destroy()

# ---------------------------------------------------------------- 入口
def main():
    argv = sys.argv[1:]
    if argv and argv[0] in ("split", "template", "lut", "config", "preset"):
        cli_main()
    else:
        App().mainloop()


if __name__ == "__main__":
    main()
