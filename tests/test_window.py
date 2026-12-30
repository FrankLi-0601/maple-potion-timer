"""視窗的行為：假造看到的畫面餵進去，不找真的遊戲，也不出聲。"""
import ctypes
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
FOLDER = tempfile.TemporaryDirectory()
os.environ.update(POTION_TIMER_HOME=FOLDER.name, POTION_TIMER_SILENT="1")
loader = importlib.machinery.SourceFileLoader("potion_timer", str(HERE.parent / "potion_timer.pyw"))
app_module = importlib.util.module_from_spec(importlib.util.spec_from_loader("potion_timer", loader))
loader.exec_module(app_module)
app_module.Watcher.run = lambda self: None  # 不看真的遊戲

import numpy as np  # noqa: E402

A, B, C = "上排第 2 格", "上排第 3 格", "下排第 1 格"
ICON = np.zeros((60, 60, 3), np.uint8)


class Window(unittest.TestCase):
    def setUp(self):
        app_module.SETTINGS.unlink(missing_ok=True)
        self.app = app_module.App()
        self.now = time.monotonic()

    def tearDown(self):
        self.app.quit()

    def feed(self, values, seconds=1, use=0, ammo=(), moving=True):
        for i in range(seconds):
            self.now += 1
            exp = np.zeros((20, 170, 3), np.uint8)
            if moving:
                exp[5:15, (int(self.now) % 20) * 7:][:, :6] = 255
            slots = dict.fromkeys(self.app.order)
            slots.update({k: v - int(i * use) for k, v in values.items()})
            res = {"state": "ok", "time": self.now, "slots": slots, "exp": exp,
                   "icons": {k: ICON for k in values}, "ammo": {k: k in ammo for k in values}}
            self.app.take(res)
        self.app.show(res)
        self.app.alert()
        self.app.save()
        self.app.root.update()

    def test_shows_potions_and_skips_ammo(self):
        self.feed({A: 2000, B: 1500, C: 900}, 5, ammo=(C,))
        self.assertEqual(set(self.app.rows), {A, B})

    def test_time_left_and_restock(self):
        self.feed({A: 2000}, 601, use=0.1)  # 每小時 360 瓶
        row = self.app.rows[A]
        self.assertIn("還能撐 5.4 小時", row.info["text"])
        self.assertRegex(row.plan["text"], r"掛 8 小時要 2,8\d\d，還要補 9\d\d")
        self.app.hours_var.set("2")
        self.feed({A: 1940}, 1)
        self.assertRegex(row.plan["text"], r"夠用，多 1,2\d\d")

    def test_more_picked_up_than_used(self):
        """朋友回報的：藍水打怪掉的比喝的多，卻說還要補。"""
        self.feed({A: 500, B: 500}, 601, use=-0.05)  # 每小時多 180 瓶
        for row in (self.app.rows[A], self.app.rows[B]):
            self.assertEqual(row.info["text"], "撿的比用的多，每小時約多 180")
            self.assertEqual(row.plan["text"], "掛 8 小時夠用，不用補")
        self.app.hours_var.set("0")
        self.feed({A: 530, B: 530}, 1)
        self.assertEqual(self.app.rows[A].plan["text"], "")

    def test_says_so_while_the_numbers_are_still_rough(self):
        for seconds, words in ((30, "練功中"), (90, "練功中，滿 5 分鐘後數字比較準"), (300, "練功中")):
            self.feed({A: 2000}, seconds, use=0.1)
            self.assertEqual(self.app.status["text"], words)

    def test_old_usage_without_picked_up_is_forgotten(self):
        """1.0.2 以前存下來的用量沒有扣掉撿到的，更新後不能拿來顯示。"""
        self.app.quit()
        app_module.SETTINGS.write_text('{"hours": 3, "limits": {"%s": 20}, "rates": {"%s": 1000}}' % (A, A), "utf-8")
        self.app = app_module.App()
        self.feed({A: 500}, 5)
        self.assertEqual(self.app.rows[A].info["text"], "練功 1 分鐘後算得出用量")
        self.assertEqual((self.app.hours(), self.app.rows[A].threshold()), (3, 20))  # 其他設定要留著
        self.assertNotIn("rates", app_module.SETTINGS.read_text("utf-8").replace("net_rates", ""))

    def test_alert_and_switch(self):
        self.feed({A: 90}, 5)
        self.assertIsNotNone(self.app.popup)
        self.app.alert_var.set(False)
        self.app.set_alert()
        self.feed({A: 90}, 2)
        self.assertIsNone(self.app.popup)

    def test_hide_and_show_again(self):
        self.feed({A: 2000, B: 1500}, 5)
        self.app.hide(A)
        self.feed({A: 2000, B: 1500}, 5)
        self.assertEqual(set(self.app.rows), {B})
        self.app.show_hidden()
        self.feed({A: 2000, B: 1500}, 5)
        self.assertEqual(set(self.app.rows), {A, B})

    def test_moved_potion(self):
        """換到別格：新的那格馬上出現，舊的一分鐘後消失。"""
        self.feed({A: 2000}, 5)
        self.feed({C: 2000}, 70)
        self.assertEqual(set(self.app.rows), {C})

    def test_number_that_only_flashed_is_not_listed(self):
        """技能圖示偶爾會閃一下像數字，不能一直多列一行。"""
        for _ in range(3):
            self.feed({A: 2000, B: 7}, 1)
            self.feed({A: 2000}, 5)
        self.assertEqual(set(self.app.rows), {A})
        self.feed({A: 2000, B: 7}, 3)
        self.assertEqual(set(self.app.rows), {A, B})

    def test_windows_keeps_waking_the_window(self):
        """不靠 Tk 自己的計時器，Windows 也要一直送訊息來叫醒視窗。"""
        wait = ctypes.WinDLL("user32").MsgWaitForMultipleObjects
        for _ in range(2):
            self.app.root.update()
            self.assertEqual(wait(0, None, False, 3000, 0x10), 0)  # 0x10 是只等計時器的訊息，3 秒內要等到

    def test_failed_update_check_is_retried_soon(self):
        answers, waits = [OSError("斷線"), {"version": "9.0.0"}], []

        def check():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(app_module.updater, "check", check), \
                mock.patch.object(app_module.time, "sleep", waits.append):
            self.app.watch_updates()
        self.assertEqual(waits, [app_module.RETRY])
        self.assertEqual(self.app.news.get()[0], "found")

    def test_update_bar(self):
        self.assertFalse(self.app.update_bar.winfo_ismapped())
        self.app.show_news("found", {"version": "9.0.0"})
        self.app.root.update()
        self.assertTrue(self.app.update_bar.winfo_ismapped())
        self.assertIn("9.0.0", self.app.update_bar["text"])


if __name__ == "__main__":
    unittest.main()