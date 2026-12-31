"""藥水計時的核心：抓遊戲畫面、讀快捷欄數字、認出箭和飛鏢、算用量。

只看畫面，不送任何按鍵或滑鼠，也不讀遊戲的記憶體。
"""
from __future__ import annotations

import ctypes
import math
from collections import deque
from ctypes import wintypes
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
import psutil

ASSETS = Path(__file__).resolve().parent / "assets"
GAME_EXE = "msw.exe"

# 遊戲介面畫在 960×540 的畫布上，再放大到視窗的大小
NATIVE_W, NATIVE_H = 960, 540

# 位置都用「佔畫布寬高的比例」表示，量自「玩樂宇宙：楓之谷」，視窗放大縮小都適用
SLOTS = tuple(tuple(f"{row}排第 {n} 格" for n in range(1, 5)) for row in "上下")
COLS = (0.8523, 0.8882, 0.9242, 0.9607)  # 每一格的左緣
ROWS = (0.8663, 0.9314)  # 每一格的上緣
CELL_W, CELL_H = 0.0322, 0.0580
EXP_BOX = (0.4604, 0.9408, 0.5502, 0.9609)
BAR_BOX = (0.5958, 0.9333, 0.8448, 0.9963)  # 商城、選單、捷徑、拍賣四個按鈕，用來確認介面在不在


def slot_boxes():
    """每一格對應的 (圖示範圍, 數字範圍)。"""
    out = {}
    for row, names in zip(ROWS, SLOTS):
        bottom = row + CELL_H
        for col, name in zip(COLS, names):
            icon = (col, row, col + CELL_W, bottom)
            out[name] = (icon, (col - 0.0033, bottom - 0.0260, col + 0.0330, bottom + 0.0047))
    return out


class Layout(NamedTuple):
    """介面的畫布在畫面上的位置。"""

    left: float  # 畫布左上角
    top: float
    sx: float  # 一個原始像素放大成幾個螢幕像素。畫面被拉長時，左右和上下不同
    sy: float


def window_layout(img, ratio=None):
    """介面的位置。

    視窗常常不是剛好 16:9。介面照比較短的那邊縮放，左右置中，貼齊底部。只差 1% 也不能當成 16:9，
    不然左右會偏掉好幾個原始像素，數字就被切到。

    ratio 是遊戲原本畫的寬高比，畫面被拉成別的形狀時才要給。
    """
    h, w = img.shape[:2]
    wide = h * ratio if ratio else w  # 還沒被拉長時有多寬
    u, k = min(wide / NATIVE_W, h / NATIVE_H), w / wide
    return Layout((wide - NATIVE_W * u) / 2 * k, h - NATIVE_H * u, u * k, u)


def crop(img, box, at=None):
    """切出一塊介面。"""
    at = at or window_layout(img)
    x0, x1 = (round(at.left + x * NATIVE_W * at.sx) for x in box[0::2])
    y0, y1 = (round(at.top + y * NATIVE_H * at.sy) for y in box[1::2])
    return img[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]


def load_asset(name):
    data = np.fromfile(ASSETS / name, np.uint8)  # cv2.imread 讀不了有中文的路徑
    return cv2.imdecode(data, cv2.IMREAD_UNCHANGED)


BAR = load_asset("bar.png")[..., :3]
MIN_BAR = 0.7  # 按鈕的相似度至少要這麼高


def interface_visible(img, at=None):
    """遊戲介面在不在。換地圖、斷線、在登入畫面時都不在。"""
    x0, y0, x1, y1 = BAR_BOX
    mx, my = 3 / NATIVE_W, 3 / NATIVE_H  # 上下左右多留 3 個原始像素，位置差一點沒關係
    roi = crop(img, (x0 - mx, y0 - my, x1 + mx, y1 + my), at)
    h, w = BAR.shape[:2]
    if roi.shape[0] < h or roi.shape[1] < w:
        return False
    # 底下可能剛好切到畫面邊緣，所以照實際切到的大小縮回原始大小
    at = at or window_layout(img)
    small = cv2.resize(roi, (max(w, round(roi.shape[1] / at.sx)), max(h, round(roi.shape[0] / at.sy))),
                       interpolation=cv2.INTER_AREA)
    return float(cv2.matchTemplate(small, BAR, cv2.TM_CCOEFF_NORMED).max()) >= MIN_BAR


