---
name: md-to-pdf-workflow
description: md 轉 PDF：文件要當附件傳給人（私訊、email）時使用。
---

# md 轉 PDF 的個人用法

`md-to-pdf`（npm，用 Chrome 印）負責轉檔，選項看它的 `--help`；這份只寫個人偏好和這台機器的設定。坑和實測紀錄在 [reference.md](reference.md)。

## 步驟

1. **轉檔**：`SKILL_DIR` 是這份 SKILL.md 所在的資料夾。PDF 產在 md 旁邊、同檔名。

   ```bash
   CHROME=$(ls ~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | head -1)
   printf '{"launch_options":{"executablePath":"%s","args":["--no-sandbox"]}}' "$CHROME" > /tmp/md-to-pdf.json
   PUPPETEER_SKIP_DOWNLOAD=1 timeout 120 npx -y md-to-pdf@5.2.5 \
     --config-file /tmp/md-to-pdf.json --css "$(cat "$SKILL_DIR/pdf.css")" 文件.md
   ```

   `CHROME` 是空的（沒裝 playwright 的 Chrome）時，拿掉 `--config-file` 和 `PUPPETEER_SKIP_DOWNLOAD`，讓 puppeteer 自己下載。

2. **檢查**：每頁轉成圖逐頁看，三項都對才算完成。

   ```bash
   pdffonts 文件.pdf | grep -E 'CJKjp|DejaVuSansMono' || echo 字型 OK
   pdftoppm -r 80 -png 文件.pdf /tmp/pdf-check
   ```

   - 中文是繁中字形（`pdffonts` 沒有 `CJKjp`）。
   - code block 裡的箭頭、縮排上下對齊，長行沒有折行。
   - 表格和 code 沒超出頁面右邊。
