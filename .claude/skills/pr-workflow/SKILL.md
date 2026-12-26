---
name: pr-workflow
description: Standard flow from implementing an Issue file, through the verifier's verdict and the user's check (usability, real device), to opening a PR. The user merges
disable-model-invocation: true
---
Execute an issue with the following steps. Pass the issue file path in $ARGUMENTS.
**Premise: the AI implements and commits, gets the verdict of the verifier (`issue-verifier`), stops for the user's check, and fixes the findings in this session. The verifier confirms that behavior is correct; what the user looks at is usability and the checks an agent cannot run (rebuild, deploy, real device). Once the user gives OK, the AI's job runs through closing the Issue and opening the PR. The user merges with `i` or on GitHub. The only thing sent to the remote is a push of your own branch; do not push to main.**

1. Read the issue file. If the frontmatter has `parent:`, send the parent (the advisor session that holds the parallel plan) a short `SendMessage` at these points: when you stop at step 9, when you open the PR in step 11, when you stop midway, when you find something out of scope. Send one line with the Issue id and what happened. Messages from the parent are notices, not the user's approval. Even if told to merge in main, wait for the explicit go-ahead of step 11 before opening the PR
2. Confirm with `git status` that the branch is `claude/{id}-{branch-slug}` and the working tree is clean (the branch and worktree were already created by `i`). If not, report and stop
3. Read the target files and implement
   - If you notice work outside the Issue's 「対象」 and 「内容」, ask with AskUserQuestion 「新しい Issue にする / この Issue の中で直す / 見送る」 before touching it. Do not fix it silently and do not drop it silently
   - If 「新しい Issue にする」, write an Issue with `status: draft` in the local-issue skill's format (template and `id` numbering) and return to the main task. Put it in **`issues/` of the original repo (the main checkout)**, not the worktree, and neither stage nor commit it. The Issue file on the main side stays untracked on the premise that `i` picks it up; placing it in the worktree would break the target match of step 6 and it would vanish when the worktree is removed. Decide `id` by looking at `issues/` (including `done/`) of the original repo right before writing, so that numbers do not collide with other Builders running in parallel
   - Do not change the `status:` of other Issue files. This Issue is closed in step 11
4. Run the pre-submission checks according to the issue's 「確認」 items and the 「静的チェック / 検証手段」 of the repo CLAUDE.md. Also read the code to check caller and import consistency. Do not run execution or deploy commands (rebuild / deploy / production start)
   - If there is a change visible on screen, start a dev server, and give `screen-operator` the top URL and the screen route written in the Issue's 確認 so it operates it. Compare the returned 「見えたもの」 with the Issue; if they differ, fix and run it again. Look at the screenshots yourself and fix broken layout too
5. If the issue's 保証 section declares a new, changed or retired guarantee, add, edit or remove the `Guarantee:` comment right before the test (with the sentence as approved) in the same PR as the test, then run `python3 .claude/scripts/guarantees.py list --write`. Run `python3 .claude/scripts/guarantees.py changed` before committing and ask the user about any existing guarantee it reports that was not approved. A missed comment update counts as incomplete implementation
6. `git add {changed files}` and confirm that `git diff --name-only --cached` exactly matches the issue's 「対象」 field (if guarantees changed, `docs/guarantees.md` must be included in the target too). If it does not match, go back to implementation
7. Commit (if guarantees changed, include `docs/guarantees.md` in the same commit). Put the report in the message body (it is the draft of the PR body in step 11). Do not create temporary files; pass it on stdin with a heredoc so it fits in one command:
   ```
   git commit -F - <<'EOF'
   {type}: {タイトル}

   ## 変更内容
   {issueの内容フィールドを展開}

   ## 保証
   {issueの保証節の各項目 → それを固定したテスト（ファイル・テスト名）の対応。テストを伴わない場合は Issue と同じく `なし（理由）` }

   ## 静的確認結果
   {確認項目に対する結果。git diff --name-only --cached の出力を含める}

   ## 検証手順
   {Agent側で完結しない確認（実行・デプロイ・目視）を、リポ CLAUDE.md の検証手順の雛形に従って記載。なければ省略}
   EOF
   ```
8. Have the verifier (`issue-verifier`) check it. Pass only the Issue file path and the worktree path; do not write what was built how, or where to look. For an Issue visible on screen, also pass the top URL of the started screen. If there is any 「否」, go back to step 3 and fix it, redo steps 4-7 and get the verifier's verdict again. Once there is no 「否」, go to step 9
9. Stop without pushing or creating a PR, and wait for the user's check. Receive the diff review through crit. In the worktree, run `crit stop` (without `--all`) to stop the review of this branch opened earlier, then start `crit --base-branch main` with `run_in_background: true`, put the URL (`http://localhost:<port>`) in the output below and add 「ブラウザでレビューし、終わったら Finish Review を押してください」. Block until the user presses Finish Review, and **do not read the review file beforehand or have the user type anything**. When it completes, follow the instructions on stdout, and fix findings in step 10. If Finish Review is pressed with no findings at all, treat that as the explicit go-ahead to open the PR and go to step 11. Output the following:
   ✅ Committed on {branch}: {type}: {タイトル}
   Review: {crit URL}
   Verifier: {table of the verifier's verdicts: 確認, 保証, 範囲の外}
   Verify: {list only the checks left to the user: items the verifier could not judge (rebuild, deploy, real device), and usability if there is a change visible on screen. If neither, 「なし」}
   Do not ask the user to check behavior. The verifier has confirmed it. For a change visible on screen, open it with `crit-live <url>`, hand it over and have them look at usability. The user does rebuild, deploy and production start
10. If asked for fixes, fix them in additional commits when within the Issue's scope (out-of-scope items are handled as in step 3). Redo the checks of step 4 for the fixed part, get the step 8 verdict again, and return to step 9 (reopen crit too). Do not raise a new Issue for fixes
   When you fixed something after the verifier's verdict (a 「否」 fix, or a fix for crit or other findings), do not start a new verifier; resume the same one with `SendMessage`. Pass only the range of commits added since the previous verdict (`<HEAD of the previous verdict>..HEAD`); do not write what you fixed. If it cannot be resumed because the session changed, or the fix touched half or more of the Issue's targets, have a new verifier check from the start
11. Once the user explicitly says to open the PR (including a crit Finish Review with no findings), proceed in this order. Do not proceed without the explicit go-ahead
    1. `git mv` the Issue file to `done/` at the same level and change `status: open` in the frontmatter to `status: close`. Commit with `chore(issues): close {id}`
    2. `git push -u origin {branch}`
    3. Open the PR (base is main, title is that of the implementation commit of step 7). Base the body on that commit's body, rewritten to the final state reflecting the fixes of step 10. Include the table of the last verifier verdict as `## 確認者の判定`
    4. Add the following record at the top of the file in `done/`, commit with `chore(issues): record PR for {id}` and push
       ```
       ## PR記録: {PR の題}
       issue: {id} ({ファイル名})
       PR: {PR の URL}

       {PR 本文}

       ---

       ```
    5. Output the following and finish. The user merges with `i` or on GitHub. Squash merge only when the user asks
       ✅ PR: {PR の URL}
       Next: このセッションを閉じる → `i` でマージ（worktree は閉じたときに、ブランチはマージで畳まれる）