SURE_BAR = 0.93  # 按鈕剛好在該在的位置時最低 0.94。左右差 0.5% 是 0.91，差 0.7% 是 0.87，數字就會讀錯
RATIOS = np.geomspace(1.5, 2.6, 111)  # 遊戲原本可能的寬高比，到 21:9 的螢幕為止，每個差 0.5%
_bent = (None, None)  # 上次被拉長時的 (畫面大小, 原本的寬高比)。一直用同一個，讀到的東西才不會抖


def _pattern(part):
    """去掉亮度，只留花紋。兩塊相乘再加起來就是有多像，和 TM_CCOEFF_NORMED 一樣，但比較快。"""
    part = cv2.subtract(part, cv2.mean(part), dtype=cv2.CV_32F)
    return part / max(cv2.norm(part), 1e-3)


BAR_PATTERN = _pattern(BAR)


def bar_fit(img, at, fine=3):
    """四個按鈕剛好在 at 說的位置時有多像。interface_visible 會在附近找，這裡不會，所以歪一點就看得出來。"""
    h, w = BAR.shape[:2]
    ax, ay = at.sx / fine, at.sy / fine
    move = np.float32([[ax, 0, at.left + BAR_BOX[0] * NATIVE_W * at.sx + (ax - 1) / 2],
                       [0, ay, at.top + BAR_BOX[1] * NATIVE_H * at.sy + (ay - 1) / 2]])
    part = cv2.warpAffine(img, move, (w * fine, h * fine), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)
    if fine > 1:
        part = cv2.resize(part, (w, h), interpolation=cv2.INTER_AREA)
    return float(np.vdot(_pattern(part), BAR_PATTERN))


def game_layout(img):
    """介面的位置，畫面被 Windows 拉長時也找得到。

    螢幕關掉再打開、改解析度時，Windows 會改遊戲視窗的大小。遊戲有時沒有跟著重畫，只是把原本的畫面拉成
    新的形狀，這時照平常的位置去讀，會讀不到，或把 2545 讀成 254。所以按鈕不在該在的位置時，就找出原本的寬高比。
    """
    global _bent
    at = window_layout(img)
    plain = bar_fit(img, at)
    if plain >= SURE_BAR:
        return at
    size, ratio = _bent
    if size == img.shape[:2]:
        old = window_layout(img, ratio)
        score = bar_fit(img, old)
        if score >= SURE_BAR:
            return old
    else:
        old, score = at, plain
    best, ratio = max((bar_fit(img, window_layout(img, r), 1), r) for r in RATIOS)
    if best >= 0.8:
        best, ratio = max((bar_fit(img, window_layout(img, r)), r) for r in ratio * np.linspace(0.996, 1.004, 17))
    if best >= SURE_BAR:
        _bent = (img.shape[:2], ratio)
        return window_layout(img, ratio)
    return old if score > plain + 0.03 else at  # 按鈕被擋住一部分時，用上次的


# ---------------------------------------------------------------- 抓畫面

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetDpiForWindow.restype = wintypes.UINT
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
shcore.GetDpiForMonitor.argtypes = [
    wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def find_game():
    """回傳遊戲主視窗的 handle，沒開就回傳 None。"""
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == GAME_EXE}
    if not pids:
        return None
    found = []

    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(wintypes.HWND(hwnd)) \
                and user32.GetWindowTextLengthW(wintypes.HWND(hwnd)):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(each), 0)
    return found[0] if found else None


