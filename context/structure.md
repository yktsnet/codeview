# Structure

```
codeview/
  __main__.py    command dispatch (build / serve / publish / cf-setup / cf-status)
  config.py      loading and validation of codeview.toml
  repo.py        lists scanned repos, reads HEAD files and blobs, decides the account from the remote
  issues.py      collects open Issues per account (GitHub via gh, otherwise plugins)
  plugins.py     plugin loading and calls through fixed hooks
  render.py      code highlighting, Markdown rendering and sanitizing
  layout.py      page frame, listings, top page, Issue pages
  style.py       CSS and the contents of functions/_middleware.js
  build.py       the generator itself
  publish.py     build, then push to the publish branch
  cloudflare.py  Cloudflare API and credentials
  cf_setup.py    creates the Pages project, custom domain and Access
  cf_status.py   shows the Pages project and recent deployments
examples/
  plugins/
    sessions.py  example plugin. Turns ccreel sessions into list and transcript pages (not part of the package)
tests/
  conftest.py    fixtures that create sample repos, config and a fake gh
  test_*.py      externally observed behavior of build, issues, plugins and publish
  test_example_sessions.py  behavior of the example plugin sessions.py, checked with a fake ccreel
```

## Data flow

1. `config.load()` reads `CODEVIEW_CONFIG` or `codeview.toml` in the working directory
2. `plugins.context()` lists repos from `[[roots]]` and assigns slugs (`group/name` only when repo names collide)
3. `issues.collect()` gathers Issues per account and builds an index from files to Issues
4. `build.build_repo()` turns each repo's HEAD files into pages
5. `layout.build_index()` and `issues_pages()` write the top and Issue pages, and plugins' `build()` adds their own pages
6. `publish` takes a hash (HEADs of scanned repos per account, HEAD of the config repo, package version, plugins' `fingerprint()`), puts `public/` and `functions/` on a temporary index and force pushes to the publish branch. Cloudflare Pages serves that branch
