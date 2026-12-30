# 藥水計時

給「玩樂宇宙：楓之谷」（MapleStory Worlds）用的 Windows 小工具。看遊戲畫面右下角的快捷欄，告訴你：

- 藥水還能撐多久
- 預計掛幾小時的話，總共要幾個、還要補幾個
- 快用完時跳視窗提醒（可以關掉）

**只看畫面，不送任何按鍵或滑鼠給遊戲，也不讀遊戲記憶體。**

![示意圖](docs/demo.png)

## 下載

到 [Releases](https://github.com/FrankLi-0601/maple-potion-timer/releases/latest) 下載 `MaplePotionTimer.exe`，點兩下就能開，不用安裝。

第一次開時 Windows 可能會顯示「Windows 已保護您的電腦」，因為這個程式沒有買數位簽章。確定是從上面的連結下載的，再按「其他資訊」→「仍要執行」。

## 怎麼用

1. 把藥水放到遊戲右下角的 **8 格快捷欄**，放哪一格都可以，改過按鍵也沒關係。
2. 打開工具，照常練功。**練功 1 分鐘後**開始顯示還能撐多久，5 分鐘後會比較準。
3. 在上面填「預計掛幾小時」，就會算出還要補多少。填 0 就不算。

- 箭、飛鏢、子彈會自動略過。其他不想看的，按那一列的「隱藏」。
- 打怪撿到的藥水會從用量扣掉。撿的比用的多時，會直接告訴你不用補。
- 用量只算經驗值有在動的時間，所以在城裡逛多久、買多少都不會讓數字變不準。
- 遊戲視窗可以被別的視窗蓋住，但**不能縮到最小**。
- 有新版時，視窗上方會出現黃色的提示，按下去才會更新。

## 數字不對或讀不到

- 先把遊戲視窗拉大一點，建議寬度 1300 以上。太小的話數字會糊掉。
- 還是不行的話，附上一張遊戲截圖開 [Issue](https://github.com/FrankLi-0601/maple-potion-timer/issues)（記得先把角色名稱和聊天內容塗掉）。
- 只支援「玩樂宇宙」。Artale 的字型和介面位置不同，不能用。

## 開發

```
py -m pip install -r requirements.txt
py -m unittest discover tests
py -m PyInstaller MaplePotionTimer.spec --noconfirm
```

- `potion_core.py`：抓畫面、讀數字、認出彈藥、算用量
- `potion_timer.pyw`：視窗和提醒
- `updater.py`：檢查和安裝新版。發布新版時先改 `VERSION`，再建立同版號的 Release（例如 `v1.0.1`）並附上 exe
- `tools/make_icon.py`：畫圖示，需要另外裝 Pillow

這是玩家自製的工具，和 Nexon、Toben Studio 無關。遊戲圖像的權利屬於 NEXON Korea Corp.