def grab(hwnd):
    """抓遊戲畫面（不含標題列），回傳 (狀態, BGR 圖)。狀態是 ok、minimized 或 closed。

    視窗可以在背景，但縮到最小時 Windows 不會畫出內容，所以抓不到。
    """
    hwnd = wintypes.HWND(hwnd)
    old_ctx = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        if not user32.IsWindow(hwnd):
            return "closed", None
        if user32.IsIconic(hwnd):
            return "minimized", None
        win, cli, org = wintypes.RECT(), wintypes.RECT(), wintypes.POINT(0, 0)
        user32.GetWindowRect(hwnd, ctypes.byref(win))
        user32.GetClientRect(hwnd, ctypes.byref(cli))
        user32.ClientToScreen(hwnd, ctypes.byref(org))
        dx, dy = wintypes.UINT(), wintypes.UINT()
        shcore.GetDpiForMonitor(user32.MonitorFromWindow(hwnd, 2), 0, ctypes.byref(dx), ctypes.byref(dy))
        # 遊戲如果沒有支援高解析度縮放，實際畫出來的大小會比螢幕上看到的小
        k = user32.GetDpiForWindow(hwnd) / dx.value if dx.value else 1.0
        w, h = round((win.right - win.left) * k), round((win.bottom - win.top) * k)
        if w < 100 or h < 100:
            return "minimized", None

        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
        prev = gdi32.SelectObject(mem, bmp)
        try:
            user32.PrintWindow(hwnd, mem, 2)
            gdi32.SelectObject(mem, prev)
            head = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = ctypes.create_string_buffer(w * h * 4)
            gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(head), 0)
        finally:
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, screen)
        img = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[:, :, :3]
        x, y = round((org.x - win.left) * k), round((org.y - win.top) * k)
        return "ok", img[y:y + round(cli.bottom * k), x:x + round(cli.right * k)].copy()
    finally:
        user32.SetThreadDpiAwarenessContext(old_ctx)


# ---------------------------------------------------------------- 讀數字

# 數字的原始點陣，收集自遊戲畫面。# 是白藍色筆畫，筆畫上下左右緊鄰的一圈是黑框，其餘會透出背景所以不比對
DIGITS = {
    "0": (".####.", "#....#", "#....#", "#....#", "#....#", "#....#", "#....#", "#....#", ".####."),
    "1": ("..#", "###", "..#", "..#", "..#", "..#", "..#", "..#", "..#"),
    "2": (".####.", "#....#", ".....#", ".....#", "....#.", "..##..", ".#....", "#.....", "######"),
    "3": (".####.", "#....#", ".....#", ".....#", "..###.", ".....#", ".....#", "#....#", ".####."),
    "4": ("....#.", "...##.", "..#.#.", ".#..#.", "#...#.", "######", "....#.", "....#.", "....#."),
    "5": ("######", "#.....", "#.....", "#####.", ".....#", ".....#", ".....#", "#....#", ".####."),
    "6": ("..###.", ".#....", "#.....", "#####.", "#....#", "#....#", "#....#", "#....#", ".####."),
    "7": ("######", ".....#", "....#.", "....#.", "...#..", "...#..", "..#...", "..#...", ".#...."),
    "8": (".####.", "#....#", "#....#", "#....#", ".####.", "#....#", "#....#", "#....#", ".####."),
    "9": (".####.", "#....#", "#....#", "#....#", "#....#", ".#####", ".....#", ".....#", ".####."),
}
MIN_SCORE = 0.96  # 一個數字至少要有這麼高比例的像素吻合。最容易混淆的是 8 看成 3，會有 0.949
STEP = 0.5  # 對齊時每次移動幾個螢幕像素
FIRST_DIGIT_MAX = 5.5  # 數字靠左對齊，第一個字一定在這個範圍內，超過就是前面漏讀了
STRICT_SCALE = 1.3  # 視窗比這個還小時，逐點比對會漏掉後面的字，只用比較寬鬆的讀法
MAX_GAP = 5  # 相鄰兩個字最大的空隙。最寬的是 11，有 3.4；中間漏讀一個字時至少有 7


