# skillint

`skillint` lints [Agent Skills](https://agentskills.io/specification.md) directories.
It checks each skill against the agentskills.io specification and against Skillint's
stricter rules. `validate` also reports Skillint's skill-writing practice as `WARN` and
`INFO`. `validate --judge jev` adds model-judged `INFO` checks. `build` produces
host-specific skill directories.

## What it checks

The linter has two sources of rules:

- The agentskills.io specification. For example, `name` must equal the directory name
  and `description` must be at most 1024 characters.
- Skillint's stricter rules. Every field is ASCII only, every file must be reachable
  from `SKILL.md`, and only a fixed set of frontmatter keys is allowed. You can
  [ignore a rule](#ignore-a-rule) that does not suit your skills.

Each diagnostic has one of three severities:

| Severity | Meaning |
| --- | --- |
| `ERROR` | A MUST in the specification or a hard rule of Skillint. The run fails. |
| `WARN` | A SHOULD. Fix it unless you have a reason not to. |
| `INFO` | Advice you may ignore. |

By default, the command exits with one of three codes. Use `--fail-on warn` with
`lint` or `validate` to make warnings exit 1 as well.

| Code | When |
| --- | --- |
| 0 | No `ERROR` diagnostics. `WARN` and `INFO` do not change the code. |
| 1 | At least one `ERROR`. |
| 2 | A usage error: bad arguments, an unknown format, an unknown judge, a path that does not exist or is not a directory, a path with no skill beneath it, or a directory scan failure. |

## Install and run

The project needs Python 3.13 or later and [uv](https://docs.astral.sh/uv/).
From the repository root, run:

```console
uv run skillint --help
uv run skillint --version
uv run skillint lint PATH...
uv run skillint build --out dist PATH...
uv run skillint validate PATH...
uv sync --extra jev
uv run skillint validate --judge jev PATH...
```

Use `-h` or `--help` on its own or after a subcommand to print usage.
The top-level `--version` prints the installed package version. Both exit with code 0.

The `jev` extra installs `typesafe-sdk`. `--judge` reads `TYPESAFE_API_KEY` from the
environment and never prints it. `lint --judge` is a usage error.

`lint` runs the specification rules. `validate` runs those rules, then the best-practice
rules, then the rules that look at every skill in the run. Both commands use the same
formats and exit codes. Best-practice findings can fail a run only with `--fail-on warn`.

To run it from another directory, point `uvx` at this one:

```console
uvx --from /path/to/skillint skillint lint PATH...
```

A path that holds `SKILL.md` is one skill. For any other directory, the linter searches
below it. The search stops at each directory that holds `SKILL.md` and skips hidden directories.

A path you pass may be a symlink or sit below one. During the search, a symlink to a
skill directory is checked under the link's own name, which is the name a host
would install it under. A symlink to any other directory is skipped with a note on
stderr. Symlinks inside a skill are never followed.

Text output escapes control characters and bidirectional overrides that come from
a skill, so a file name or a frontmatter key cannot repaint your terminal. JSON
output carries the original text.

## Run in an agent loop or CI

From the package directory, try the following command on a fixture that has a
warning and an informational finding. It exits 1 because the warning gate is on.

```sh
uv run skillint validate --format json --summary --min-severity warn \
  --fail-on warn tests/validate-fixtures/description-person
```

Use the same flags on your skills folder. Pass a hidden collection such as
`.agents/skills` explicitly because discovery skips hidden directories.
Keep generated output outside the input tree to avoid scanning it on later runs.

- `--summary` adds a final line in text mode. In JSON it adds a `summary` object
  with `skills` (sorted, deduplicated input roots including clean skills), `counts`
  (all `error`, `warn` and `info` totals), `shown` (diagnostics returned) and `fail_on`.
- `--min-severity info|warn|error` filters the displayed diagnostics. It defaults
  to `info`. All rules still run. A filter that would hide a failing warning is
  a usage error.
- `--fail-on error|warn` sets the failure threshold for `lint` and `validate`.
  The default is `error`. Build always uses the error threshold.

On exit 0 or 1, parse stdout and check the expected roots against `summary.skills`.
Use `rule_id` and the file location to target edits. A run-wide finding can have
empty `skill` and `path` fields. Rerun on the whole collection to catch name
collisions. On exit 2, read stderr and correct the invocation or directory access.
When using Jev, keep `info` visible to see `judge.skipped`.

## Ignore a rule

Pass `--ignore` with a rule id or a pattern. Repeat the flag or separate ids with commas.

```sh
uv run skillint validate --ignore 'markdown.*' --ignore skill.ascii,skill.name-reserved PATH...
```

For settings that stay with the repository, write `skillint.toml`. Skillint reads the
nearest one, searching from the working directory upward. A `[tool.skillint]` table
in `pyproject.toml` holds the same keys. `--config FILE` names a file instead.

```toml
ignore = ["markdown.*"]

[per-skill-ignores]
claude-api = ["skill.name-reserved", "skill.body-lines"]
```

`per-skill-ignores` is keyed by the skill's directory name. Patterns use shell
wildcards and match the whole rule id. A pattern that matches no rule is a usage
error, so a typo cannot pass in silence. An ignored finding is not printed, not
counted in the summary and does not change the exit code.

`build` honours the same settings, with one limit. It still reports and stops on
the rules that describe what it has to read: `skill.skill-md-exists`,
`skill.frontmatter`, `skill.dir-name`, `skill.unknown-key`, the frontmatter field
rules such as `skill.name` and `skill.metadata`, and every `codex.` and `build.` rule.

## Host validation and file explanations

```sh
uv run skillint lint --target pi --target claude-code /path/to/skills
uv run skillint validate --target all --explain --format json /path/to/skills
```

By default, lint and validate start at `SKILL.md` and apply the portable
source rules. Select `pi`, `claude-code`, `claude-desktop`, `chatgpt-desktop`
or `codex` to check how the source will translate to that variant. Repeat
`--target` or use `all`. Each skill is analyzed once. Use source directories
with host settings under `metadata`, before building.

Run the checks on the same collection you plan to build. A link to another
skill can keep its path and section only when both skills are present and the
target supports sibling links. For example, `../arena/SKILL.md#setup` becomes
a reference to the skill by name on both desktop targets. Move essential
instructions into the current skill or describe the section in prose.

| Rule | Severity | Meaning |
| --- | --- | --- |
| `target.omitted` | INFO or WARN | The listed variants drop a host key. A dropped restriction on manual or automatic invocation gets a warning. |
| `target.link-detail` | WARN | Rewriting a sibling link to a name loses a file path, query or section. |
| `target.boolean` | ERROR | A lifted boolean key (`user-invocable`, `background` or `disable-model-invocation`) must be the string `"true"` or `"false"`. A top-level boolean takes precedence for `disable-model-invocation`. |
| `pi.allowed-tools` | WARN | [Pi ignores this field](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/skills.md). Configure tool access in the harness. |
| `claude-code.invocation` | ERROR | Both manual and automatic invocation are disabled. |
| `claude-code.context` | ERROR | Use `fork` or omit the setting for inline execution. |
| `claude-code.agent` | WARN | An agent selection needs a forked context. |
| `claude-code.background` | WARN | `background` applies only to a forked context. |
| `claude-code.effort` | WARN | The value is not `low`, `medium`, `high`, `xhigh` or `max`. |
| `claude-code.shell` | WARN | The value is not `bash` or `powershell`. |
| `claude-code.listing` | WARN | `description` and `when_to_use` together exceed 1,536 characters, where Claude Code cuts the skill listing. |
| `claude-code.hooks` | WARN | Use a JSON object keyed by event with arrays of matcher groups containing hook lists. |

The [Claude Code checks](https://code.claude.com/docs/en/skills#frontmatter-reference)
inspect configuration without executing hooks or verifying installed agents.
Desktop checks model the local build's transformations. They cannot establish
whether an upload will be accepted. `build` runs these checks for the targets it
writes, and an `ERROR` stops it.

In Python use `lint_skill(skill, targets=[Target.PI, Target.CLAUDE_CODE],
available_skills=["arena"])`. The available names describe other skills
installed beside this one. `codex=True` remains a shortcut for selecting Codex.

### Codex manifest

Every check recognizes the optional [Codex manifest](https://developers.openai.com/codex/skills/)
at `agents/openai.yaml`, with or without a target, just as the builder does. This
allows a shared source tree to contain Codex-only files when checking another host.

| Rule | Severity | What to fix |
| --- | --- | --- |
| `codex.manifest` | ERROR | Use a UTF-8 YAML mapping with unique keys. If present, `interface` and `policy` must be mappings and `policy.allow_implicit_invocation` must be a boolean. |
| `codex.icon` | ERROR | Point `interface.icon_small` and `interface.icon_large` at readable files under `assets/`, relative to the skill root. |

The assets directory is a project convention. Both `./assets/icon.svg` and
`assets/icon.svg` work. The validator checks paths and readability, without
decoding images. It rejects parent traversal, absolute paths, URLs and symlinks.
The manifest and its declared icons are exempt from ordinary reachability
errors. Prose in the manifest cannot mark arbitrary files as used.

### File explanations

Add `--explain` to either check, with or without a target. Text output includes
a `FILE` line per input file. JSON adds a `files` array with `skill`, `path`,
`reason`, `chain` and `targets`. With a target selection, `targets` lists which
variants would include the file if the build succeeds. Without a selection
it is empty. Severity filtering applies only to diagnostics.

- `reachable` shows one shortest chain from `SKILL.md`, including both ends.
- `codex` shows a manifest or icon used exclusively through the Codex entry point.
- `legal` identifies an exempt root legal file. `dev-only` identifies a file
  stripped from builds.
- `unreachable` means no entry point reaches the file. `no-entry-point` means
  the main document was missing or unreadable. These and the preceding two
  categories have empty chains.

## Build for a host

```console
uv run skillint build --out dist PATH...
uv run skillint build --out dist --target pi --target claude-code --format json PATH...
```

The default target is `all`, which selects `pi`, `claude-code`, `claude-desktop`,
`chatgpt-desktop`, and `codex`. Repeat `--target` to select multiple hosts.
Variants are written to `<out>/<target>/<skill-name>/`. Rebuilding replaces
each emitted skill directory. A lint, target or build error anywhere in the input
prevents the run from writing output. Build runs the lint rules and the
[target checks](#host-validation-and-file-explanations) for the hosts it writes.

| Rule | Severity | Meaning |
| --- | --- | --- |
| `build.duplicate-name` | ERROR | Two skills in the build declare the same `name`, so they would share an output directory. |
| `build.unreadable-file` | ERROR | A file that ships could not be read as a regular file, such as a symlink. |
| `build.link-span` | ERROR | A link that needs rewriting could not be located in its source file. |
| `build.output` | ERROR | The output directory overlaps a source skill, holds a symlink where a target or skill directory belongs, or could not be written. |

Build checks any Codex manifest once for the source collection, even when
selecting a different host. Invalid manifests block publication. Codex receives
the manifest and its icons. Other targets omit files used only by Codex.
An icon also reachable from `SKILL.md` remains in every variant. An explicit
reference to the manifest keeps the manifest and its declared icons together.

Build lifts supported host keys out of `metadata`, removes unsupported host keys,
rewrites self-references, and strips development-only files. Pi, Claude Code, and
Codex use sibling links for skills built together. Upload hosts and links to
skills outside the build use name-based references. Root legal files and binary
assets retain their original bytes.

The written frontmatter starts with `name` and `description`, keeps each value on
one line, and quotes any string that a YAML 1.1 parser would read as another type,
such as `no`, `on` or `2024-01-01`. A file that is executable in the source is
executable in the output.

## Read the output

Text is the default. Each line is `SEVERITY rule-id skill/path[:line[:column]] message`.
Lines are sorted by skill, path, line, and column. This run is over four test fixtures:

```console
$ uv run skillint lint tests/fixtures/unreachable-file tests/fixtures/hop-4 tests/fixtures/markdown-fence tests/fixtures/unknown-key
WARN skill.hop-depth tests/fixtures/hop-4/hop-4/references/d.md file is 4 hops from SKILL.md, limit is 3
INFO markdown.MD040 tests/fixtures/markdown-fence/markdown-fence/SKILL.md:7:1 Fenced code blocks should have a language specified
ERROR skill.unknown-key tests/fixtures/unknown-key/unknown-key/SKILL.md:4:1 unknown frontmatter key 'argument-hint'
ERROR skill.unreachable tests/fixtures/unreachable-file/unreachable-file/scripts/unused.py nothing reachable from SKILL.md names this file
$ echo $?
1
```

Pass `--format json` for machines. `path` is relative to `skill`, and `line` and
`column` are `null` when they do not apply:

```console
$ uv run skillint lint --format json tests/fixtures/name-mismatch/pdf-tools
{
  "diagnostics": [
    {
      "severity": "error",
      "rule_id": "skill.name",
      "skill": "tests/fixtures/name-mismatch/pdf-tools",
      "path": "SKILL.md",
      "line": 2,
      "column": 7,
      "message": "name 'pdf-tool' must equal the directory name 'pdf-tools'"
    }
  ]
}
```

Pass `--format github` in GitHub Actions. Each finding becomes a workflow command,
which GitHub shows on the line of the pull request that caused it. An `ERROR` maps
to `error`, a `WARN` to `warning` and an `INFO` to `notice`:

```console
$ uv run skillint lint --format github tests/fixtures/name-mismatch/pdf-tools
::error file=tests/fixtures/name-mismatch/pdf-tools/SKILL.md,line=2,col=7,title=skill.name::name 'pdf-tool' must equal the directory name 'pdf-tools'
```

Run it from the repository root with relative paths so the file names match the
checkout. GitHub shows at most ten annotations of each level per step, so pair it
with `--min-severity warn` or `--ignore` on a noisy collection.

## Every file must be reachable from SKILL.md

A file that nothing points to is dead weight, so `skill.unreachable` reports it as an
`ERROR`. A file is reachable when `SKILL.md`, or a file that `SKILL.md` reaches, mentions
its path or imports it as a bundled Python module.

- In a Python file, `import helper`, `from helper import run`, `from . import helper`
  and `from .helper import run` reach `helper.py` in the same directory. A package
  works the same way: `from validators import Check` reaches `validators/__init__.py`,
  `import validators.base` and `from validators import base` reach `validators/base.py`,
  and `from ..common import names` climbs one directory. An absolute import looks in
  the importing file's directory first, then in each parent up to the skill root,
  which covers a skill that runs `python -m scripts.tool`. A module also reaches the
  `__init__.py` of each package it lives in. Imports are parsed without execution.
  Dynamic imports and paths that code builds at run time still need explicit path
  mentions. If parsing fails, ordinary path scanning still runs.
- A fenced `python` example in a Markdown file reaches the bundled modules it
  imports, such as `from core.gif_builder import GIFBuilder` in `SKILL.md`.
- Any mention counts: a Markdown link or image, a code span, fenced code, or bare text
  such as `scripts/extract.py`. Scripts are scanned too. Binary files can be reached,
  but their contents are not scanned.
- Write the path relative to the skill root or relative to the mentioning file, with
  or without a leading `./`.
- To reach a whole directory, write its name with a trailing slash, such as `assets/`,
  write it as a path with a leading `./` or `../`, such as `./assets`, or link to it.
  The bare word `assets` does not count, because words such as "references" and
  "scripts" appear in ordinary sentences.
- A placeholder for the skill's own directory counts as part of the path. These all
  reach `scripts/run.py`: `<skill dir>/scripts/run.py`, `{baseDir}/scripts/run.py`,
  `${CLAUDE_SKILL_DIR}/scripts/run.py`, and `$SKILL_DIR/scripts/run.py`.
  `other-skill/scripts/run.py` does not.
- A path inside a URL does not count, so `https://example.com/scripts/run.py` reaches
  nothing.
- The frontmatter `license` value reaches the file it names, such as `LICENSE.txt`.
- Version control, operating system and interpreter leftovers are not part of a
  skill. Skillint skips `.git`, `.hg`, `.svn`, `__pycache__`, `.pytest_cache`,
  `.ruff_cache` and `.mypy_cache` directories, and `.DS_Store`, `Thumbs.db`,
  `desktop.ini`, `.gitignore`, `.gitattributes`, `.gitkeep`, `.gitmodules`, `*.pyc`
  and `*.pyo` files. They are not linted and not built.
- Other dotfiles ship with the skill, so the rule applies to them.
  Symlinks inside a skill are never followed.

`SKILL.md` is hop 0. A file is one hop further than the nearest file that mentions it.
`skill.hop-depth` warns when a file is more than 3 hops from `SKILL.md`. Python
modules are exempt, because the interpreter follows an import chain and the agent
does not.

A Markdown file with a `.md` or `.markdown` suffix is never a dev-only candidate,
except under `evals/` and except a root `README.md` or `CHANGELOG.md`, which are
written for people browsing the repository. A root `README`, `README.txt` and
`README.rst` are candidates too. `evals` is a dev-only directory, with `tests`, `test`, and
`__tests__`. A file reachable from `SKILL.md` is never dev-only, whatever its name.
The dev-only set is candidates not reachable from `SKILL.md`, plus every file
reachable from a dev-only file but not from `SKILL.md`. Those files are exempt from
`skill.unreachable`, `skill.hop-depth`, and `skill.file-location`. See `skill.dev-only`
in the [rule reference](#rule-reference).

## Frontmatter allows seven keys

`SKILL.md` frontmatter may hold only these keys: `name`, `description`, `license`,
`compatibility`, `metadata`, `allowed-tools`, and `disable-model-invocation`. The first
six come from the specification. `disable-model-invocation` is Skillint's addition,
and Pi honours it. Any other top-level key is an `ERROR`.

Put host-specific keys under `metadata`. The build layer lifts them out for each
host. For Claude Code these are `argument-hint`, `arguments`, `when_to_use`,
`user-invocable`, `disallowed-tools`, `model`, `effort`, `context`, `agent`,
`background`, `hooks`, `paths` and `shell`. `metadata` values must be ASCII strings,
so quote numbers such as `version: "1.0"` and write the boolean keys
`user-invocable`, `background` and `disable-model-invocation` as `"true"` or `"false"`.

The parser reads YAML 1.2. Only `true` and `false` are booleans. `yes`, `no`, `on`, and
`off` are strings, so `disable-model-invocation: yes` is an `ERROR`.

## Markdown hygiene runs pymarkdownlnt

The linter runs [pymarkdownlnt](https://github.com/jackdewinter/pymarkdown) over every
`.md` and `.markdown` file. The scan runs in a child process whose working directory is an empty
temporary directory. A `.pymarkdown` file or a `[tool.pymarkdown]` table where you run
the linter does not change the results. For `SKILL.md`, the scan covers only the body
after the frontmatter, and line numbers point at the original file.

The command line runs up to eight scan processes, one per CPU, and checks the
skills of a collection in parallel. The output does not depend on the number of
processes. A library caller gets one scan process.

Each pymarkdown rule id appears as `markdown.MDxxx`:

- `WARN` for rules that change what a reader sees: MD011, MD018, MD020, MD037, MD042,
  MD051, and MD056.
- Off: MD013 (line length), MD033 (inline HTML, which skills use for XML-style tags),
  and MD034 (bare URLs).
- `INFO` for every other rule that pymarkdown enables by default.

Each rule the linter runs is listed in `RULES`. A rule that a pymarkdown upgrade adds
stays off until someone lists it.

## License files are exempt

Root-level `LICENSE`, `COPYRIGHT`, and `NOTICE` files, with no suffix or with `.md`
or `.txt`, are exempt from `skill.text-lines`, `skill.file-location`,
`skill.unreachable`, and Markdown hygiene.

## Rule reference

| Rule id | Severity | Checks |
| --- | --- | --- |
| `skill.skill-md-exists` | ERROR | `SKILL.md` exists with that exact case. |
| `skill.frontmatter` | ERROR | `SKILL.md` opens and closes its frontmatter with `---` lines, and the frontmatter is a YAML mapping with no duplicate keys. A leading UTF-8 BOM is allowed. The message carries the parser's reason, and says to quote a value that contains `: ` when that is the cause. |
| `skill.dir-name` | ERROR | The directory name matches `^[a-z0-9]+(-[a-z0-9]+)*$` and is at most 64 characters. |
| `skill.name` | ERROR | `name` is present, an ASCII string of at most 64 characters, matches the directory-name pattern, and equals the directory name. |
| `skill.name-reserved` | ERROR | `name` must not contain `anthropic` or `claude`. |
| `skill.description` | ERROR | `description` is present, a non-empty string, and at most 1024 characters. |
| `skill.description-xml` | ERROR | `description` must not contain an XML tag. |
| `skill.compatibility` | ERROR | If present, `compatibility` is a non-empty string of at most 500 characters. |
| `skill.license` | ERROR | If present, `license` is a non-empty string. |
| `skill.allowed-tools` | ERROR | If present, `allowed-tools` is a non-empty string of space-separated tools, not a YAML list. |
| `skill.metadata` | ERROR | If present, `metadata` is a mapping of string keys to string values. |
| `skill.ascii` | ERROR | `description`, `compatibility`, `license`, `allowed-tools`, and every `metadata` key and value are ASCII. The message names the first character outside ASCII, such as an em dash. |
| `skill.disable-model-invocation` | ERROR | If present, `disable-model-invocation` is `true` or `false`. |
| `skill.unknown-key` | ERROR | The frontmatter has no top-level key outside the seven allowed keys. |
| `skill.body-empty` | WARN | `SKILL.md` has a non-empty body after the frontmatter. |
| `skill.body-lines` | ERROR | The `SKILL.md` body after the frontmatter is at most 500 lines. |
| `skill.text-lines` | WARN | Every other document or script is at most 500 lines. The rule covers Markdown, `.txt`, `.rst`, files with no suffix, and source files such as `.py`, `.sh`, `.js` and `.ts`. Data, markup and schema files such as `.json`, `.csv`, `.html` and `.xsd` are exempt. |
| `skill.unreachable` | ERROR | Every file is reachable from `SKILL.md` through path mentions or Python imports of bundled modules. |
| `skill.hop-depth` | WARN | Every file is at most 3 hops from `SKILL.md`. Python modules are exempt. |
| `skill.link-target` | WARN | Every relative Markdown link or image resolves to a file or directory in the skill. A link resolves against the linking file's directory first, then the skill root. |
| `skill.cross-skill-link` | INFO | A link to another skill, such as `../arena/SKILL.md`. A nested file may write that path from the skill root. The linter reports that link when the file-relative reading does not resolve. The build layer rewrites it for each host. |
| `skill.self-reference` | WARN | A path that names the skill's own directory, such as `../my-skill/references/x.md`. Write `references/x.md`. |
| `skill.backslash-path` | WARN | A text file names a bundled file with backslashes, such as `scripts\run.py`. Write the path with `/`. |
| `skill.dev-only` | INFO | A candidate has `tests`, `test`, `__tests__`, or `evals` in its path, is named `test_*.ext`, `*_test.ext`, `*.test.ext`, `*.spec.ext`, or `conftest.py`, or is a root `README` or `CHANGELOG.md`. Any other Markdown file with a `.md` or `.markdown` suffix is never a candidate, except under `evals/`, because that directory ships to no host. The dev-only set is candidates not reachable from `SKILL.md`, plus every file reachable from a dev-only file but not from `SKILL.md`. A file reachable from `SKILL.md` is never dev-only. These files are exempt from `skill.unreachable`, `skill.hop-depth`, and `skill.file-location`, and the build layer strips them. |
| `skill.file-location` | INFO | Every file other than `SKILL.md` sits under `assets/`, `references/`, or `scripts/`. |
| `skill.markdown-scan` | WARN | The pymarkdownlnt scan finished. A crash, a timeout, or unreadable scan output reports this rule. |
| `markdown.MDxxx` | WARN or INFO | One pymarkdownlnt rule. See [Markdown hygiene](#markdown-hygiene-runs-pymarkdownlnt). |

## Validate rules

`skillint validate` runs the lint rules, then these rules, then the collection
rule. A collection rule sees every skill in the run. `lint` does not run this table.

| Rule id | Severity | Checks |
| --- | --- | --- |
| `validate.description-person` | WARN | The description uses first person (`I`, `I'm`, `I'll`, `I've`, `me`, `my`, `we`, `our`) or second person (`you`, `your`) after quoted spans are removed. A pronoun inside a hyphenated word, such as `show-me-your-work`, does not count, and neither do `i.e.`, `I/O`, or a Roman numeral after a word such as `Phase` or `Type`. Write the description in third person, such as `Use when X`. |
| `validate.description-when` | WARN | The description has no trigger clause. A trigger is `when`, `whenever`, `use for`, `use to`, `use on`, `use if` (also after `use this skill`, `use the skill` or `use it`), `trigger`, `triggers`, `triggered`, `if the user`, `apply to`, `apply before`, `apply after`, or `apply during`. |
| `validate.description-vague` | WARN | The description has fewer than 8 words, or contains `helps with`, `does stuff`, `processes data`, `handles files`, or `works with files`. |
| `validate.name-generic` | WARN | The name is `helper`, `helpers`, `util`, `utils`, `tool`, `tools`, `document`, `documents`, `docs`, `data`, `files`, `misc`, `stuff`, or `common`. |
| `validate.reference-toc` | INFO | A Markdown file other than `SKILL.md` is longer than 100 lines and has no contents section in its first 40 lines. A contents section is a heading matching `contents` or `table of contents`, or at least 3 in-file anchor links. Root legal files are exempt. |
| `validate.reference-depth` | INFO | A Markdown file other than `SKILL.md`, a dev-only file, or a legal file sits at hop 2 or 3. Scripts are exempt. Hop 4 and beyond is `skill.hop-depth`. |
| `validate.skill-md-tokens` | WARN | The `SKILL.md` body is over 5000 tokens, estimated as characters divided by 4. |
| `validate.time-sensitive` | INFO | A Markdown line has a dated conditional: `before`, `after`, `until`, `since`, `as of`, or `by`, then an optional month and day, then a year from 1900 to 2099. A quantity such as `by 2000 tokens` or `by 2000%` is not a year. Only Markdown body lines are checked. The `SKILL.md` frontmatter, fenced code (backtick or tilde), and `<details>` blocks are skipped. |
| `validate.script-dependencies` | WARN | A script imports an undocumented third-party package. The rule checks the `SKILL.md` body and `compatibility`, inline PEP 723 metadata, `requirements.txt`, and `package.json`. For Python, it also reads `[project].dependencies` and `[project.optional-dependencies]` from `pyproject.toml`, and applies PEP 503 normalization by lowercasing names and collapsing runs of hyphens, underscores, and dots to a hyphen. Prose may use either hyphens or underscores. Python imports are parsed without execution and common import names map to their packages, such as `yaml` to `pyyaml`. JavaScript includes `import ... from`, bare `import "x"`, `export ... from`, `require`, and `import()`, with comments stripped first. A package named after an everyday word, such as `requests` or `click`, counts as documented in prose only inside a code span or on a line that talks about dependencies, with a word such as `install`, `requires`, `uses` or `pip`. Each undocumented package is reported once, at its first import, with the number of other files that import it. Dev-only scripts are exempt and dev-only manifests are excluded. |
| `validate.script-intent` | INFO | A script (a code file under `scripts/`, or any file with a shebang) that `SKILL.md` or a Markdown file names is never named with a run cue on the same line. Run cues include `python`, `python3`, `uv run`, `node`, `bun`, `deno`, `npx`, `bash`, `sh`, a leading `./`, and the words `run` and `execute`. A script named only from other scripts is exempt. |
| `validate.file-name` | INFO | A bundled file stem is `doc`, `file`, `untitled`, `temp`, `tmp`, or `new`, with optional digits, or `misc` or `stuff`. Legal and dev-only files are exempt. |
| `validate.evals` | WARN | A missing `evals/evals.json` is silent. If the file exists, warn when it is not valid JSON, does not match the eval schema, has fewer than 3 cases, names a different skill, or lists a `files` path that does not exist. A case holds `id`, `prompt` and `expected_output`, and may hold `files` and either `assertions` or `expectations`. A schema finding names the case and the key at fault. One finding per problem. |
| `validate.duplicate-name` | WARN | Two or more skills in the run declare the same `name`. Every skill involved is reported. |

## Judge with Jev

`validate --judge jev` asks TypeSafe's `jev-1.14.0` about each skill, then folds the
answers into the validate report. Every judge finding is `INFO`. The exit code does not
change. A skill with `disable-model-invocation: true` is still judged.

Description checks see only the description. Body checks see the name, the description,
and the body. A decided description check replaces the matching regex line for that
skill. An uncertain or unanswered check leaves the regex line. `validate.description-person`
stays either way.

| Rule id | Severity | Checks |
| --- | --- | --- |
| `judge.description-when` | INFO | The description does not say when to use the skill. Flags at 0.7 or more. Passes at 0.3 or less, and then drops `validate.description-when`. |
| `judge.description-vague` | INFO | The description names no specific operation, input, or output. Needs score confidence of 0.5 or more, then flags at 0.7. A pass drops `validate.description-vague`. |
| `judge.concise` | INFO | The body explains general knowledge the model already has. Flags at 0.5 or more. |
| `judge.workflow-checklist` | INFO | The body has an ordered workflow of three or more steps and no checklist to copy. Flags at 0.85 or more. |
| `judge.description-overlap` | INFO | Two descriptions could answer the same request. The score is the higher of the two asked directions. Flags at 0.7. One line on each skill. Skills with no `name`, or a shared `name`, are left out. |
| `judge.skipped` | INFO | A request was not answered. A body over about 28000 tokens notes that skill and still judges its description. No key, no SDK, a rejected key, a rate limit, a network error, or a wrong model notes the run: `model-judged checks skipped for N of M requests`. |

Answers are cached by the sha256 of `{model, questions, state}` under
`$SKILLINT_CACHE_DIR`, or the platform user cache, then
`skillint/judge/jev-1.14.0/`. A warm cache answers without a key. A failure is
not cached. Delete that directory to clear the cache.

## Use the library

Later layers import the library instead of parsing `SKILL.md` themselves:

- `load_skill(path)` reads the skill directory into a `Skill`. It is the only function
  that reads the filesystem.
- `lint_skill(skill)` returns a `Report`. It does not read the skill's files again. Markdown
  scans in the process reuse one child.
- `validate_skill(skill)` returns a `Report` of the best-practice rules. It does not
  run the lint rules.
- `validate_collection(skills)` returns findings that need every skill in the run, such
  as a duplicated name.
- `judge(skills, into=report)` folds the Jev checks into an existing report. It does
  not raise for a missing key, a missing SDK, or a network error. Pass `oracle` to
  answer without the network.
- `reference_graph(skill)` returns a `ReferenceGraph`. Its `edges` list each source and
  target pair once, in first-seen order. Its read-only `hops` map gives the distance from
  `SKILL.md` to each reachable file.
- `Report.diagnostics` is a sorted tuple of `Diagnostic`. Each one carries `severity`,
  `rule_id`, `skill`, `path`, `line`, `column`, and `message`.

```python
from pathlib import Path

from skillint import Severity, lint_skill, load_skill, reference_graph

skill = load_skill(Path("skills/pdf-tools"))
report = lint_skill(skill)
errors = [d for d in report.diagnostics if d.severity is Severity.ERROR]
description = skill.frontmatter_field("description")  # Scalar with value, line, column
deepest = max(reference_graph(skill).hops.values())
```

Build a collection before writing it:

```python
from pathlib import Path

from skillint import Target, build_collection, load_skill, write_build

skills = [load_skill(Path("skills/pdf-tools")), load_skill(Path("skills/arena"))]
result = build_collection(skills, [Target.PI, Target.CLAUDE_CODE])
if result.ok:
    write_build(result, Path("dist"))
```

`build_skill(skill, target, available_skills=...)` builds one variant. Pass the
names of skills that will be installed beside it to retain eligible sibling
links. Both build functions take loaded `Skill` objects and return artifacts
and diagnostics in a `BuildResult`.
