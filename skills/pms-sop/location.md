# 定位

`onsite` 的打卡要附裝置定位。定位來源是有定位功能的裝置，目前只有 henry-laptop；每次都從它抓，抓到的座標直接採用。
PMS 只收裝置定位，不收 IP 推算的座標；桌機沒連 Wi-Fi 時抓到的精度是 50554 公尺，所以桌機上的 agent 也走 ssh。

## 1. 抓

抓兩次：寫草稿時抓一次，把定位來源和 `accuracy` 寫進草稿；Henry 同意後送出前再抓一次，用這次的座標送，定位才沒過期。`<skill 目錄>` 換成這份檔所在的目錄：

| agent 跑在哪 | 指令 |
|---|---|
| henry-laptop 的 WSL | `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w <skill 目錄>/scripts/gps.ps1)"` |
| henry-laptop 的 Windows | `powershell -NoProfile -ExecutionPolicy Bypass -File <skill 目錄>\scripts\gps.ps1` |
| 其他機器 | 下面的 ssh 指令（bash） |

```bash
ssh -o ConnectTimeout=10 laptop "powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand $(iconv -f UTF-8 -t UTF-16LE <skill 目錄>/scripts/gps.ps1 | base64 | tr -d '\n')"
```

成功時輸出一行 JSON：`latitude`、`longitude`、`accuracy`（公尺）、`capturedAt`，原樣當作 `gps` 參數。

## 2. 判斷

| 結果 | 決定 |
|---|---|
| 抓到座標 | 送：抓完 30 秒內呼叫寫入工具；超過 30 秒就重抓一次再送。`accuracy` 是多少都照送，數字只回報 |
| 沒有 JSON、ssh 不通、`gps.ps1` 回 permission denied（exit 2）或 15 秒抓不到（exit 1） | 改網頁：停止自動送出，告訴 Henry 原因，請 Henry 用 PMS 網頁打卡，並附上已同意的草稿供填寫 |

寫草稿那次就失敗：把原因寫進草稿，Henry 同意後再抓一次，仍失敗才改網頁。

**完成條件**：已回報定位來源、`accuracy` 數字（或失敗訊息），以及決定是「送」還是「改網頁」。
