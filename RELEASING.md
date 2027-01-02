# Releasing kaboo-workflows

**CI publishes.** A push to `main` whose `pyproject.toml` version isn't on PyPI
runs the checks, builds, publishes with PyPI Trusted Publishing (no tokens),
tags `vX.Y.Z` and makes the GitHub release
([`.github/workflows/publish.yml`](.github/workflows/publish.yml)). Any other
push stops at the workflow's gate. Never upload from a laptop: a version once on
PyPI can't be replaced, only yanked, and a local upload races CI's.

---

## 1. Before the release commit

```bash
uv sync --all-groups --all-extras
uv run just check
uv run just test
uv run just test-docs
uv run mkdocs build --strict
uv run just docs-llms        # llms.txt and llms-full.txt, committed with the release
```

All must be green. A release that changes behaviour also needs, in the same
push:

- a `CHANGELOG.md` entry, breaking items marked **Breaking**;
- a section in [`docs/upgrading.md`](docs/upgrading.md) for every breaking
  change: who is affected, the exact change with before and after, and how to
  check the upgrade worked;
- docs that describe only the new way (old material removed, not marked
  deprecated), with a config that uses a removed key failing at startup with a
  message naming its replacement.

## 2. The release commit

Bump the version by hand in `pyproject.toml` and `uv.lock` (the project's own
`version =` line), add the CHANGELOG entry, and commit:

```
bump: version 0.38.0 → 0.39.0
```

`cz bump` is not used: the `v0.36` and `v0.37` tags are missing, so it counts
from `v0.35.1`, picks the wrong bump and rewrites the changelog.

Push to `main`. Watch the Publish workflow; the new version appears on PyPI a
few minutes after its publish step. Pin apps to it only once it's there.

If the publish fails, fix the cause and run the workflow again by hand
(`workflow_dispatch`); the gate skips a version that did reach PyPI.

## How versioning works

Semantic Versioning (`MAJOR.MINOR.PATCH`) on `0.x`: while the major version is
zero, a breaking change bumps the minor version, anything else the patch.
Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/):

| Commit prefix | Meaning |
|---------------|---------|
| `fix:` | a fix |
| `feat:` | a feature |
| `feat!:` / `BREAKING CHANGE:` footer | a breaking change (needs an upgrading section) |

### Enable GitHub Pages (one-time)

The docs site deploys via [`.github/workflows/pages.yml`](.github/workflows/pages.yml).
A maintainer must enable it once: **Settings → Pages → Source = "GitHub Actions"**.
