# Concepts and boundaries

- **The package and the user's repo**: the package (this repo) holds only the generator. Config, plugins, output and the publish branch live in a separate repo owned by the user (the published repo). Do not put user-specific values or output in the package
- **Roots (`[[roots]]`) and groups**: the unit of which repos are read. `path` is one repo, `children` is every git repo directly below. The group name is used for page headings and for assignment to accounts
- **Accounts (`[[accounts]]`)**: the unit that separates Issue import and display. One or two. A repo belongs to an account by its remote host or group. No Issue references across accounts. GitHub import can use a separate `gh_config_dir` per account
- **Issue sources**: the standard one is GitHub (open Issues). `none` disables it. Otherwise the plugin's `issues()` returns them. GitHub bodies are treated as other people's text; only a plugin source can set `trusted`
- **Plugins**: Python modules kept outside the package. The package only calls fixed hooks and knows nothing of a plugin's internals
- **Output and publishing**: `public/` and `functions/` contain the code of all repos. They are not for publishing openly; serve them only behind Cloudflare Access. `*.pages.dev` is blocked by `_middleware.js`
