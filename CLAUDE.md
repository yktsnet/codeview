# codeview

## Phase

Issue-driven phase.

## Commands

```bash
nix develop                   # provides python (pygments, markdown, pytest), git and gh
nix build                     # ./result/bin/codeview
codeview build                # read codeview.toml in the working directory and write public/ and functions/
codeview build --incremental  # rebuild only repos whose inputs changed since last time. Does nothing if unchanged
codeview serve                # serve public/ locally (Functions do not run)
```

`codeview publish` (force push to the publish branch) and `codeview cf-setup` (creates Cloudflare resources) have external side effects, so agents do not run them.

## Concepts and boundaries

- **The package and the user's repo**: the package (this repo) holds only the generator. Config, plugins, output and the publish branch live in a separate repo owned by the user (the publishing repo). Do not put user-specific values or output in the package
- **Roots (`[[roots]]`) and groups**: these decide which repos are read. `path` is one repo, `children` is every git repo directly below. The group name is used for page headings and for assignment to accounts
- **Accounts (`[[accounts]]`)**: Issues are imported and shown per account. There are one or two. A repo belongs to an account by its remote host or group. No Issue references across accounts. GitHub import can use a separate `gh_config_dir` per account
- **Issue sources**: the default is GitHub (open Issues). `none` disables it. With any other value, the named plugin's `issues()` returns them. GitHub bodies are treated as other people's text; only a plugin source can set `trusted`
- **Plugins**: Python modules kept outside the package. The package only calls fixed hooks and knows nothing of a plugin's internals
- **Output and publishing**: `public/` and `functions/` contain the code of all repos. Don't put them anywhere public; serve them only behind Cloudflare Access. `*.pages.dev` is blocked by `_middleware.js`

## Data flow

1. `config.load()` reads `CODEVIEW_CONFIG` or `codeview.toml` in the working directory
2. `plugins.context()` lists repos from `[[roots]]` and assigns slugs (`group/name` only when repo names collide)
3. `issues.collect()` gathers Issues per account and builds an index from files to Issues
4. `build.build_repo()` turns each repo's HEAD files into pages
5. `layout.build_index()` and `issues_pages()` write the top and Issue pages, and plugins' `build()` adds their own pages
6. `publish` computes a hash (HEADs of scanned repos per account, HEAD of the config repo, package version, plugins' `fingerprint()`), puts `public/` and `functions/` on a temporary index and force pushes to the publish branch. Cloudflare Pages serves that branch

## Conventions

- Keep the dependencies to `pygments` and `markdown` only. HTTP uses `urllib`; the external commands `git` and `gh` are called via `subprocess`
- Stop on config errors with `config.ConfigError` and on plugin load failures with `plugins.PluginError`. Do not continue with defaults. Treat unknown keys as errors too
- `ConfigError` / `PluginError` messages are written in English to be shown to the user as is
- `config.load()` and `plugins.load()` cache within the process. Tests call the generator in a separate process per case
- Each command has `main(argv) -> int` and gets a one-line description in `COMMANDS` of `codeview/__main__.py`
- The plugin hooks (the functions in the `plugins.py` docstring) are public API. Changing names or arguments breaks users' plugins
- Generated pages are static HTML readable without JavaScript. CSS is a single sheet in `style.py`, with a hash of its content in the file name
- GitHub Issue bodies contain other people's text, so do not emit raw HTML (`Issue.trusted = False`)
- The publish branch is recreated every time as a single parentless commit. Do not touch the working tree or index

## 検証手段

```bash
nix develop -c pytest -q
```

## Guarantees

What codeview promises to the outside (the behavior of `build` / `publish` seen from outside, the validation of `codeview.toml`, the extension interface, and the example extension `examples/plugins/sessions.py`) is written as `# Guarantee: <one English sentence>` right before the test that holds it. `serve`, `cf-setup`, `cf-status`, page appearance, and screen behavior checked by hand are not covered.

- Before adding, changing or removing a guarantee, put the English sentence and its Japanese translation in the issue's 保証 section and get the user's approval
- After editing the comments, regenerate `docs/guarantees.md` with `python3 .claude/scripts/guarantees.py list --write`. Do not edit it by hand
- Before committing, run `python3 .claude/scripts/guarantees.py changed` and ask the user about any existing guarantee it reports that was not approved
