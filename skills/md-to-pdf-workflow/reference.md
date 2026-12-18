# md 轉 PDF：坑和實測

2026-12-18 在 aarch64（Ubuntu 24.04）用一份含表格、箭頭流程圖的中文提案實測。

## 選工具

| | `md-to-pdf`（Chrome 印） | pandoc + typst |
| --- | --- | --- |
| 中文、表格 | 正常，表格有框線 | 左右對齊把中文字距拉開；表格置中、窄欄一字一行 |
| 連結 | 藍字 | 看不出是連結 |
| 其他 | — | 預設把 `@muse.ai` 當引用報錯，要 `-f gfm` |

選 `md-to-pdf`。版本釘 5.2.5：它的 HTML 寫死 `<html>` 沒有 `lang`，升版時重看 `pdf.css` 還需不需要。

## 字型

- 內建 CSS 的內文字型（`system-ui`、`Ubuntu`…）和 `monospace` 都沒有中文，中文由 fontconfig 補；頁面沒有 `lang` 時補到日文字形（`NotoSansCJKjp`）。
- 用 script 設 `document.documentElement.lang="zh-TW"` 能讓內文自動挑繁中，Chrome `--lang=zh-TW` 沒效果。
- 但 code block 對齊一定要寫字型名稱：`monospace` 對到 `DejaVu Sans Mono`，中文從別的字型補，兩個英文字不等於一個中文字寬，箭頭就歪。既然要寫名稱，內文也一起指定，不另外設 `lang`。
- `font-family` 不加 `!important` 蓋不過內建 CSS，code 仍是 `DejaVuSansMono`。
- 沒裝 Noto CJK 的機器會退回系統預設：轉得出來，但中文字形和對齊不保證。

## 這台機器

- aarch64 沒有 puppeteer 的 Chrome，用 playwright 下載的那個，要加 `--no-sandbox`。
- CSS 寫進 `--config-file` 的 `css` 欄位那次 `md-to-pdf` 卡住不結束（原因沒查），改用 `--css` 參數就正常；所以指令加 `timeout`。
