# sessions（例の拡張 `examples/plugins/sessions.py`）

| 保証 | 対応テスト |
|---|---|
| 2回目の生成では、中身の変わらないセッションの `show` を呼ばずにページを使い回す | `test_second_build_reuses_unchanged_pages` |
| `show` を呼び直すのは、セッションが更新されたときだけである | `test_updated_session_is_rebuilt`, `test_rebuilt_page_reuses_cached_show`, `test_issue_link_follows_issue_state` |
