# Skill 可以附帶 CLI 與腳本，照誰維護決定放 agent-config 還是 dotfiles

官方工具優先（dotfiles [ADR 0008](https://github.com/henry5720/dotfiles/blob/main/docs/adr/0008-reuse-official-tools.md)）之後，
容易推成「agent-config 只放 skill 專用、沒有獨立用途的輔助腳本」。這條太嚴：`device-access`、`remote-access`
這類腳本人也會直接跑，照那條就得搬去 dotfiles，跟 skill 分開維護，skill 改步驟時腳本不會跟著改。

改成照誰維護決定放哪：

| 腳本 | 放哪 |
|---|---|
| skill 流程要呼叫、跟 skill 一起改的（可以是完整 CLI，人也能直接跑） | agent-config 的 `skills/<名字>/scripts/`，測試放 `tests/` |
| 共用任務（mise 全域 Task）或工作環境要用的 | dotfiles；共用任務不依賴 Skillshare，所以不呼叫 skill 腳本 |

## 取捨

- 不強制移除既有 skill 腳本，也不為了「人也能用」把它們搬去 dotfiles；遷移照[腳本盤點](../skills/script-inventory.md)逐項驗過才做。
- 新腳本仍照 dotfiles [〈新工具怎麼整合〉](https://github.com/henry5720/dotfiles/blob/main/docs/architecture.md#新工具怎麼整合)的順序挑：官方指令夠用就不寫。腳本可以附帶，不代表每支 skill 都該附。
- 代價：人要用 skill 腳本得先裝 agent-config。人日常要跑、又不想依賴 Skillshare 的流程，做成 dotfiles 的共用任務。
