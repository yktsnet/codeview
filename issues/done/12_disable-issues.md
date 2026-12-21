## アカウントの `issues = "none"` で Issue の取得と表示を無効化できるようにする
id: 12
branch-slug: disable-issues
status: close
type: feat
対象: codeview/config.py, codeview/plugins.py, codeview/issues.py, codeview/layout.py, tests/test_issues.py, docs/guarantees/issues.md, README.md, README.en.md, context/domain.md
目的: Issue の一覧・ページを使わない利用者が、`[[accounts]]` の設定（`check_every_hours` 等）を維持したまま Issue の取得と生成・左メニュー表示を止められるようにする。いまは `issues` が `"github"` か拡張モジュールしか受け付けず、トップの左メニューにも必ず `issues` が出るためオフにできない。
内容: `[[accounts]]` の `issues` に `"none"` を許す。`"none"` のアカウントでは Issue を集めず、ページも左メニューの項目も作らない。すべてのアカウントが `"none"` のときは、トップの左メニューに `issues` の見出しを出さず、`public/issues/` も作らない。
対象外: `[[accounts]]` 自体を 0 件（省略可）にすること（`check_every_hours` やアカウント境界を保つため、無効化は `issues = "none"` に絞る）。既存の `issues = "github"` や拡張の `issues()` の振る舞い変更。`examples/plugins/sessions.py` の削除。
仮定: 無効化の指定は既存キーと同じ文字列型の `issues = "none"` とする。`issues = "none"` のアカウントに `gh_config_dir` を書いた場合は、既存の保証どおり設定エラーとする。`issues = "none"` で remote ホストが `github.com` 以外（SSH 別名等）のアカウントのリポは、`build.py` の `github_links()` で GitHub とはみなさない（既存条件のまま）。
確認: 下の「確認」の節を見る
人が見るもの: なし

---

### 保証
- 新たに宣言する保証（`docs/guarantees/issues.md`）:
  - `issues = "none"` を設定したアカウントでは、`gh` を呼ばない
  - `issues = "none"` を設定したアカウントの Issue のページ（`/issues/<アカウント>/`）は作らず、トップと Issue 画面の左メニューにも出さない
  - すべてのアカウントが `issues = "none"` のときは、`public/issues/` を作らず、トップの左メニューに `issues` の見出しを出さない
- 維持する保証（`docs/guarantees/issues.md`・`docs/guarantees/config.md` から）:
  - GitHub の Issue のページには、本文とコメントを古い順に出し、生の HTML をエスケープし、相対パスでリンクする
  - あるリポの Issue の取得に失敗しても build は止まらず、一覧と標準エラーに `fetch failed: <リポ>` を出す
  - Issue の一覧はアカウントごとに分け、`gh_config_dir` を設定したアカウントはその config dir で `gh` を呼ぶ
  - `issues` が `github` でないアカウントに `gh_config_dir` を書くと、非0で終わる
  - `[[accounts]]` が3つ以上なら、`1 to 2` を含むエラーで非0で終わり、`public/` を作らない

### 確認
1. `nix develop -c pytest -q` が通る
2. 新しいテスト（`tests/test_issues.py`）で、2アカウントのうち片方を `issues = "none"` にして build し、次を確かめる
   - `"none"` にしたアカウントのリポでは `gh` が呼ばれない（`site.gh_calls()` に含まれない）
   - `public/issues/<無効アカウント>/` が存在しない
   - `public/index.html` の左メニューに有効アカウントのリンクがあり、無効アカウントのリンクが無い
   - 有効アカウントの Issue ページの左メニュー（`.tabs`）に無効アカウントのリンクが無い
3. 新しいテスト（`tests/test_issues.py`）で、全アカウントを `issues = "none"` にして build し、次を確かめる
   - `site.gh_calls()` が空である
   - `public/issues/` が存在しない
   - `public/index.html` に `<h2 class="dhead">issues</h2>` が無い
4. 新しいテスト（`tests/test_issues.py`）で、`issues = "none"` のアカウントに `gh_config_dir` を書くと、非0で終わり `public/` を作らないことを確かめる
5. `docs/guarantees/issues.md` に新たに宣言する保証の3行と対応テストが載っている
6. `README.md`・`README.en.md`・`context/domain.md` に `issues = "none"` の説明がある

### codeview/config.py
- `Account`（L34-43）の `issues` コメントに `"none"` を足す。
- `_accounts`（L155-160）で `issues not in ("github", "none") and issues not in plugins` を検証し、エラーメッセージを `'issues' must be "github", "none", or a module in [plugins] modules` にする。
- `gh_config_dir` チェック（L161-163）は `if gh_dir and issues != "github":` のままなので、`issues = "none"` でも自動で弾かれる。

### codeview/plugins.py
- `load`（L111-116）の `if account.issues != "github" ...` を `if account.issues not in ("github", "none") ...` に改め、`"none"` に対してプラグインの `issues()` を要求しないようにする。

### codeview/issues.py
- `collect`（L168-199）で、`active = [a for a in ctx.config.accounts if a.issues != "none"]` を対象にし、`issues`・`failed`・`owned` のキーを `active` のアカウントだけにする。リポの振り分けでは `if name in owned:` で振り分け、`"none"` のアカウントのリポで `KeyError` を起こさないようにする。
- これにより `"none"` のアカウントでは `plugins.issues()` も `_fetch_github()` も呼ばれず、`board.issues` / `board.failed` にも現れない。

### codeview/layout.py
- `index_side`（L300-310）で、`if board.issues:` のときだけ `<h2 class="dhead">issues</h2>` とアカウント行を `blocks` に足す。
- `issues_pages`（L612）は `board.issues.items()` を回しているため、`board.issues` に含まれないアカウントのページや `public/issues/` は作られない。

### docs/guarantees/issues.md・README.md・README.en.md・context/domain.md
- `docs/guarantees/issues.md` の「GitHub の Issue の取得と一覧」（または見出し名を「Issue の取得と一覧」等に揃えた表）に、新たに宣言する保証の3行を承認された文のまま足す。
- `README.md`・`README.en.md` の `[[accounts]]` の `issues` 説明、および `context/domain.md` の「Issue の取り込み元」に `none` を追記する。
