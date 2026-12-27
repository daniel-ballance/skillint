---
name: maintaining-skillint
description: Maintains the skillint linter for Agent Skills. Covers adding or changing a rule, its fixtures and its documentation, updating the frontmatter keys a host accepts, keeping the check script and CI in step, and releasing a version. Use when changing code under src/skillint, editing a rule table or a fixture, or preparing a skillint release.
---

# Maintaining skillint

Skillint lints, validates and builds Agent Skills. Most of its conventions are
enforced by tests, so a broken convention shows up as a named test failure. This
skill says where to make each kind of change and which test guards it.

## Run the checks

Run `./scripts/check` from the repository root before every commit. It runs Ruff,
the format check, the tests without optional dependencies, ty, and the tests with
them. Run `UV_PYTHON=3.13 ./scripts/check` as well after touching syntax or the
standard library, because 3.13 is the oldest supported Python and development uses
3.15.

- The script and `.github/workflows/ci.yml` must list the same `uv` commands in the
  same order. `test_check_script_matches_ci_workflow` compares them.
- Every workflow pins the same action versions.
  `test_release_workflow_and_hooks_match_the_project` compares them.
- Run `guard check . --base origin/main` and `guard verify . --base origin/main`
  to check Slop Guard guardrails and verification evidence against `origin/main`.
- Keep `.claude/skills/maintaining-skillint/SKILL.md` identical to this file.
  `test_project_skills_pass_their_own_checks` checks both copies.
- If `/tmp` is full, add `PYTEST_ADDOPTS=--basetemp=$PWD/.pytest_cache/basetemp`.

## Where a change goes

| Change | File |
| --- | --- |
| Reading a skill from disk | `src/skillint/_parse.py`, the only module that does |
| Structure and frontmatter rules, and every rule table | `src/skillint/_rules.py` |
| Authoring heuristics for `validate` | `src/skillint/_validate.py` |
| Which files are reachable, including Python imports | `src/skillint/_reach.py`, `_python.py` |
| Host keys and what each host keeps | `src/skillint/_targets.py` |
| Checks for a chosen host | `src/skillint/_preflight.py` |
| Writing host variants | `src/skillint/_build.py` |
| The model judge | `src/skillint/_judge.py`, `_judge_types.py`, `_overlap.py`, `_jev.py` |
| The Markdown worker pool | `src/skillint/_markdown.py` |
| Arguments, config and output formats | `src/skillint/cli.py`, `_config.py`, `_ignore.py` |
| Writing to the terminal | `src/skillint/_output.py`, the only module that does |

## Add or change a rule

1. Write the check and register its id. Skill rules go in `RULES` or
   `VALIDATE_RULES`, collection rules in `COLLECTION_RULES`, host checks in
   `HOST_RULE_IDS` and build checks in `BUILD_RULE_IDS`, all in `_rules.py`.
   `test_every_reported_rule_id_is_registered` fails on an id that is reported but
   not registered.
2. Add a fixture. A case is a directory holding one skill directory and a file
   named `expected` with one line per finding, such as
   `ERROR skill.name SKILL.md:2:7`. Lint cases live in `tests/fixtures`, validate
   cases in `tests/validate-fixtures` and collection cases in
   `tests/collection-fixtures`. Every rule in the first three tables needs one.
3. Add the rule to its table in `docs/reference.md` with the same severity.
   `test_readme_matches_the_rule_tables` compares ids and severities.
4. Add a line under `Unreleased` in `CHANGELOG.md`.
5. Run `uv run python benchmarks/corpus.py`. It checks a pinned public skills
   repository and compares the rule tally with `benchmarks/corpus-baseline.json`.
   Read the difference. Record it with `--update` only when the new counts are the
   intended effect, and say why in the commit message.

A heuristic that fires on good real skills is a bug. Tune it against the corpus
before raising its severity.

## Keep the design intact

`tests/test_architecture.py` enforces these. Change the test only when the design
itself changes.

- Only `_parse.py`, `_markdown.py`, `_jev.py`, `_build.py`, `_config.py` and `cli.py`
  touch the filesystem or a process. Every other module is pure, so analysis works
  on a loaded skill after its directory is gone.
- `ruamel` stays in `_parse.py`, `markdown_it` in `_links.py`, `pymarkdown` in the
  `_markdown.py` child process, and `typesafe_sdk` is imported lazily in `_jev.py`.
- Result types are `@dataclass(frozen=True, slots=True)` and hold no `dict`, `list`
  or `set`. Use `tuple`, `frozenset` and `FrozenMap` from `_model.py`.
- Public function signatures stay backward compatible.
- Code must run on Python 3.13. Parenthesize `except (A, B):` and do not use
  `frozendict`. Ruff targets 3.13 and reports newer syntax.
- All output goes through `write_out` and `write_err` in `_output.py`, which escape every
  line. Ruff bans `print`, `sys.stdout` and `sys.stderr` elsewhere.
- Read a judge answer through `Answered.fit(questions)`. A raw reply has no accessors.

## Update a host's frontmatter keys

`_CLAUDE_CODE_KEYS` in `_targets.py` mirrors the frontmatter reference at
<https://code.claude.com/docs/en/skills#frontmatter-reference>. It was last compared
with that page on 2026-12-20. Fetch the page again before changing the list, and do
not add a key from memory.

1. Add or remove the key in `_CLAUDE_CODE_KEYS`. Add a boolean key to `BOOLEAN_KEYS`.
2. Add a value check to `_preflight.py` when the page lists the accepted values.
   Use `WARN` unless the host rejects the skill.
3. Update the key list and the host rule table in `docs/reference.md`, and the
   cases in `tests/test_targets.py`.

## Release a version

1. Set `version` in `pyproject.toml` and run `uv lock`.
2. Rename `Unreleased` in `CHANGELOG.md` to the version and add a new empty
   `Unreleased` section above it. A test requires both headings.
3. Run `./scripts/check` on 3.13 and 3.15, then merge to `main`.
4. Tag the merge commit `v` plus the version, such as `v0.2.0`, and push the tag.
   `.github/workflows/release.yml` checks the tag against the package version,
   builds, runs the wheel and publishes through PyPI trusted publishing. PyPI must
   list that workflow as a trusted publisher, with the environment `pypi`.

## Commit

Use Conventional Commit messages, one logical change per commit. Keep
`docs/reference.md` in the same commit as the behaviour it describes.
