# codeview

@context/conventions.md
@context/structure.md
@context/domain.md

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

`codeview publish` (force push to the publish branch) and `codeview cf-setup` (creates Cloudflare resources) have external side effects, so Agents do not run them.

## 検証手段

```bash
nix develop -c pytest -q
```

## Guarantees

What codeview promises to the outside (the behavior of `build` / `publish` seen from outside, the validation of `codeview.toml`, the extension interface, and the example extension `examples/plugins/sessions.py`) is written as `# Guarantee: <one English sentence>` right before the test that holds it. `serve`, `cf-setup`, `cf-status`, page appearance and screen behavior checked by hand are not guarantees.

- Before adding, changing or removing a guarantee, put the English sentence and its Japanese translation in the issue's 保証 section and get the user's approval
- After editing the comments, regenerate `docs/guarantees.md` with `python3 .claude/scripts/guarantees.py list --write`. Do not edit it by hand
- Before committing, run `python3 .claude/scripts/guarantees.py changed` and ask the user about any existing guarantee it reports that was not approved
