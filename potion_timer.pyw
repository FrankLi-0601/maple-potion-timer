"""藥水計時：看遊戲畫面右下角的快捷欄，算藥水還能撐多久、掛幾小時還要補多少。

只看畫面，不會送任何按鍵或滑鼠給遊戲。
"""
import base64
import ctypes
import json
import os
import queue
import threading
import time
import tkinter as tk
import traceback
import webbrowser
import winsound
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox, ttk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except OSError:
    pass

import cv2

import potion_core as core
import updater

TITLE = "藥水計時"
HOME = Path(os.environ.get("POTION_TIMER_HOME") or Path(os.environ["LOCALAPPDATA"]) / "maple-potion-timer")
SETTINGS = HOME / "settings.json"
SOUND = r"C:\Windows\Media\Alarm01.wav"
SILENT = "POTION_TIMER_SILENT" in os.environ  # 測試用
DEFAULTS = {"hours": 8, "alert": True, "topmost": True, "limits": {}, "net_rates": {}, "hidden": []}
LIMIT = 100  # 預設剩幾個時提醒
ICON = 44
FONT = "Microsoft JhengHei UI"
RED, GRAY, GOLD = "#c62828", "#777777", "#fff3cd"
CHECK_AGAIN = 6 * 3600  # 開著不關時，每隔幾秒看一次有沒有新版
RETRY = 300  # 檢查失敗（例如剛好斷線）時，幾秒後再試
STATES = {
    "closed": "遊戲沒開",
    "minimized": "遊戲縮到最小了，看不到畫面",
    "hidden": "看不到遊戲介面（正在換地圖，或不在遊戲裡）",
    "error": "抓畫面時出錯，會自動重試"}


def about(minutes):
    """12.3 → 12 分鐘，95 → 1.6 小時"""
    return f"{minutes:.0f} 分鐘" if minutes < 90 else f"{minutes / 60:.1f} 小時"


def write(path, text):
    """寫檔案，成功才回傳 True。先寫在旁邊再換過去，寫到一半斷電也不會弄壞原本的。"""
    new = path.with_name(path.name + ".new")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new.write_text(text, "utf-8")
        os.replace(new, path)
        return True
    except OSError:  # 例如剛好被防毒軟體鎖住
        return False


def log_error(name="error.txt"):
    """記下最近一次的錯誤，之後才查得出原因。"""
    write(HOME / name, f"{time.ctime()} {updater.VERSION}\n{traceback.format_exc()}")


def hush():
    try:
        winsound.PlaySound(None, winsound.SND_PURGE)
    except RuntimeError:  # 沒有音效裝置
        pass


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
mutex = None


def claim():
    """同時只能開一個。已經有別的開著時回傳 False。"""
    global mutex
    mutex = kernel32.CreateMutexW(None, False, "maple-potion-timer")
    return ctypes.get_last_error() != 183


def let_go():
    kernel32.CloseHandle(mutex)


