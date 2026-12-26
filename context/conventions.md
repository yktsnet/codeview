# Conventions

- Keep the dependencies to `pygments` and `markdown` only. HTTP uses `urllib`; the external commands `git` and `gh` are called via `subprocess`
- Stop on config errors with `config.ConfigError` and on plugin load failures with `plugins.PluginError`. Do not continue with defaults. Treat unknown keys as errors too
- `ConfigError` / `PluginError` messages are written in English to be shown to the user as is
- `config.load()` and `plugins.load()` cache within the process. Tests call the generator in a separate process per case
- Each command has `main(argv) -> int` and gets a one-line description in `COMMANDS` of `codeview/__main__.py`
- The plugin hooks (the functions in the `plugins.py` docstring) are public API. Changing names or arguments breaks users' plugins
- Generated pages are static HTML readable without JavaScript. CSS is a single sheet in `style.py`, with a hash of its content in the file name
- GitHub Issue bodies contain other people's text, so do not emit raw HTML (`Issue.trusted = False`)
- The publish branch is recreated every time as a single parentless commit. Do not touch the working tree or index
