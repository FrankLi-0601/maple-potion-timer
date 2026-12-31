"""整張畫面：讀數字、換視窗大小、認出彈藥。

frames 裡是真實截圖，只留下快捷欄和旁邊的按鈕，其他都塗掉了。
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import potion_core as core  # noqa: E402

INS, HOME, EMPTY = "上排第 2 格", "上排第 3 格", "上排第 4 格"
ANSWERS = {"pc": {INS: 2545, HOME: 1095}, "pc_1576": {INS: 2029, HOME: 1047}}


def frame(name):
    return cv2.imdecode(np.fromfile(HERE / "frames" / f"{name}.png", np.uint8), cv2.IMREAD_COLOR)


def found(img):
    return {k: v for k, v in core.read_slots(img).items() if v is not None}


def move(img, source, target):
    """把一格的道具搬到另一格。"""
    boxes = core.slot_boxes()
    a, b = (core.crop(img, (*boxes[k][0][:2], *boxes[k][1][2:])) for k in (source, target))
    b[:] = cv2.resize(a.copy(), b.shape[1::-1], interpolation=cv2.INTER_NEAREST)


def ammo():
    """把每種箭、飛鏢、子彈畫進真實畫面的空格裡，照真的一樣放大。"""
    sheet = core.load_asset("ammo.png")
    pics = np.split(sheet, len(sheet) // core.AMMO_H)
    for name in ANSWERS:
        for n, pic in enumerate(pics):
            img = frame(name)
            at, box = core.window_layout(img), core.slot_boxes()[EMPTY][0]
            cell = np.full((core.CELL, core.CELL, 3), 245, np.uint8)
            part = pic[:, core.AMMO_PAD:core.AMMO_PAD + core.CELL]
            solid = part[..., 3] > 128
            cell[core.AMMO_TOP:core.AMMO_TOP + core.AMMO_H][solid] = part[..., :3][solid]
            left, top = at.left + box[0] * core.NATIVE_W * at.sx, at.top + box[1] * core.NATIVE_H * at.sy
            size = int(core.CELL * at.sx)
            ys, xs = ((np.arange(size) + 0.5 - p % 1) / at.sx for p in (top, left))
            x, y = int(left), int(top)
            img[y:y + size, x:x + size] = cell[np.ix_(np.floor(ys).astype(int).clip(0, 30), np.floor(xs).astype(int).clip(0, 30))]
            yield (name, n), img


def bend(img, high, percent):
    """遊戲沒有跟著重畫時的樣子：整張圖被拉成別的形狀，左右比上下多拉長這麼多 %。"""
    h, w = img.shape[:2]
    return cv2.resize(img, (round(high * w / h * (1 + percent / 100)), high), interpolation=cv2.INTER_LINEAR)


class Screen(unittest.TestCase):
    def test_reads_numbers(self):
        for name, answer in ANSWERS.items():
            with self.subTest(name):
                self.assertTrue(core.interface_visible(frame(name)))
                self.assertEqual(found(frame(name)), answer)

    def test_any_slot(self):
        """藥水放哪一格都要讀得到。"""
        for target in (k for row in core.SLOTS for k in row):
            if target in (INS, HOME):
                continue
            img = frame("pc")
            move(img, INS, target)
            with self.subTest(target):
                self.assertEqual(found(img).get(target), 2545)

    def test_other_window_sizes(self):
        """可以讀不到，不能讀錯。"""
        for name, answer in ANSWERS.items():
            for w, h in ((1152, 648), (1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160)):
                img = cv2.resize(frame(name), (w, h), interpolation=cv2.INTER_AREA if w < 1500 else cv2.INTER_LINEAR)
                with self.subTest((name, w)):
                    self.assertLessEqual(set(found(img).items()), set(answer.items()))

    def test_wide_window(self):
        """視窗放到最大時不是 16:9，介面在中間。"""
        img = frame("pc")
        wide = np.full((img.shape[0], img.shape[1] + 160, 3), 90, np.uint8)
        wide[:, 80:80 + img.shape[1]] = img
        self.assertTrue(core.interface_visible(wide))
        self.assertEqual(found(wide), ANSWERS["pc"])

    def test_hidden_interface(self):
        self.assertFalse(core.interface_visible(np.zeros((1080, 1920, 3), np.uint8)))


class Ammo(unittest.TestCase):
    def test_potions_are_not_ammo(self):
        for name in ANSWERS:
            img = frame(name)
            for key in (INS, HOME):
                with self.subTest((name, key)):
                    self.assertGreater(core.ammo_diff(img, key), core.MAX_DIFF + 10)

    def test_every_ammo_is_recognised(self):
        seen = 0
        for what, img in ammo():
            seen += 1
            with self.subTest(what):
                self.assertLess(core.ammo_diff(img, EMPTY), core.MAX_DIFF - 8)
        self.assertEqual(seen, 60)

    def test_stretched_picture(self):
        for what, img in ammo():
            img = bend(img, 1361, 3.5)
            with self.subTest(what):
                self.assertLess(core.ammo_diff(img, EMPTY, core.game_layout(img)), core.MAX_DIFF - 5)

    def test_one_flash_does_not_change_the_answer(self):
        k = core.SlotKind()
        self.assertIsNone(k.feed(False))
        self.assertIs(k.feed(False), False)
        self.assertIs(k.feed(True), False)
        self.assertIs(k.feed(False), False)
        for _ in range(5):
            k.feed(True)
        self.assertIs(k.ammo, True)


class Stretched(unittest.TestCase):
    """螢幕關掉再打開、改解析度時，Windows 會改遊戲視窗的大小，遊戲有時還是用原本的大小在畫，畫面就被拉長。"""

    def setUp(self):
        core._bent = (None, None)

    def test_never_misread(self):
        """左右只差 0.7% 時，2545 曾經讀成 254。可以讀不到，不能讀錯。"""
        right = 0
        for name, answer in ANSWERS.items():
            for percent in (-8, -3.5, -0.7, 0.7, 1, 2, 3.5, 8):
                for high in (867, 1057, 1361):
                    core._bent = (None, None)
                    img = bend(frame(name), high, percent)
                    got = {k: v for k, v in core.read_slots(img, core.game_layout(img)).items() if v is not None}
                    right += len(got)
                    with self.subTest((name, percent, high)):
                        self.assertLessEqual(set(got.items()), set(answer.items()))
        self.assertGreater(right, 0.7 * 2 * 48)

    def test_ultrawide_monitor(self):
        """一般螢幕的畫面拉到 21:9 的螢幕上，或反過來。按鈕離平常的位置很遠，也要找得到。"""
        img = frame("pc")
        wide = np.full((img.shape[0], round(img.shape[0] * 2.37), 3), 90, np.uint8)
        side = (wide.shape[1] - img.shape[1]) // 2
        wide[:, side:side + img.shape[1]] = img
        for what, picture in (("拉寬", cv2.resize(img, (3440, 1440))), ("壓窄", cv2.resize(wide, (2560, 1440)))):
            with self.subTest(what):
                at = core.game_layout(picture)
                self.assertGreater(core.bar_fit(picture, at), core.SURE_BAR)
                self.assertTrue(core.interface_visible(picture, at))
                self.assertLessEqual({v for v in core.read_slots(picture, at).values() if v is not None}, set(ANSWERS["pc"].values()))

    def test_normal_screen_is_left_alone(self):
        """沒有被拉長的畫面，位置要和原本算的一模一樣，也不用花時間去找。"""
        for name in ANSWERS:
            img = frame(name)
            for wide in (1152, 1541, 1918, 2560):
                small = cv2.resize(img, (wide, round(wide * img.shape[0] / img.shape[1])), interpolation=cv2.INTER_AREA)
                with self.subTest((name, wide)), mock.patch.object(core, "bar_fit", wraps=core.bar_fit) as fit:
                    self.assertEqual(core.game_layout(small), core.window_layout(small))
                    self.assertEqual(fit.call_count, 1)

    def test_no_buttons(self):
        """登入畫面、黑畫面上沒有按鈕。"""
        for img in (np.zeros((1361, 2560, 3), np.uint8), np.random.default_rng(1).integers(0, 255, (700, 1300, 3), np.uint8)):
            self.assertEqual(core.game_layout(img), core.window_layout(img))

    def test_place_does_not_shake(self):
        """每次都要是同一個位置，不然經驗值那一塊會跟著抖，站著不動也會以為在練功。"""
        img = bend(frame("pc"), 1361, 3.5)
        at = core.game_layout(img)
        self.assertNotEqual(at, core.window_layout(img))
        noise = np.random.default_rng(1)
        for _ in range(5):
            shaky = np.clip(img.astype(np.int16) + noise.integers(-12, 13, img.shape), 0, 255).astype(np.uint8)
            with mock.patch.object(core, "bar_fit", wraps=core.bar_fit) as fit:
                self.assertEqual(core.game_layout(shaky), at)
                self.assertEqual(fit.call_count, 2)  # 先看平常的位置，再看上次的，不用重找

    def test_little_noise_changes_nothing(self):
        """平常的畫面蒙上一點雜訊，剛好不到標準時，不能換成別的位置。"""
        for name in ANSWERS:
            img = frame(name)
            at, buttons = core.window_layout(img), core.crop(img, core.BAR_BOX)
            clean = buttons.copy()
            for seed in range(4):
                noise, strength = np.random.default_rng(seed).normal(0, 1, clean.shape), 0
                buttons[:] = clean
                while core.bar_fit(img, at) >= core.SURE_BAR:
                    strength += 1
                    buttons[:] = np.clip(clean + noise * strength, 0, 255)
                core._bent = (None, None)
                with self.subTest((name, seed)):
                    self.assertEqual(core.game_layout(img), at)

    def test_buttons_half_covered(self):
        """別的東西擋住一部分按鈕時，用上次找到的；平常的畫面被擋住時，不能當成被拉長。"""
        for percent in (0, 3.5):
            img = bend(frame("pc"), 1361, percent)
            at = core.game_layout(img)
            covered = img.copy()
            x0, y0, x1, y1 = core.BAR_BOX
            core.crop(covered, (x0, y0, x0 + (x1 - x0) * 0.3, y1), at)[:] = 90
            with self.subTest(percent):
                self.assertLess(core.bar_fit(covered, at), core.SURE_BAR)
                self.assertEqual(core.game_layout(covered), at)

    def test_game_draws_again(self):
        """遊戲後來有重畫，就用平常的位置。"""
        bent = bend(frame("pc"), 1361, 3.5)
        self.assertNotEqual(core.game_layout(bent), core.window_layout(bent))
        again = bend(frame("pc"), 1361, 0)
        self.assertEqual(core.game_layout(again), core.window_layout(again))


if __name__ == "__main__":
    unittest.main()
