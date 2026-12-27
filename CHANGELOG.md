# Changelog

Notable changes to skillint. Versions follow [Semantic Versioning](https://semver.org/).

## Unreleased

### Added

- `--ignore RULE` and a `skillint.toml` or `[tool.skillint]` table turn rules off, for
  every skill or for one skill by directory name.
- `--format github` prints GitHub Actions annotations.
- `--config FILE` reads settings from a named file.
- Python 3.13 and 3.14 are supported. The package ships type information.
- `python -m skillint` runs the command line.
- Pre-commit hooks `skillint-lint` and `skillint-validate`.
- Claude Code checks for `effort`, `shell` and `background` values and for a
  `description` and `when_to_use` that exceed the 1,536-character skill listing.
- `benchmarks/corpus.py` compares the rule tally on a pinned public skills
  repository with a recorded baseline.

### Changed

- Repository leftovers such as `.git`, `.DS_Store` and `__pycache__` are no longer
  part of a skill. A root `README` or `CHANGELOG.md` and the usual legal file names
  stay out of host builds without an `unreachable` error.
- Non-ASCII frontmatter is reported by its own rule, `skill.ascii`.
- `build` runs the checks of the hosts it writes, so a setting a host rejects stops
  the build.
- Plain `lint` accepts a Codex manifest at `agents/openai.yaml`.
- Reachability follows Python packages, relative imports and imports in fenced
  `python` examples.
- Several `validate` rules accept more real-world wording. See the rule tables in
  the reference.
- The command line scans Markdown with up to eight workers.
- A symlinked skill directory, or a path below a symlink, is checked like any other.

### Fixed

- `build` kept no executable bit on bundled scripts.
- `build` wrote frontmatter that a YAML 1.1 reader could misread, such as an
  unquoted `no`.
- A judge answer of the wrong kind raised `TypeError`.
- Output passed terminal control characters from a skill through unescaped, including
  the names in notes and errors on standard error.
- A file name that the output encoding cannot hold ended the run with a traceback.
- `build` turned a next-line character (U+0085) in frontmatter into a space, and split a
  value such as `no` followed by a newline over two lines.

## 0.1.0

Initial version: `lint`, `validate` and `build` for Pi, Claude Code, Claude Desktop,
ChatGPT Desktop and Codex.