def to_photo(bgr):
    k = ICON / max(bgr.shape[:2])
    big = cv2.resize(bgr, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
    return tk.PhotoImage(data=base64.b64encode(cv2.imencode(".png", big)[1].tobytes()))


def pointer_monitor():
    """滑鼠所在螢幕的 (左, 上, 寬)，讓提醒跳在你正在看的那個螢幕。"""
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    u = ctypes.WinDLL("user32")
    u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    u.MonitorFromPoint.restype = wintypes.HMONITOR
    u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    pt, info = wintypes.POINT(), MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    u.GetCursorPos(ctypes.byref(pt))
    u.GetMonitorInfoW(u.MonitorFromPoint(pt, 2), ctypes.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right - r.left


def wake_every_second(hwnd):
    """請 Windows 每秒叫醒這個視窗一次。

    視窗的畫面被別的程式用 PrintWindow 抓過之後，打包好的 exe 會一直睡到有新訊息才醒，
    那段時間數字不會更新，藥水快用完也不會提醒。
    """
    set_timer = ctypes.WinDLL("user32").SetTimer
    set_timer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    set_timer(hwnd, 1, 1000, None)


def look_at(img):
    """看一張遊戲畫面。"""
    at = core.game_layout(img)
    slots = core.read_slots(img, at)
    if not core.interface_visible(img, at) and all(v is None for v in slots.values()):
        return {"state": "hidden"}
    boxes = core.slot_boxes()
    icons = {k: core.crop(img, boxes[k][0], at).copy() for k, v in slots.items() if v is not None}
    return {"state": "ok", "slots": slots, "exp": core.crop(img, core.EXP_BOX, at).copy(), "icons": icons,
            "ammo": {k: core.ammo_diff(img, k, at) <= core.MAX_DIFF for k in icons}}


class Watcher(threading.Thread):
    """在背景每秒看一次遊戲畫面，把結果放進佇列。"""

    def __init__(self, out):
        super().__init__(daemon=True)
        self.out = out
        self.stop = threading.Event()
        self.hwnd = None

    def run(self):
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                result = self.look()
            except Exception:  # 一次失敗不要讓整個工具停掉
                log_error()
                self.hwnd = None
                result = {"state": "error"}
            result["time"] = started
            self.out.put(result)
            self.stop.wait(max(0.1, 1 - (time.monotonic() - started)))

    def look(self):
        self.hwnd = self.hwnd or core.find_game()
        if self.hwnd is None:
            return {"state": "closed"}
        state, img = core.grab(self.hwnd)
        if state == "closed":
            self.hwnd = None
        return {"state": state} if img is None else look_at(img)


class Row:
    """視窗裡的一列：圖示、剩幾個、用量、還缺多少、剩幾個時提醒。"""

    def __init__(self, app, line, key, supply):
        self.app, self.key, self.supply = app, key, supply
        self.photo = None
        f = self.frame = ttk.Frame(app.table)
        f.grid(row=line, column=0, sticky="w", pady=3)
        self.icon = ttk.Label(f, anchor="center")
        self.icon.grid(row=0, column=0)
        self.count = ttk.Label(f, font=(FONT, 16, "bold"), width=7, anchor="e")
        self.count.grid(row=0, column=1)
        texts = ttk.Frame(f)
        texts.grid(row=0, column=2, padx=10, sticky="w")
        self.info = ttk.Label(texts, width=36)
        self.info.pack(anchor="w")
        self.plan = ttk.Label(texts)
        self.plan.pack(anchor="w")
        self.var = tk.StringVar(value=str(app.settings["limits"].get(key, LIMIT)))
        limit = self.limit = ttk.Frame(f)
        limit.grid(row=0, column=3)
        ttk.Label(limit, text="剩").pack(side="left")
        ttk.Spinbox(limit, from_=0, to=99999, increment=10, width=6, justify="right",
                    textvariable=self.var).pack(side="left", padx=4)
        ttk.Label(limit, text="個時提醒").pack(side="left")
        ttk.Button(f, text="隱藏", width=5, command=lambda: app.hide(key)).grid(row=0, column=4, padx=(10, 0))
        if not app.alert_var.get():
            limit.grid_remove()

    def threshold(self):
        try:
            return max(0, int(self.var.get()))
        except ValueError:
            return self.app.settings["limits"].get(self.key, LIMIT)

    def set_icon(self, bgr):
        photo = to_photo(bgr)
        self.icon.config(image=photo)
        self.photo = photo  # 換上新的才能放掉舊的，反過來的話每次要多花 60 毫秒

    def refresh(self, now):
        s = self.supply
        ago = now - s.last_read
        seen = ago < 10
        low = self.app.alert_var.get() and s.count <= self.threshold()
        self.count.config(text=f"{s.count:,}", foreground=RED if low else "" if seen else GRAY)
        rate = s.per_hour()
        when = "" if s.hunted() >= 60 else "上次"
        if not seen:
            text = f"讀不到，這是{'剛才' if ago < 60 else ' ' + about(ago / 60) + '前'}的數字"
        elif rate is None:
            text = "練功 1 分鐘後算得出用量"
        elif abs(rate) < 5:
            text = "最近數量幾乎沒變"
        elif rate < 0:
            text = f"{when}撿的比用的多，每小時約多 {round(-rate, -1):,.0f}"
        else:
            text = f"還能撐 {about(s.minutes_left())}（{when}每小時約少 {round(rate, -1):,.0f}）"
        self.info.config(text=text, foreground="" if seen else GRAY)

        hours = self.app.hours()
        if not hours or rate is None or abs(rate) < 5:
            self.plan.config(text="")
            return
        need = s.need(hours)
        short = need - s.count
        if rate < 0:
            text = f"掛 {hours:g} 小時夠用，不用補"
        else:
            text = f"掛 {hours:g} 小時要 {need:,}，" + (f"還要補 {short:,}" if short > 0 else f"夠用，多 {-short:,}")
        self.plan.config(text=text, foreground=RED if short > 0 else "")

    def message(self):
        minutes = self.supply.minutes_left()
        tail = "" if not minutes else "，快用完了" if minutes < 1 else f"，大約再 {about(minutes)}用完"
        return f"剩 {self.supply.count:,} 個{tail}"


class Popup:
    """蓋在最上層的提醒，不會搶走遊戲的鍵盤焦點。按「知道了」之前會一直響。"""

    def __init__(self, app):
        self.app, self.items, self.rings = app, {}, 0
        w = self.win = tk.Toplevel(app.root, bg=RED, padx=4, pady=4)
        w.withdraw()
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        body = tk.Frame(w, bg="white", padx=24, pady=16)
        body.pack()
        tk.Label(body, text="藥水快用完了", bg="white", fg=RED, font=(FONT, 12, "bold")).pack(anchor="w")
        self.lines = tk.Frame(body, bg="white")
        self.lines.pack(anchor="w", pady=8)
        tk.Button(body, text="知道了", font=(FONT, 12), padx=24, command=self.close).pack()

    def update(self, due):
        """due 是 {格子: (圖示, 訊息, 按下知道了要做的事)}。"""
        if {k: v[1] for k, v in due.items()} != {k: v[1] for k, v in self.items.items()}:
            for child in self.lines.winfo_children():
                child.destroy()
            for photo, text, _ in due.values():
                line = tk.Frame(self.lines, bg="white")
                line.pack(anchor="w", pady=2)
                picture = tk.Label(line, image=photo, bg="white")
                picture.photo = photo  # 留著參照，不然圖會被回收而消失
                picture.pack(side="left", padx=(0, 10))
                tk.Label(line, text=text, bg="white", font=(FONT, 15), justify="left").pack(side="left")
        fresh = set(due) - set(self.items)
        if fresh:
            self.win.update_idletasks()
            left, top, width = pointer_monitor()
            self.win.geometry(f"+{left + (width - self.win.winfo_reqwidth()) // 2}+{top + 60}")
            self.win.deiconify()
            self.win.lift()
            if self.rings == 0:
                self.ring()
        self.items = due  # 最後才記，中間出錯的話下次會再跳

    def ring(self):
        self.rings += 1
        # 前 3 分鐘每 6 秒響一次，之後每分鐘一次
        self.timer = self.win.after(6000 if self.rings < 30 else 60000, self.ring)
        self.app.play()

    def close(self):
        for _, _, done in self.items.values():
            done()
        self.win.after_cancel(self.timer)
        hush()
        self.win.destroy()
        self.app.popup = None


class App:
    def __init__(self):
        self.settings = {**DEFAULTS, "limits": {}, "net_rates": {}, "hidden": [], **self.read_settings()}
        self.saved = json.dumps(self.settings)
        self.settings.pop("rates", None)  # 1.0.2 以前記的用量沒有扣掉撿到的，不能用
        self.exp, self.popup = core.ExpWatch(), None
        self.rates_saved = time.monotonic()
        self.supplies, self.kinds, self.rows = {}, {}, {}  # 每一格的數量、是不是彈藥、列出來的那幾列
        self.missing = {}  # 看得到介面，但從什麼時候開始讀不到這一格
        self.order = [k for group in core.SLOTS for k in group]

        r = self.root = tk.Tk()
        r.report_callback_exception = lambda *_: log_error()
        r.title(f"{TITLE} {updater.VERSION}")
        r.iconbitmap(default=str(core.ASSETS / "icon.ico"))
        r.resizable(False, False)
        r.option_add("*Font", (FONT, 10))
        ttk.Style().configure(".", font=(FONT, 10))
        r.protocol("WM_DELETE_WINDOW", self.quit)
        outer = self.outer = ttk.Frame(r, padding=14)
        outer.pack()
        self.update_bar = tk.Label(outer, bg=GOLD, anchor="w", padx=10, pady=6)
        self.status = ttk.Label(outer, text="正在找遊戲視窗…", font=(FONT, 11, "bold"))
        self.status.pack(anchor="w", pady=(0, 8))
        p = ttk.Frame(outer)
        p.pack(anchor="w", pady=(0, 8))
        self.hours_var = tk.StringVar(value=f"{self.settings['hours']:g}")
        ttk.Label(p, text="預計掛").pack(side="left")
        ttk.Spinbox(p, values=[f"{n / 2:g}" for n in range(49)], width=5, justify="right",
                    textvariable=self.hours_var).pack(side="left", padx=4)
        ttk.Label(p, text="小時").pack(side="left")
        self.table = ttk.Frame(outer)
        self.table.pack(anchor="w")
        self.empty = ttk.Label(self.table, text="把藥水放到遊戲右下角的 8 格快捷欄，放哪一格都可以。", foreground=GRAY)
        self.empty.grid(row=99, column=0, sticky="w")

        b = ttk.Frame(outer)
        b.pack(fill="x", pady=(12, 0))
        b.columnconfigure(3, weight=1)
        self.alert_var = tk.BooleanVar(value=bool(self.settings["alert"]))
        ttk.Checkbutton(b, text="快用完時提醒", variable=self.alert_var, command=self.set_alert).grid(row=0, column=0)
        self.listen = ttk.Button(b, text="試聽", width=5, command=self.play)
        self.listen.grid(row=0, column=1, padx=(8, 0))
        self.top_var = tk.BooleanVar(value=bool(self.settings["topmost"]))
        ttk.Checkbutton(b, text="保持在最上層", variable=self.top_var, command=self.set_top).grid(row=0, column=2, padx=16)
        self.unhide = ttk.Button(b, command=self.show_hidden)
        self.unhide.grid(row=0, column=3, sticky="e")
        self.set_alert()
        self.set_top()
        self.count_hidden()

        self.results, self.news = queue.Queue(), queue.Queue()
        self.watcher = Watcher(self.results)
        self.watcher.start()
        if updater.frozen():
            updater.remove_old()
            threading.Thread(target=self.watch_updates, daemon=True).start()
        wake_every_second(r.winfo_id())
        r.after(100, self.poll)

    @staticmethod
    def read_settings():
        try:
            saved = json.loads(SETTINGS.read_text("utf-8"))
        except (OSError, ValueError):
            saved = None
        return saved if isinstance(saved, dict) else {}

    # ------------------------------------------------------------ 更新

    def watch_updates(self):
        while True:
            wait = CHECK_AGAIN
            try:
                info = updater.check()
                if info:
                    self.news.put(("found", info))
                    return
            except Exception:  # 不影響使用，記下來就好
                wait = RETRY
                log_error("update-error.txt")
            time.sleep(wait)

    def show_news(self, kind, value):
        bar = self.update_bar
        if kind == "found":
            bar.config(text=f"有新版 {value['version']}，按這裡更新（會自動重開）", cursor="hand2")
            bar.bind("<Button-1>", lambda _: self.start_update(value))
            bar.pack(fill="x", pady=(0, 10), before=self.status)
        elif kind == "progress":
            bar.config(text=f"正在下載新版… {value:.0%}")
        elif kind == "failed":
            bar.config(text=f"更新失敗（{value}）。按這裡打開下載頁，自己下載新版", cursor="hand2")
            bar.bind("<Button-1>", lambda _: webbrowser.open(updater.PAGE))
        elif kind == "ready":
            self.restart(value)

    def start_update(self, info):
        self.update_bar.unbind("<Button-1>")  # 下載中不要重複按
        self.update_bar.config(text="正在下載新版…", cursor="")

        def work():
            try:
                self.news.put(("ready", updater.install(info, lambda n: self.news.put(("progress", n)))))
            except Exception as e:
                self.news.put(("failed", str(e) or type(e).__name__))

        threading.Thread(target=work, daemon=True).start()

    def restart(self, exe):
        """改開更新好的 exe。開不起來（例如被防毒軟體擋住）就把舊版放回去，這個視窗繼續用。"""
        self.save(closing=True)  # 新版一打開就會讀
        let_go()  # 不放掉的話，新版會以為已經開著了
        try:
            updater.launch(exe)
        except OSError as e:
            updater.put_back(exe)
            claim()
            self.show_news("failed", e.strerror or type(e).__name__)
        else:
            self.quit()

    # ------------------------------------------------------------ 按鈕

    def set_top(self):
        self.root.attributes("-topmost", self.top_var.get())

    def set_alert(self):
        """提醒關掉就只看用量，設定提醒的欄位也收起來。"""
        for part in (self.listen, *(r.limit for r in self.rows.values())):
            part.grid() if self.alert_var.get() else part.grid_remove()
        if self.popup and not self.alert_var.get():
            self.popup.close()

    def hide(self, key):
        self.settings["hidden"] = [*self.settings["hidden"], key]
        self.drop(key)
        self.count_hidden()

    def show_hidden(self):
        self.settings["hidden"] = []
        self.count_hidden()

    def count_hidden(self):
        n = len(self.settings["hidden"])
        self.unhide.config(text=f"顯示隱藏的 {n} 格")
        self.unhide.grid() if n else self.unhide.grid_remove()

    def play(self):
        if SILENT:
            return
        try:
            winsound.PlaySound(SOUND, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:  # 找不到音效檔就用系統嗶聲
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)

    def hours(self):
        """預計掛幾小時，0 就是不用算。打到一半或亂打時沿用上一個數字。"""
        try:
            n = float(self.hours_var.get())
        except ValueError:
            n = -1
        return n if 0 <= n <= 999 else self.settings["hours"]

    # ------------------------------------------------------------ 每秒更新

    def poll(self):
        self.root.after(200, self.poll)  # 先排好下一次，這次就算出錯，視窗也不會從此停住
        while not self.news.empty():
            self.show_news(*self.news.get())
            if self.watcher.stop.is_set():  # 換成新版了，這個視窗已經關掉
                return
        result = None
        while not self.results.empty():
            result = self.results.get()
            self.take(result)
        if result:
            self.show(result)
            self.alert()
            self.save()
        r = self.root  # 內容變多時剛好在拖視窗，Windows 會把大小改回去，內容就被切掉
        if (r.winfo_width(), r.winfo_height()) != (r.winfo_reqwidth(), r.winfo_reqheight()):
            r.geometry("")

    def drop(self, key):
        if key in self.rows:
            self.rows.pop(key).frame.destroy()

    def forget(self, key):
        """道具移走了。"""
        self.drop(key)
        self.supplies.pop(key, None)
        self.kinds.pop(key, None)

    def take(self, res):
        now = res["time"]
        if res["state"] != "ok":
            self.missing.clear()  # 看不到畫面的時間不算
            for supply in self.supplies.values():
                supply.feed(now, None)
            return
        self.exp.feed(now, res["exp"])
        idle = self.exp.idle_seconds(now)
        for key, value in res["slots"].items():
            if value is None:
                if now - self.missing.setdefault(key, now) > core.Supply.LOST:
                    self.forget(key)
                elif key in self.supplies:
                    self.supplies[key].feed(now, None)
                continue
            self.missing.pop(key, None)
            supply = self.supplies.setdefault(key, core.Supply(self.settings["net_rates"].get(key)))
            supply.feed(now, value, idle)
            ammo = self.kinds.setdefault(key, core.SlotKind()).feed(res["ammo"][key])
            if ammo or key in self.settings["hidden"]:
                self.drop(key)
            elif ammo is False and supply.count is not None:  # 技能圖示偶爾會閃一下像數字，連續讀到才算
                if key not in self.rows:
                    self.rows[key] = Row(self, self.order.index(key), key, supply)
                self.rows[key].set_icon(res["icons"][key])

    def show(self, res):
        now = res["time"]
        if res["state"] != "ok":
            text = STATES[res["state"]]
        elif self.exp.idle_seconds(now) <= core.Supply.MAX_IDLE:
            early = any(60 <= r.supply.hunted() < 300 for r in self.rows.values())  # 撿到幾個很看運氣，剛開始會差很多
            text = "練功中" + ("，滿 5 分鐘後數字比較準" if early else "")
        else:
            text = "看得到遊戲，經驗值沒在動，這段時間不算進用量"
        self.status.config(text=text)
        for row in self.rows.values():
            row.refresh(now)
        self.empty.grid_remove() if self.rows else self.empty.grid()

    def alert(self):
        due = {k: (r.photo, r.message(), r.supply.ack) for k, r in self.rows.items()
               if r.supply.should_alert(r.threshold())}
        if not self.alert_var.get():  # 上面還是要算，才會知道關掉提醒的這段時間有沒有補過貨
            due = {}
        if due and self.popup is None:
            self.popup = Popup(self)
        if self.popup:
            if due:
                self.popup.update(due)
            else:  # 已經補貨，不用再響
                self.popup.close()

    def save(self, closing=False):
        s = self.settings
        s["limits"] = {**s["limits"], **{k: r.threshold() for k, r in self.rows.items()}}
        s.update(hours=self.hours(), alert=self.alert_var.get(), topmost=self.top_var.get())
        if closing or time.monotonic() - self.rates_saved > 300:  # 用量一直在變，5 分鐘存一次就好
            self.rates_saved = time.monotonic()
            s["net_rates"] = {**s["net_rates"], **{
                k: round(r.supply.per_hour()) for k, r in self.rows.items() if r.supply.hunted() >= 300}}
        text = json.dumps(s, ensure_ascii=False)
        if text != self.saved and write(SETTINGS, text):  # 寫不進去就下次再試
            self.saved = text

    def quit(self):
        self.save(closing=True)
        self.watcher.stop.set()
        hush()
        self.root.destroy()


if __name__ == "__main__":
    if not claim():
        tk.Tk().withdraw()
        messagebox.showinfo(TITLE, f"{TITLE}已經開著了。")
    else:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("maple-potion-timer")
        cv2.setNumThreads(2)  # 不要和遊戲搶太多 CPU
        App().root.mainloop()
