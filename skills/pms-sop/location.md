# 定位

`onsite` 打卡要附當次的裝置定位。Henry 同意草稿後抓一次，抓完立刻送；座標照抓到的送，`accuracy` 和座標寫在打卡後的回報。

定位來源：henry-laptop（ssh 別名 `laptop`）。`<skill 目錄>` 換成這份檔所在的目錄：

```bash
ssh -o ConnectTimeout=10 laptop "powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand $(iconv -f UTF-8 -t UTF-16LE <skill 目錄>/scripts/gps.ps1 | base64 | tr -d '\n')"
```

成功時輸出一行 JSON，原樣當作 `gps` 參數。

## 坑

- ssh 跑 PowerShell 用 `-EncodedCommand`，照上面那行。
- 在 henry-laptop 的 WSL 裡直接跑 `gps.ps1`：`powershell.exe` 寫全路徑 `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe`。
- `gps.ps1` 只能有 ASCII 字元。
- exit 2（permission denied）：Windows 設定沒開「允許桌面應用程式存取您的位置」。
- PMS 只收裝置定位，不收 IP 推算的座標。

## 沒有座標時

沒有 JSON、ssh 不通、`gps.ps1` exit 1 或 2：改用網頁。告訴 Henry 原因，請 Henry 用 PMS 網頁打卡，附上已同意的草稿供填寫。
