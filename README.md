[🇬🇧 English](README.md) | [🇯🇵 日本語](README.ja.md)

# codeview

[![ci](https://github.com/yktsnet/codeview/actions/workflows/ci.yml/badge.svg)](https://github.com/yktsnet/codeview/actions/workflows/ci.yml)

Turns your local git repositories and their GitHub issues into static HTML, and serves them through Cloudflare Pages + Access as a code browser only you can read.

- **Read every repo in one place**: your local repos listed by root, with the code highlighted
- **HTML documents render in place**: a `.html` file in a repo is shown rendered, with its source on the same page. Its scripts run in a sandbox, cut off from codeview. The frame grows to fit its content, so even on a phone you scroll only one page
- **All issues in one place too**: open issues from every repo in a single list
- **Multiple GitHub accounts**: pull issues from separate accounts, such as personal and work, and keep them apart
- **Light on a phone**: static HTML that's readable without JavaScript, so it opens quickly when you're out
- **Extensible**: a single Python module can add your own pages or an issue source. A bundled example shows Claude Code session history ([Extensions](#extensions))

<p>
  <img src="docs/screenshots/issues.png" alt="Issues: open issues listed with Open and Draft badges" width="640">
</p>
<p>
  <img src="docs/screenshots/code.png" alt="Code page on a desktop: a highlighted file with the Copy file button" width="640">
  <img src="docs/screenshots/code-mobile.png" alt="The same page on a phone, with lines wrapped" width="200">
</p>

## Quick Start

You need `git`, plus an authenticated `gh` if you want issues. Python 3.11 or later.

```sh
# Nix
nix profile install github:yktsnet/codeview

# pip
pip install git+https://github.com/yktsnet/codeview
```

Write a `codeview.toml` in the directory you will work from.

```toml
[[roots]]
group = "src"
children = "~/src"     # read every git repository directly under it

[[accounts]]
name = "me"
hosts = ["github.com"]
groups = ["src"]
```

```sh
codeview build   # generate ./public/ and ./functions/
codeview serve   # check it at http://localhost:8787
```

`codeview build --incremental` rebuilds only the repositories whose inputs changed since the last `--incremental` run. The output is the same as a full rebuild, and if nothing changed it writes nothing. The record of the last inputs is kept in `.codeview-build.json` next to `public/`.

No server is needed: you can read the output by opening `public/index.html` in a browser (links are relative). Links in pages that an extension writes in `build()` are up to the extension, including whether they're relative.

That is enough to read locally. To read over the internet, continue to [Publishing](#publishing) below.

## Configuration

The config is TOML, read from the `CODEVIEW_CONFIG` environment variable, or `codeview.toml` in the working directory if unset. If it is missing, malformed or has unknown keys, codeview prints `error:` and stops before generating anything.

| Section | Meaning |
|---|---|
| `[[roots]]` | Where to scan. A `group`, plus exactly one of `path` (that directory is one repository) or `children` (every git repository directly under it). The order is the order of the groups in the left menu on the top page. Within a group, repositories with more files come first |
| `[scan]` | `skip_dirs` (directory names not to scan), `exclude_prefixes` (path prefixes not to output), `skip_exts` (extensions not to output). To add exclusions for one repository, put `skip_exts` and `exclude_prefixes` in `[scan.repos."<slug>"]` (added to the global values; the slug is the repository's path in the output) |
| `[[accounts]]` | The unit issues are grouped by; 1 or 2 of them. `name`, `hosts` (hosts of the `origin` remote), `groups` (the fallback when there is no remote), `issues` (the default `github`, `none` to disable issues, or the module name of an extension that returns issues), `gh_config_dir` (the gh config dir used when `issues = "github"`), `check_every_hours` (how often, in whole hours, `publish --if-changed` looks for changes in this account's repos; checked on every run when omitted) |
| `[publish]` | The `remote` (default `origin`) and `branch` (default `deploy`) to publish to |
| `[plugins]` | Extensions to load (`modules`). Per-extension settings go in `[plugins.<last part of the module name>]` |

To drop images from one image-heavy repository only (other repositories keep the global `[scan]`):

```toml
[scan.repos."hi"]
skip_exts = [".png", ".jpg"]
exclude_prefixes = ["assets/"]
```

For a second account, add another `[[accounts]]` block. This example reaches the work GitHub through an SSH Host alias (`github-work`).

```toml
[[accounts]]
name = "me"
hosts = ["github.com"]
groups = ["own"]

[[accounts]]
name = "work"
hosts = ["github-work"]
groups = ["work"]
gh_config_dir = "~/.config/gh-work"   # config dir where you ran gh auth login with the work account
```

## Extensions

The core outputs only code and issues. Anything else comes from the Python modules listed in `[plugins] modules`. Place them in the same directory as the config file. If loading fails, codeview stops before generating anything.

An extension defines only the functions it needs from this list.

| Function | Role |
|---|---|
| `css(ctx)` | Appended to the end of the core CSS |
| `side(ctx)` | HTML inserted at the top of the left menu on the top page |
| `home(ctx)` | HTML shown on the right of the top page. `None` shows nothing |
| `build(ctx)` | Writes its own pages into `public/` and `functions/` |
| `before_publish(ctx)` | Called before publish detects changes |
| `fingerprint(ctx)` | One line added to change detection |
| `issues(ctx, account, repos)` | When an account's `issues` names this module, returns that account's open issues (`codeview.issues.Issue`) |

`ctx` holds the config, the scanned repositories, the output directories, the `[plugins.<name>]` table (`ctx.options`), and `ctx.read(repo, path)` to read a file at HEAD.

### Example: show Claude Code sessions

[`examples/plugins/sessions.py`](examples/plugins/sessions.py) reads Claude Code sessions from [ccreel](https://github.com/yktsnet/ccreel)'s `list --json` / `show --json` and adds a list page and a page per session. It needs `ccreel` on your `PATH`. Copy it next to `codeview.toml` and list it in the config to try it.

```toml
[plugins]
modules = ["sessions"]

[plugins.sessions]
days = 14   # how far back to show (default 30)
```

A `sessions` entry appears in the left menu of the top page, and each session page links to its issue and repository. The available keys are described at the top of `sessions.py`.

<p>
  <img src="docs/screenshots/sessions.png" alt="A session page. The title, repository, issue number, and branch, followed by the resume command and the prompts and replies turn by turn" width="640">
</p>

## Publishing

The generated files contain the code of every repository. **Keep the repository you publish from (the one holding `codeview.toml`) private, and never put the generated files anywhere public.**

```mermaid
flowchart TD
  subgraph local["Local machine"]
    repos["📚 Scanned repositories"] --> build["🔨 codeview publish<br/>(build)"]
  end
  build -- "force push<br/>single parentless commit" --> deploy["📦 Publishing repository (private)<br/>deploy branch"]
  subgraph cf["Cloudflare"]
    pages["☁️ Pages"] --> access["🔐 Access<br/>(only your email allowed)"]
    pages --> dev["🚫 *.pages.dev<br/>404 by _middleware.js"]
  end
  deploy -- "GitHub integration" --> pages
  access --> phone["📱 Browser"]
```

### Publish

```sh
codeview publish               # build --incremental and push to the deploy branch
codeview publish --dry-run     # create the commit without pushing
codeview publish --if-changed  # do nothing if nothing changed since the last run (for scheduled runs)
```

`publish` creates a single parentless commit holding only `public/` and `functions/`, and force-pushes it to the `[publish]` branch. It does not touch the working tree or the index. Cloudflare Pages watches that branch, so the push triggers the deployment. Day-to-day publishing needs no Cloudflare API token.

`--if-changed` looks at commits in the scanned repos and in the publishing repo, the codeview version, and the extensions' `fingerprint()`. A change in GitHub issues alone does not publish; the issues go out with the next publish triggered by any of those changes.

### One-time: Cloudflare setup

```sh
export CF_API_TOKEN=... CF_ACCOUNT_ID=...   # or point CF_ENV_FILE at a dotenv-style file
codeview cf-setup code.example.net          # create the Pages project, custom domain, DNS and Access
codeview cf-status                          # show the project and recent deployments
```

Prerequisites:

- The domain's zone is on Cloudflare, and Cloudflare Zero Trust (Access) is enabled
- Your GitHub account is connected to Cloudflare Pages and can read the publishing repository
- The API token can edit Pages, DNS and Access (apps and policies)

`cf-setup` allows only the email address from `git config user.email`. Before using the site, run the checks it prints at the end in a private window: the site asks you to log in, `*.pages.dev` returns 404, and you can read the site after logging in.

`<project>.pages.dev` cannot be protected by Access. The `functions/_middleware.js` written by build blocks it by returning 404 for requests to that host.

## Scope

- Only each repository's HEAD is read. Uncommitted changes, history, branches, tags and diffs are not shown
- Files over 512 KiB and binary files are not shown, except images up to 5 MiB
- Cloudflare Pages + Access is the only intended host. The output is static files and can go elsewhere, but `cf-setup` and `_middleware.js` are for Cloudflare
- Cloudflare Pages allows 20,000 files per deployment. `build` warns above that, and `publish` stops without pushing
- Up to two accounts

The externally visible behavior pinned by tests is listed in the [guarantee list](docs/guarantees.md), generated from the `Guarantee:` comments right before the tests.

## Design Decisions

- **The publish branch is recreated every time.** Nearly every generated file changes on each run, so accumulating history would make the repository grow without bound
- **Generation runs locally.** It reads your local repositories, so it does not run in CI. A push stays an ordinary push, and publishing happens only when you run `publish`
- **GitHub text is not trusted.** Text that other people wrote is rendered behind your own Access, so codeview doesn't output its raw HTML or scripts. Only an extension's issue source can allow raw HTML with `trusted`
- **The core holds no user values.** Scan targets, accounts and the publish target live in `codeview.toml` in the user's repository; the core holds only the generator

## Local Development

```sh
nix develop
nix develop -c pytest -q
```

## License

[MIT](LICENSE)
