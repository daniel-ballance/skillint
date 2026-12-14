---
name: demo
description: "Build fixtures: exercise the host projection."
license: LICENSE.txt
compatibility: Requires a shell.
allowed-tools: Bash
disable-model-invocation: true
metadata:
  version: '1.2'
  author: Example
  disable-model-invocation: 'false'
  argument-hint: '[command]'
  user-invocable: 'false'
  model: sonnet
  context: fork
  agent: Explore
  hooks: '{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"echo ready"}]}]}'
---
# Demo

Read [the note](../demo/references/deep/note.md), then open `../demo/references/deep/note.md` or `./../demo/references/deep/note.md`.

Open [arena](../arena/SKILL.md#arena), [arena again](../arena/SKILL.md#arena), or [another](../elsewhere/SKILL.md).

Use the [arena](../arena/SKILL.md) skill.

See ![preview](assets/preview.png).
