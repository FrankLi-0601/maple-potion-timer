"""整張畫面：讀數字、換視窗大小、認出彈藥。

frames 裡是真實截圖，只留下快捷欄和旁邊的按鈕，其他都塗掉了。
"""
import sys
import unittest
from pathlib import Path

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
        """把每種彈藥畫進真實畫面的格子裡，照真的一樣放大後再認。"""
        sheet = core.load_asset("ammo.png")
        pics = np.split(sheet, len(sheet) // core.AMMO_H)
        self.assertEqual(len(pics), 30)
        for name in ANSWERS:
            for n, pic in enumerate(pics):
                img = frame(name)
                at, box = core.window_layout(img), core.slot_boxes()[EMPTY][0]
                cell = np.full((core.CELL, core.CELL, 3), 245, np.uint8)
                part = pic[:, core.AMMO_PAD:core.AMMO_PAD + core.CELL]
                solid = part[..., 3] > 128
                cell[core.AMMO_TOP:core.AMMO_TOP + core.AMMO_H][solid] = part[..., :3][solid]
                left, top = at.left + box[0] * core.NATIVE_W * at.scale, at.top + box[1] * core.NATIVE_H * at.scale
                size = int(core.CELL * at.scale)
                ys, xs = ((np.arange(size) + 0.5 - p % 1) / at.scale for p in (top, left))
                x, y = int(left), int(top)
                img[y:y + size, x:x + size] = cell[np.ix_(np.floor(ys).astype(int).clip(0, 30), np.floor(xs).astype(int).clip(0, 30))]
                with self.subTest((name, n)):
                    self.assertLess(core.ammo_diff(img, EMPTY), core.MAX_DIFF - 8)

    def test_one_flash_does_not_change_the_answer(self):
        k = core.SlotKind()
        self.assertIsNone(k.feed(False))
        self.assertIs(k.feed(False), False)
        self.assertIs(k.feed(True), False)
        self.assertIs(k.feed(False), False)
        for _ in range(5):
            k.feed(True)
        self.assertIs(k.ammo, True)


if __name__ == "__main__":
    unittest.main()
