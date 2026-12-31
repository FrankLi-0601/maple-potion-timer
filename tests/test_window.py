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

import cv2  # noqa: E402
import numpy as np  # noqa: E402

ERRORS = app_module.HOME / "error.txt"
A, B, C = "上排第 2 格", "上排第 3 格", "下排第 1 格"
ICON = np.zeros((60, 60, 3), np.uint8)


class Window(unittest.TestCase):
    def setUp(self):
        app_module.SETTINGS.unlink(missing_ok=True)
        self.app = app_module.App()
        self.now = time.monotonic()

    def tearDown(self):
        if not self.app.watcher.stop.is_set():
            self.app.quit()
        self.assertEqual(ERRORS.read_text("utf-8") if ERRORS.exists() else "", "")

    def wait(self, done):
        """照平常那樣讓視窗自己跑，最多等 3 秒。"""
        end = time.monotonic() + 3
        while not done() and time.monotonic() < end:
            self.app.root.update()
            time.sleep(0.02)
        self.assertTrue(done())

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

    def test_alert_does_not_close_itself(self):
        """剛好撿到一瓶時，提醒不能自己關掉。補貨了才會自己關，下次快用完還要再說。"""
        self.feed({A: 100}, 3)
        self.feed({A: 101}, 2)
        self.assertIsNotNone(self.app.popup)
        self.feed({A: 3000}, 6)
        self.assertIsNone(self.app.popup)
        self.feed({A: 95}, 6)
        self.app.popup.close()
        self.feed({A: 94}, 3)
        self.assertIsNone(self.app.popup)

    def test_alert_that_could_not_be_shown(self):
        """跳提醒時剛好出錯，下一次要再跳，不能就這樣沒有聲音。"""
        with mock.patch.object(app_module, "pointer_monitor", side_effect=OSError), self.assertRaises(OSError):
            self.feed({A: 90}, 3)
        self.feed({A: 90}, 1)
        self.assertTrue(self.app.popup.win.winfo_viewable())
        self.assertEqual(self.app.popup.rings, 1)

    def test_goes_on_after_an_error(self):
        """存檔時剛好被鎖住，或哪裡出錯一次，視窗都不能就這樣停住。"""
        saved = lambda: app_module.json.loads(app_module.SETTINGS.read_text("utf-8")).get("hours") if app_module.SETTINGS.exists() else None
        self.app.hours_var.set("3")
        with mock.patch.object(app_module.os, "replace", side_effect=PermissionError("被鎖住了")):
            self.app.results.put({"state": "closed", "time": self.now})
            self.wait(self.app.results.empty)
            self.assertIsNone(saved())
        self.app.results.put({"state": "closed", "time": self.now})
        self.wait(lambda: saved() == 3)
        with mock.patch.object(self.app, "show", side_effect=ValueError("故意弄壞")):
            self.app.results.put({"state": "closed", "time": self.now})
            self.wait(self.app.results.empty)
        self.assertIn("故意弄壞", ERRORS.read_text("utf-8"))
        ERRORS.unlink()
        self.app.results.put({"state": "minimized", "time": self.now})
        self.wait(lambda: self.app.status["text"] == app_module.STATES["minimized"])

    def test_closes_even_if_settings_cannot_be_saved(self):
        self.app.hours_var.set("3")
        with mock.patch.object(app_module.os, "replace", side_effect=PermissionError("被鎖住了")):
            self.app.quit()
        self.assertTrue(self.app.watcher.stop.is_set())

    def test_hidden_for_a_while(self):
        """遊戲縮到最小一陣子再打開，第一眼剛好沒讀到，那一列和算好的用量都要留著。"""
        self.feed({A: 2000}, 400, use=0.1)
        rate = self.app.supplies[A].per_hour()
        for _ in range(100):
            self.now += 1
            self.app.take({"state": "minimized", "time": self.now})
        self.feed({}, 1)
        self.assertEqual(set(self.app.rows), {A})
        self.feed({A: 1950}, 3)
        self.assertEqual(self.app.supplies[A].count, 1950)
        self.assertAlmostEqual(self.app.supplies[A].per_hour(), rate, delta=3)

    def test_broken_settings(self):
        """設定檔壞掉也要打得開，用預設的。"""
        for text in ("null", "[1]", "", '{"hours": 3, "lim'):
            self.app.quit()
            app_module.SETTINGS.write_text(text, "utf-8")
            self.app = app_module.App()
            self.assertEqual(self.app.hours(), 8)

    def test_power_cut_while_saving(self):
        """存到一半斷電，原本的設定不能跟著不見。"""
        self.app.hours_var.set("5")
        self.app.save()
        with mock.patch.object(app_module.os, "replace", side_effect=OSError("斷電")):
            self.app.hours_var.set("6")
            self.app.save()
        self.assertEqual(self.app.read_settings()["hours"], 5)

    def test_new_version_does_not_open(self):
        """新版被防毒軟體擋住：視窗要留著、說明原因，舊版要放回原位。"""
        exe = Path(FOLDER.name) / "tool.exe"
        exe.write_bytes(b"new")
        Path(f"{exe}.old").write_bytes(b"old")
        with mock.patch.object(app_module.updater, "launch", side_effect=PermissionError(13, "存取被拒")), \
                mock.patch.object(app_module, "claim") as claim:
            self.app.show_news("found", {"version": "9.0.0"})
            self.app.news.put(("ready", str(exe)))
            self.wait(lambda: "更新失敗（存取被拒）" in self.app.update_bar["text"])
        self.assertTrue(self.app.update_bar.winfo_ismapped())
        self.assertEqual(exe.read_bytes(), b"old")
        claim.assert_called_once()

    def test_new_version_opens(self):
        with mock.patch.object(app_module.updater, "launch") as launch:
            self.app.news.put(("ready", "tool.exe"))
            end = time.monotonic() + 3
            while not self.app.watcher.stop.is_set() and time.monotonic() < end:
                self.app.root.update()
                time.sleep(0.02)
        launch.assert_called_once_with("tool.exe")
        self.assertTrue(self.app.watcher.stop.is_set())

    def test_stretched_picture(self):
        """畫面被拉長時，工具要用找到的位置去讀。"""
        img = cv2.imdecode(np.fromfile(HERE / "frames" / "pc.png", np.uint8), cv2.IMREAD_COLOR)
        seen = app_module.look_at(cv2.resize(img, (round(1361 * img.shape[1] / img.shape[0] * 1.035), 1361)))
        self.assertEqual({k: v for k, v in seen["slots"].items() if v is not None}, {A: 2545, B: 1095})
        self.assertEqual(seen["ammo"], {A: False, B: False})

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
            self.feed({A: 2000, B: 7}, 2)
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