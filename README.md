# skillint

[![CI](https://github.com/daniel-ballance/skillint/actions/workflows/ci.yml/badge.svg)](https://github.com/daniel-ballance/skillint/actions/workflows/ci.yml)
[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-blue)](https://www.python.org/)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Check [Agent Skills](https://agentskills.io/) before you ship them. Skillint
finds broken references, traces which files a skill uses, and shows what changes
when you build for **Claude Code, Codex, Pi, Claude Desktop or ChatGPT Desktop**.

The CLI and Python library run locally by default. Skillint reads bundled
scripts without running them. An optional model judge is available separately.

## Quick start

With [uv](https://docs.astral.sh/uv/) installed, run directly from GitHub
against a skill directory or a collection of skills.

```sh
uvx --from git+https://github.com/daniel-ballance/skillint.git skillint validate ./skills
```

To install the command for repeated use, run

```sh
uv tool install git+https://github.com/daniel-ballance/skillint.git
skillint --help
```

Try it on a minimal skill in an empty directory.

```sh
mkdir -p skills/release-notes
cat > skills/release-notes/SKILL.md <<'SKILL'
---
name: release-notes
description: Draft release notes from merged changes. Use when preparing a release.
---
# Release notes

Group changes by user impact. Put breaking changes first.
SKILL

skillint validate --summary ./skills
```

## Choose a check

| Command | When to use it |
| --- | --- |
| `skillint lint ./skills` | Check frontmatter, file layout, Markdown and reachability. |
| `skillint validate ./skills` | Add authoring guidance, dependency and eval checks, and duplicate names. |
| `skillint validate --target all --explain ./skills` | See how each file is reached and which variants include it. |
| `skillint build --out dist --target codex --target pi ./skills` | Generate installable directories under `dist/<target>/<skill-name>/`. |

Pass a hidden directory such as `.agents/skills` explicitly. Discovery skips
hidden children and stops at each skill root. Keep build output outside your
source tree. Rebuilding replaces each generated skill directory.

Skillint applies stricter conventions than the base specification, including
ASCII frontmatter, a fixed set of keys and reachability checks. Put host-specific
settings under `metadata`. Run targeted validation to catch settings a host drops
and links that lose their destination during conversion. `build` runs the same
checks for the hosts it writes. The checks model local packaging and cannot
guarantee acceptance by an upload service.

Turn off a rule that does not suit your skills with `--ignore 'markdown.*'` or an
`ignore` list in `skillint.toml`. See [ignoring rules](docs/reference.md#ignore-a-rule).

## Use in CI or an agent loop

```sh
skillint validate --target all --format json --summary --min-severity warn --fail-on warn ./skills
```

JSON includes stable rule identifiers, skill-relative paths and source locations
where available. The summary lists every scanned skill and counts findings
before filtering. Add `--explain` to include file chains and target lists.

In GitHub Actions, `--format github` puts each finding on the line of the pull
request that caused it:

```yaml
- uses: astral-sh/setup-uv@v10.4.0
- run: uvx --from git+https://github.com/daniel-ballance/skillint.git skillint validate --format github --min-severity warn ./skills
```

With [pre-commit](https://pre-commit.com/), add a hook that checks every skill in
the repository. Set `args` to check one directory:

```yaml
repos:
  - repo: https://github.com/daniel-ballance/skillint
    rev: <tag or commit>
    hooks:
      - id: skillint-lint
        args: [skills]
```

| Exit | Meaning |
| --- | --- |
| `0` | No findings met the failure threshold. |
| `1` | At least one error, or a warning with `--fail-on warn`. |
| `2` | Check arguments and directory access. Details go to stderr. |

For reproducible automation, pin the Git URL to a reviewed commit by appending
`@<commit-sha>`. The optional `--judge jev` mode sends skill content to
TypeSafe. Review [what the judge receives](docs/reference.md#judge-with-jev)
before enabling it on private skills.

## Documentation

- [Host checks and file explanations](docs/reference.md#host-validation-and-file-explanations)
- [Build behavior](docs/reference.md#build-for-a-host)
- [Rule reference](docs/reference.md#rule-reference) and [validation guidance](docs/reference.md#validate-rules)
- [Python API](docs/reference.md#use-the-library)

## Development

Skillint runs on Python 3.13 and later. Development uses Python 3.15 and uv 0.13.10
or a later 0.13 release. From a checkout, run

```sh
uv sync --locked --group dev
uv run skillint --version
./scripts/check
```

The check script runs Ruff, type checks and tests with and without optional
dependencies. Opt-in suites live under `tests/live/` (set `TYPESAFE_API_KEY`)
and `tests/freethreaded/` (free-threaded Python).

The suite runs on Python 3.13 with `UV_PYTHON=3.13 ./scripts/check`. Continuous
integration runs both versions on Linux and macOS.

After changing a rule, run `uv run python benchmarks/corpus.py`. It fetches a pinned
public skills repository into `.corpus/` and compares the rule tally with
`benchmarks/corpus-baseline.json`, so the effect on real skills is visible in review.

## License

[MIT](LICENSE) © 2026 daniel-ballance
