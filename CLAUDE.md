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
