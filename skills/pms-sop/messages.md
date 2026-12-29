# PMS 私訊與附檔

附檔 agent 自己傳得了：MCP 工具負責 prepare／complete／send，檔案內容用 `curl` PUT 上去。使用者要附檔時，照下面步驟直接傳完。

## 步驟

1. **找對象**：用 `query_messages`（candidates）查對方的 `peerId`。`query_people` 的 remote_directory 需要 `directory.view` 權限，會失敗。已有對話時用 `query_messages open_dm {peerId}` 拿對話 `id`；後面的步驟帶 `peerId` 或 `id` 擇一。
2. **準備上傳**：`manage_messages prepare_upload {peerId|id, filename, byteSize, contentType, clientMutationId}`，拿 `sessionId`。
3. **上傳檔案**：MCP 工具不收檔案內容，PUT 要 Bearer token。token 是 `~/.claude/.credentials.json` 的 `mcpOAuth` 裡，key 以 `pms|` 開頭那筆的 `accessToken`；只放進 shell 變數帶入 header，不輸出到畫面或檔案。

   ```bash
   TENANT=tnt_6b24e7fe8a974ac6850f84557cfc15ce
   TOKEN=$(jq -r '.mcpOAuth | to_entries[] | select(.key|startswith("pms|")) | .value.accessToken' ~/.claude/.credentials.json)
   curl -fsS -X PUT "https://pms.teamsync.com.tw/api/c/$TENANT/messages/images/$SESSION_ID/parts/1" \
     -H "Authorization: Bearer $TOKEN" \
     -H "X-Senyu-MCP-Resource: https://pms.teamsync.com.tw/c/$TENANT/mcp" \
     -H "X-Content-SHA256: $(sha256sum "$FILE" | cut -d' ' -f1)" \
     -H "Content-Type: application/octet-stream" \
     --data-binary @"$FILE"
   ```

4. **完成並送出**：`complete_upload {peerId|id, sessionId, clientMutationId}`，再 `send {peerId|id, uploadSessionIds, markdownBody, clientMutationId}`。
5. **讀回**：`query_messages`（conversation）讀回剛送的訊息，附件檔名與大小都對上才算完成。
