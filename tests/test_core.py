"""執行方式：在專案資料夾開終端機，輸入 py -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import potion_core as core  # noqa: E402

NEVER = 10 ** 9


class ReadNumber(unittest.TestCase):
    def test_samples(self):
        files = sorted((HERE / "samples").glob("*.png"))
        self.assertGreater(len(files), 40)
        for f in files:
            width, answer, _ = f.stem.split("_", 2)
            with self.subTest(f.name):
                value = core.read_slot(cv2.imread(str(f)), *[int(width) / core.NATIVE_W] * 2)
                self.assertEqual("none" if value is None else str(value), answer)


class SupplyLogic(unittest.TestCase):
    def feed(self, s, t, value):
        """遊戲裡數字會停留好幾秒，所以每個數字餵五次。"""
        for i in range(5):
            s.feed(t + i * 0.1, value)

    def test_sudden_jump_needs_more_proof(self):
        s = core.Supply()
        self.feed(s, 0, 526)
        for t in (1, 2, 3):
            s.feed(t, 52)
        s.feed(4, 526)
        self.assertEqual(s.count, 526)

    def test_usage_and_time_left(self):
        s = core.Supply()
        for i in range(31):  # 5 分鐘用掉 30 瓶，等於每小時 360 瓶
            self.feed(s, i * 10, 200 - i)
        self.assertAlmostEqual(s.per_hour(), 360, delta=5)
        self.assertAlmostEqual(s.minutes_left(), 170 / 6, delta=1)

    def test_usage_only_counts_last_ten_minutes(self):
        s = core.Supply()
        for t in range(0, 601, 10):  # 前 10 分鐘每 10 秒一瓶，之後都沒用
            self.feed(s, t, 500 - t // 10)
        for t in range(610, 1301, 10):
            self.feed(s, t, 440)
        self.assertEqual(s.per_hour(), 0)
        self.assertIsNone(s.minutes_left())

    def test_usage_needs_a_minute_of_data(self):
        s = core.Supply()
        self.feed(s, 0, 200)
        self.feed(s, 10, 199)
        self.assertIsNone(s.per_hour())

    def test_time_without_a_picture_is_not_usage(self):
        """遊戲縮到最小或關掉一陣子，中間有沒有在練功、有沒有買都不知道，不能算進用量。"""
        for seconds, more in ((100, 40), (300, -30), (28800, 0), (28800, 900)):
            with self.subTest((seconds, more)):
                s = core.Supply()
                left = self.hunt(s, 3000, 10, NEVER, 900)  # 每小時 360 瓶
                s.feed(901, None)
                for i in range(6):  # 再看到時，經驗值和之前不一樣
                    s.feed(900 + seconds + i, left + more, exp_idle=i)
                self.assertEqual(s.count, left + more)
                self.assertAlmostEqual(s.per_hour(), 360, delta=15)

    def test_one_misread_after_a_long_gap(self):
        """隔很久才又看到時，也不能只讀到一次就相信。"""
        s = core.Supply()
        self.feed(s, 0, 2945)
        s.feed(28800, 294)
        self.assertEqual(s.count, 2945)
        s.feed(28801, 2940)
        self.assertEqual(s.count, 2940)

    def test_changed_potion_starts_over(self):
        """同一格換成別種藥水：舊的用量只能當「上次的」，練功 1 分鐘後就要是新藥水自己的。"""
        s = core.Supply()
        self.hunt(s, 3000, 4, NEVER, 900)  # 每小時 900 瓶
        left = self.hunt(s, 500, 20, NEVER, 50, start=900)  # 換成每小時 180 瓶的
        self.assertLess(s.hunted(), 60)
        self.assertAlmostEqual(s.per_hour(), 900, delta=30)
        self.hunt(s, left, 20, NEVER, 300, start=950)
        self.assertAlmostEqual(s.per_hour(), 180, delta=30)

    def test_monsters_that_take_long(self):
        """怪很硬，20 幾秒才打死一隻，也是在練功。"""
        s, left = core.Supply(), 3000
        for t in range(1, 301):
            left -= t % 10 == 0
            s.feed(t, left, exp_idle=t % 25)
        self.assertGreater(s.hunted(), 250)
        self.assertAlmostEqual(s.per_hour(), 360, delta=20)

    def test_time_in_town_does_not_lower_usage(self):
        """每練功 5 分鐘就回城 10 分鐘，用量要維持練功時的數字，不然會少算還缺多少。"""
        s, t, left = core.Supply(), 0, 9000
        for trip in range(5):
            for i in range(1, 301):  # 練功：每 10 秒一瓶，經驗值每 5 秒動一次
                t += 1
                left -= i % 10 == 0
                s.feed(t, left, exp_idle=i % 5)
            for i in range(1, 601):  # 在城裡：經驗值一直停著，中間買 3,000 瓶
                t += 1
                left += 3000 if i == 300 else 0
                s.feed(t, left, exp_idle=i)
            with self.subTest(trip):
                self.assertEqual(s.count, left)
                self.assertAlmostEqual(s.per_hour(), 360, delta=5)

    def hunt(self, s, count, use, pick, seconds, start=0):
        """一邊練功一邊喝、一邊撿：每 use 秒喝一瓶，每 pick 秒撿到一瓶，兩件事錯開。回傳最後剩幾瓶。"""
        for t in range(start + 1, start + seconds + 1):
            count += (t % pick == pick // 2) - (t % use == 0)
            s.feed(t, count, exp_idle=t % 5)
        return count

    def test_picked_up_potions_are_subtracted(self):
        s = core.Supply()
        self.hunt(s, 1500, 12, 36, 900)  # 每小時喝 300、撿 100，真正少掉 200
        self.assertAlmostEqual(s.per_hour(), 200, delta=10)
        self.assertAlmostEqual(s.need(8), 1600, delta=80)

    def test_more_picked_up_than_used(self):
        """撿的比用的多，不會用完，也不用補。"""
        s = core.Supply()
        left = self.hunt(s, 1500, 12, 9, 900)  # 每小時喝 300、撿 400
        self.assertEqual(s.count, left)
        self.assertGreater(left, 1500)
        self.assertAlmostEqual(s.per_hour(), -100, delta=10)
        self.assertIsNone(s.minutes_left())
        self.assertEqual(s.need(8), 0)

    def test_buying_a_few_at_a_time_is_not_picked_up(self):
        """在城裡一次買幾瓶，或練功時別人給一疊，都不是打怪撿到的，不能算成越打越多。"""
        s = core.Supply()
        left = self.hunt(s, 1500, 12, 36, 900)
        for i in range(1, 121):  # 經驗值停著，每秒買 5 瓶
            left += 5
            s.feed(900 + i, left, exp_idle=i)
        left = self.hunt(s, left, 12, 36, 60, start=1020)
        left = self.hunt(s, left + 100, 12, 36, 60, start=1080)
        self.assertEqual(s.count, left)
        self.assertAlmostEqual(s.per_hour(), 200, delta=20)

    def test_need_for_planned_hours(self):
        s = core.Supply()
        self.assertIsNone(s.need(8))
        for t in range(0, 601, 10):  # 每小時 360 瓶
            self.feed(s, t, 500 - t // 10)
        self.assertAlmostEqual(s.need(8), 2880, delta=40)
        self.assertAlmostEqual(s.need(0.5), 180, delta=3)
        self.assertEqual(s.need(0), 0)

    def test_last_rate_is_used_until_there_is_new_data(self):
        """在城裡剛打開時用上次的用量，開始練功 1 分鐘後換成這次的。"""
        s = core.Supply(last_rate=1000)
        self.assertEqual(s.need(8), 8000)
        for t in range(0, 600):
            s.feed(t, 500, exp_idle=float("inf"))
        self.assertEqual(s.per_hour(), 1000)
        for i in range(7):  # 每 10 秒一瓶，等於每小時 360 瓶
            self.feed(s, 600 + i * 10, 500 - i)
        self.assertAlmostEqual(s.per_hour(), 360, delta=15)  # 1 分鐘只有 6 瓶，差 1 秒就差 2%

    def test_selling_a_stack_is_not_usage(self):
        s = core.Supply()
        self.feed(s, 0, 300)
        self.feed(s, 60, 200)
        self.feed(s, 120, 200)
        self.assertEqual(s.count, 200)
        self.assertEqual(s.per_hour(), 0)

    def test_alert_ack_and_second_alert(self):
        s = core.Supply()
        self.feed(s, 0, 101)
        self.assertFalse(s.should_alert(100))
        self.feed(s, 1, 100)
        self.assertTrue(s.should_alert(100))
        s.ack()
        self.assertFalse(s.should_alert(100))
        self.feed(s, 2, 102)  # 撿到兩瓶又用掉，不要重複提醒
        self.assertFalse(s.should_alert(100))
        self.feed(s, 3, 99)
        self.assertFalse(s.should_alert(100))
        self.feed(s, 4, 25)  # 剩四分之一再提醒一次
        self.assertTrue(s.should_alert(100))

    def test_alert_stays_when_one_is_picked_up(self):
        """提醒時剛好撿到一瓶：不能自己停掉，之後也不能就不說了。"""
        s = core.Supply()
        self.feed(s, 0, 100)
        self.assertTrue(s.should_alert(100))
        self.feed(s, 1, 101)
        self.assertTrue(s.should_alert(100))
        s.ack()
        self.feed(s, 2, 100)
        self.assertFalse(s.should_alert(100))
        self.feed(s, 3, 25)
        self.assertTrue(s.should_alert(100))
        self.feed(s, 4, 500)  # 補貨了，不用按也會停
        self.assertFalse(s.should_alert(100))
        self.feed(s, 5, 90)
        self.assertTrue(s.should_alert(100))

    def test_restock_is_not_ack(self):
        """補貨後提醒會自己關掉。只比門檻多一點時，也不能當成按過「知道了」，不然下次剩四分之一才會說。"""
        s = core.Supply()
        self.feed(s, 0, 90)
        self.assertTrue(s.should_alert(100))
        self.feed(s, 1, 111)
        self.assertFalse(s.should_alert(100))
        s.ack()  # 提醒的視窗關掉時會呼叫
        self.feed(s, 2, 100)
        self.assertTrue(s.should_alert(100))

    def test_restock_rearms_alert(self):
        s = core.Supply()
        self.feed(s, 0, 90)
        self.assertTrue(s.should_alert(100))
        s.ack()
        self.feed(s, 1, 500)
        self.assertFalse(s.should_alert(100))
        self.feed(s, 2, 100)
        self.assertTrue(s.should_alert(100))

    def test_zero_alerts_only_once(self):
        s = core.Supply()
        self.feed(s, 0, 0)
        self.assertTrue(s.should_alert(100))
        s.ack()
        self.assertFalse(s.should_alert(100))


class ExpLogic(unittest.TestCase):
    def img(self, x):
        im = np.zeros((20, 170, 3), np.uint8)
        im[5:15, x:x + 6] = 255
        return im

    def test_idle_seconds(self):
        w = core.ExpWatch()
        w.feed(0, self.img(10))
        w.feed(5, self.img(10))
        self.assertEqual(w.idle_seconds(5), float("inf"))  # 剛打開、人在城裡
        w.feed(6, self.img(20))
        self.assertEqual(w.idle_seconds(6), 0)
        w.feed(21, self.img(20))
        self.assertEqual(w.idle_seconds(21), 15)

    def test_resized_window_is_not_exp(self):
        """視窗改變大小時，經驗值那一塊也會變大變小，不能當成在練功。"""
        w = core.ExpWatch()
        w.feed(0, self.img(10))
        w.feed(1, cv2.resize(self.img(10), (200, 24)))
        self.assertEqual(w.idle_seconds(1), float("inf"))
        w.feed(2, cv2.resize(self.img(40), (200, 24)))
        self.assertEqual(w.idle_seconds(2), 0)


if __name__ == "__main__":
    unittest.main()