def _kernels():
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    out = {}
    for digit, rows in DIGITS.items():
        fill = np.array([[c == "#" for c in row] for row in rows], np.uint8)
        fill = cv2.copyMakeBorder(fill, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
        ring = cv2.dilate(fill, cross) - fill
        out[digit] = (fill.astype(np.float32), ring.astype(np.float32), int(fill.sum() + ring.sum()))
    return out


KERNELS = _kernels()


def read_number(roi, scale):
    """讀一格裡的數字，回傳 (數字, 第一個字的左緣, 最後一個字的右緣)，位置是原始像素；沒有數字時都是 None。

    scale 是一個原始像素放大成幾個螢幕像素。差個幾 % 沒關係，因為每個字各自對齊後才合併。
    """
    height, width = roi.shape[:2]
    bright = ((roi[..., 0] >= 200) & (roi[..., 1] >= 150) & (roi[..., 2] >= 120)).astype(np.float32)
    dark = (roi.max(axis=2) <= 60).astype(np.float32)
    hits = []  # (吻合比例, 比對像素數, 上緣, 左緣, 右緣, 數字)
    for oy in np.arange(0, scale, STEP):
        ys = (oy + (np.arange(int((height - oy) / scale)) + 0.5) * scale).astype(int)
        for ox in np.arange(0, scale, STEP):
            xs = (ox + (np.arange(int((width - ox) / scale)) + 0.5) * scale).astype(int)
            grid = np.ix_(ys, xs)
            b, d = bright[grid], dark[grid]
            for digit, (fill, ring, total) in KERNELS.items():
                if b.shape[0] < fill.shape[0] or b.shape[1] < fill.shape[1]:
                    continue
                score = (cv2.matchTemplate(b, fill, cv2.TM_CCORR) + cv2.matchTemplate(d, ring, cv2.TM_CCORR)) / total
                for y, x in zip(*np.where(score >= MIN_SCORE)):
                    left = ox + (x + 1) * scale
                    hits.append((round(float(score[y, x]), 3), total, oy + (y + 1) * scale, left,
                                 left + (fill.shape[1] - 2) * scale, digit))
    hits.sort(reverse=True)
    best = None
    for top in {hit[2] for hit in hits}:
        chosen = []
        for hit in hits:
            if abs(hit[2] - top) <= 0.6 * scale \
                    and all(hit[3] > c[4] - 0.75 * scale or hit[4] < c[3] + 0.75 * scale for c in chosen):
                chosen.append(hit)
        chosen.sort(key=lambda c: c[3])
        text = "".join(c[5] for c in chosen)
        if len(text) > 5 or (len(text) > 1 and text[0] == "0"):
            continue
        if any(right[3] - left[4] > MAX_GAP * scale for left, right in zip(chosen, chosen[1:])):  # 中間漏讀了
            continue
        cand = (sum(c[1] for c in chosen), int(text), chosen[0][3] / scale, chosen[-1][4] / scale)
        if best is None or cand > best:
            best = cand
    return best[1:] if best else (None, None, None)


# 視窗太小時筆畫會糊掉，不能再逐點比對。改成在每個原始像素裡取平均，再看明暗的分布像不像
SUB = 3  # 對齊時一個原始像素分成幾步
SOFT_SCORE = 0.76  # 相似度至少要這麼高
SOFT_WEAK = 0.6  # 旁邊有相似度這麼高的東西，表示有一個字沒看清楚
SOFT_RIVAL = 0.03  # 同一個位置，像別的數字的程度至少要差這麼多
SOFT_CONTRAST = 45  # 筆畫至少要比黑框亮這麼多
SOFT_FIRST_MAX = 7  # 第一個字最多離左邊這麼遠，第二個字都在 10 以上


def _soft_kernels():
    out = {}
    for digit, (fill, ring, total) in KERNELS.items():
        mask = fill + ring
        parts = []
        for k in (mask, fill - mask * (fill.sum() / total), fill / fill.sum() - ring / ring.sum()):
            wide = np.zeros((k.shape[0] * SUB - SUB + 1, k.shape[1] * SUB - SUB + 1), np.float32)
            wide[::SUB, ::SUB] = k
            parts.append(wide)
        out[digit] = (*parts, float(total), float((parts[1] ** 2).sum()), fill.shape[1] - 2)
    return out


SOFT_KERNELS = _soft_kernels()


def soft_hits(roi, sx, sy):
    """每個可能是數字的地方：(相似度, 比對像素數, 上緣, 左緣, 右緣, 數字)，位置都是原始像素。"""
    h, w = roi.shape[:2]
    size = (max(1, round(w / sx * SUB)), max(1, round(h / sy * SUB)))
    img = cv2.resize(roi.min(axis=2).astype(np.float32), size,
                     interpolation=cv2.INTER_LINEAR if sx < SUB else cv2.INTER_AREA)
    img = cv2.blur(img, (SUB, SUB))
    hits = []
    for digit, (mask, shape, contrast, total, power, width) in SOFT_KERNELS.items():
        if img.shape[0] < mask.shape[0] or img.shape[1] < mask.shape[1]:
            continue
        s1 = cv2.matchTemplate(img, mask, cv2.TM_CCORR)
        s2 = cv2.matchTemplate(img * img, mask, cv2.TM_CCORR)
        score = cv2.matchTemplate(img, shape, cv2.TM_CCORR) / np.sqrt(np.maximum(s2 - s1 * s1 / total, 1e-3) * power)
        clear = cv2.matchTemplate(img, contrast, cv2.TM_CCORR) >= SOFT_CONTRAST
        for y, x in zip(*np.where((score >= SOFT_WEAK) & clear)):
            left = x / SUB + 1
            hits.append((float(score[y, x]), total, y / SUB + 1, left, left + width, digit))
    return sorted(hits, reverse=True)


def read_blurred_number(hits):
    """讀糊掉的數字，讀不到或沒把握時回傳 None。寧可說讀不到，也不要讀錯。"""
    best = None
    for top in sorted({hit[2] for hit in hits if hit[0] >= SOFT_SCORE}):
        chosen = []
        for hit in hits:
            if hit[0] >= SOFT_SCORE and abs(hit[2] - top) <= 0.67 \
                    and all(hit[3] > c[4] - 0.75 or hit[4] < c[3] + 0.75 for c in chosen):
                chosen.append(hit)
        chosen.sort(key=lambda c: c[3])
        text = "".join(c[5] for c in chosen)
        if len(text) > 5 or (len(text) > 1 and text[0] == "0"):
            continue
        if any(right[3] - left[4] > MAX_GAP for left, right in zip(chosen, chosen[1:])):
            continue
        total = sum(c[0] * c[1] for c in chosen)
        if best is None or total > best[0]:
            best = (total, text, chosen)
    if best is None:
        return None
    _, text, chosen = best
    top, left, right = chosen[0][2], chosen[0][3], chosen[-1][4]
    if left > SOFT_FIRST_MAX or (text == "1" and chosen[0][0] < 0.9):  # 單獨一條直線太容易認錯
        return None
    for score, _, y, x0, x1, digit in hits:
        if abs(y - top) > 1.4:
            continue
        if -0.75 <= x0 - right <= MAX_GAP or -0.75 <= left - x1 <= MAX_GAP:  # 前後還有一個沒看清楚的字
            return None
        if any(digit != c[5] and x0 < c[4] - 1.5 and x1 > c[3] + 1.5 and score > c[0] - SOFT_RIVAL for c in chosen):
            return None
    return int(text)


def read_slot(part, sx, sy):
    """讀一格的數字。

    逐點比對遇到糊掉的字會跳過去，把 1095 讀成 1，所以只有在前後都沒有像數字的東西時才相信它。
    """
    hits = soft_hits(part, sx, sy)
    value = read_blurred_number(hits)
    if value is not None or sx < STRICT_SCALE:
        return value
    value, left, right = read_number(part, sx)
    if value is None or left > FIRST_DIGIT_MAX:
        return None
    if any(-0.75 <= hit[3] - right <= MAX_GAP or -0.75 <= left - hit[4] <= MAX_GAP for hit in hits):
        return None
    return value


def read_slots(img, at=None):
    """讀完所有快捷欄，回傳 {格子: 數字或 None}。"""
    at = at or window_layout(img)
    return {key: read_slot(crop(img, box, at), at.sx, at.sy) for key, (_, box) in slot_boxes().items()}


# ---------------------------------------------------------------- 認出箭、飛鏢和子彈

CELL = 31  # 一格是 31×31 個原始像素
SEEN = (11, 20)  # 上面蓋著按鍵名稱，下面蓋著數量，只比中間這幾列
AMMO_TOP = 7  # ammo.png 裡每張圖是從格子的第幾列開始切的
AMMO_PAD = 5  # ammo.png 的左右各多留幾行
AMMO_H = 17
MAX_DIFF = 25  # 真實截圖裡同一個道具差 1.5～4，不同的道具差 40 以上


def _ammo_patterns():
    """每張圖、每個可能的位置，事先算好要比哪些像素。"""
    sheet = load_asset("ammo.png")
    spots, colors = [], []
    top, bottom = SEEN
    for pic in np.split(sheet, len(sheet) // AMMO_H):
        for dy in range(-1, 2):
            for dx in range(-1, 2):
                y0 = top - AMMO_TOP + dy
                part = pic[y0:y0 + bottom - top, AMMO_PAD + 1 + dx:AMMO_PAD + 1 + dx + CELL - 2]
                solid = part[..., 3] > 200
                if solid.sum() < 45:  # 看得到的部分太少，比了不準
                    continue
                spots.append(np.flatnonzero(solid))
                colors.append(part[..., :3][solid].astype(np.float32))
    return list(zip(spots, colors))


AMMO = _ammo_patterns()


def ammo_diff(img, name, at=None):
    """這格的圖示和最像的彈藥差多少，0 是一模一樣。

    每個原始像素取正中間那一點的顏色。整格直接縮小的話，像素會互相混到，就分不清楚了。
    """
    at = at or window_layout(img)
    box = slot_boxes()[name][0]
    best = math.inf
    for shift_y in (-0.2, 0.1):
        rows = at.top + (box[1] * NATIVE_H + np.arange(*SEEN) + 0.5 + shift_y) * at.sy
        for shift_x in (-0.2, 0.1):
            cols = at.left + (box[0] * NATIVE_W + np.arange(1, CELL - 1) + 0.5 + shift_x) * at.sx
            seen = img[np.ix_(np.clip(rows.astype(int), 0, img.shape[0] - 1),
                              np.clip(cols.astype(int), 0, img.shape[1] - 1))].reshape(-1, 3).astype(np.float32)
            best = min(best, min(float(np.abs(seen[spot] - color).mean()) for spot, color in AMMO))
    return best


class SlotKind:
    """一格放的是不是彈藥。要連續看到幾次才改變判斷，才不會被特效閃一下就跳來跳去。"""

    def __init__(self):
        self.ammo = None  # 還沒看清楚時是 None
        self._streak = 0
        self._last = None

    def feed(self, is_ammo):
        self._streak = self._streak + 1 if is_ammo == self._last else 1
        self._last = is_ammo
        if self._streak >= (2 if self.ammo is None else 5):
            self.ammo = is_ammo
        return self.ammo


# ---------------------------------------------------------------- 算用量

class Supply:
    """一種補給品的存量、用量，以及該不該提醒。

    用量是用掉的減掉打怪撿到的。撿的比用的多時是負的，表示越打越多。
    """

    WINDOW = 600  # 用最近 10 分鐘的練功時間算用量
    MAX_IDLE = 30  # 經驗值停超過 30 秒就不是在練功。怪很硬時，20 幾秒才打死一隻
    MAX_STEP = 5  # 兩次讀取之間，正常最多差 5 個，加上每隔一秒多 1 個。超過就是補貨、賣掉、丟掉或讀錯
    LOST = 60  # 一分鐘沒讀到：道具移走了，或很久沒看到畫面

    def __init__(self, last_rate=None):
        self.count = None  # 最近一次確認的數量
        self.last_read = None  # 最近一次確認數量的時間
        self.last_rate = last_rate  # 上次練功時的每小時用量，這次還沒算出來之前先用它
        self._pending = None
        self._seen = 0  # 新數字連續讀到幾次
        self._log = deque()  # 練功中每次讀取的 (隔了幾秒, 少了幾個)，撿到就是負的
        self._hold = []  # 還不確定是不是在練功的，等經驗值再動才算進去
        self._due = False  # 正在提醒
        self._acked = None  # 按下「知道了」時剩多少

    def feed(self, now, value, exp_idle=0):
        """餵一次讀到的數字，讀不到就給 None。

        exp_idle 是經驗值停了幾秒。停住的時間（例如在城裡買水）不算進用量，不然用量會越算越低。
        """
        if value is None:
            self._pending = None
            return
        first = self.count is None
        gap = 0 if first else now - self.last_read
        if first or abs(self.count - value) > self.MAX_STEP + min(gap, self.LOST):
            # 補貨、賣掉，或是特效擋到讀錯：要連續幾次都讀到差不多的數字才採用
            near = self._pending is not None and abs(value - self._pending) <= self.MAX_STEP
            self._seen = self._seen + 1 if near else 1
            self._pending = value
            if self._seen < (3 if first else 5):
                return
            self._hold.clear()
            if not first:  # 也可能是換成別種藥水，所以之前的用量當成「上次的」，重新算
                self.last_rate = self.per_hour()
                self._log.clear()
        elif gap > self.LOST:  # 中間有沒有在練功不知道，不算
            self._hold.clear()
        else:
            self._hold.append((gap, self.count - value))
            if exp_idle == 0:  # 經驗值剛剛動了，所以到這一刻為止都在練功
                self._log.extend(self._hold)
                while self.hunted() - self._log[0][0] >= self.WINDOW:
                    self._log.popleft()
            if exp_idle == 0 or exp_idle > self.MAX_IDLE:
                self._hold.clear()
        self._pending = None
        self.count, self.last_read = value, now

    def hunted(self):
        """用量是用幾秒的練功時間算出來的，最多約 10 分鐘。"""
        return sum(seconds for seconds, _ in self._log)

    def per_hour(self):
        """練功時每小時少幾個，越打越多時是負的。這次練功不到 1 分鐘時用上次的，兩個都沒有就回傳 None。"""
        seconds = self.hunted()
        if seconds < 60:
            return self.last_rate
        return sum(n for _, n in self._log) * 3600 / seconds

    def minutes_left(self):
        """還能撐幾分鐘，不會用完或不知道用量時回傳 None。"""
        rate = self.per_hour()
        return self.count * 60 / rate if rate and rate > 0 else None

    def need(self, hours):
        """掛這麼多小時總共要幾個，不知道用量時回傳 None。"""
        rate = self.per_hour()
        return None if rate is None else max(0, math.ceil(rate * hours))

    def should_alert(self, threshold):
        """要不要提醒。開始提醒後，撿到一兩瓶不會停，按「知道了」或真的補貨才停。"""
        if self.count is None:
            return False
        if self.count > threshold + 10:
            self._due, self._acked = False, None
        elif self.count <= threshold and (self._acked is None or (self._acked > 0 and self.count <= self._acked // 4)):
            self._due = True
        return self._due

    def ack(self):
        if self._due:  # 補貨後提醒自己關掉時，不算按過「知道了」
            self._due, self._acked = False, self.count


class ExpWatch:
    """經驗值多久沒動。角色死掉、卡住或斷線時，經驗值都會停住。"""

    def __init__(self):
        self._img = None
        self._moved = None  # 上次真的看到經驗值變動的時間

    def feed(self, now, img):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
        if self._img is None or gray.shape != self._img.shape:  # 剛打開，或視窗大小變了，看不出有沒有動
            self._img = gray
        elif (np.abs(gray - self._img) > 40).sum() >= 8:
            self._img, self._moved = gray, now

    def idle_seconds(self, now):
        """經驗值停了幾秒，剛變動時是 0。打開工具後還沒看過它動，就當作停很久了。"""
        return math.inf if self._moved is None else now - self._moved
