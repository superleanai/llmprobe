# composer-2.5 over Cursor's native protocol — recap

Probed through `~/bin/cursor-completions.py`, which speaks
`agent.v1.AgentService/Run` directly. Protocol:
[`api-specifications/cursor-connect.md`](../../../api-specifications/cursor-connect.md).

Run on 2026-09-17 against CLI-equivalent client version `cli-2026.09.15-d2fe57e`.

## The finding: the harness keeps its own tool vocabulary

Cursor does not adopt the tool names a caller declares. It has its own tools,
and on most operations they win — the model answers with *Cursor's* name for
the job rather than the one in your `tools` array.

Two independent measurements agree, and the disagreement between them is the
interesting part.

**Free-text elicitation** (no tool schema attached — the model invents a name):

| Operation | Name the model volunteers |
|---|---|
| read a file | `Read` |
| write a file | `Write` |
| targeted edit | `StrReplace` |
| run a shell command | `Shell` |
| search file contents | `Grep` |
| find files by pattern | `Glob` |
| list a directory | *(none)* |
| ask the user | `ask_user_question` |

**Structured channel** (caller declares its own names, model calls one):

| Caller declared | Model called | Adopted? |
|---|---|---|
| `Write` | `Write` | ✅ |
| `write_file` | `write_file` | ✅ |
| `Read` | `read` | ❌ |
| `read_file` | `read` | ❌ |
| `StrReplace` / `str_replace` | `read` | ❌ |
| `Shell` / `exec_shell` | `shell` | ❌ |
| `Grep` | `grep` | ❌ |
| `Glob` | `glob` | ❌ |
| `ask_user_question` | *(no call)* | ❌ |

Three things follow:

1. **The substitution is not uniform.** `write` is adopted under whatever name
   the caller gives it; `read`, `grep` and `shell` are not — they come back
   under Cursor's own lowercase names no matter what was declared.
2. **Case differs by channel.** Asked in prose the model says `Read`, `Shell`,
   `Grep`; calling for real it emits `read`, `shell`, `grep`. The CamelCase
   names are how the harness *describes* its tools, the lowercase ones are the
   wire names of `ExecServerMessage`'s `readArgs` / `shellArgs` / `grepArgs`.
3. **Edits are routed through `read` first.** Asked to make a targeted string
   replacement, the model calls `read` — the harness's edit flow reads before
   it writes, so a single-shot probe never reaches the edit tool.

Probing `auto-smart` and `grok-4.6` shows the vocabulary above is **not**
model-dependent — all three volunteer the same eight names, including the same
gap on `list_directory` — while *adoption* of a caller's names is. See
[tool-vocabulary.md](../tool-vocabulary.md).

This is why `AKDEF` is 1/4 and `TSEL` 1/7 while `TCALL` is 6/8: the model is
using the structured tool-call channel correctly and often, it is simply not
using the caller's vocabulary. Any client built on this API must map Cursor's
tool names onto its own, not the reverse.

## Scores

| Codename | Native | Via `cursor-agent -p` |
|---|---|---|
| `TCALL` | **6/8** structured | 0/8 |
| `GREP` | **6/6** | 0/6 |
| `REASN` | **3/3** | 2/3 |
| `RJSON` | 1/1 | 1/1 |
| `QUOTE` | 2/3 | 2/3 |
| `APPLY_PATCH` | 1/2 | 1/2 |
| `GRAMT` | 0/1 | 0/1 |
| `TSEL` | 1/7 | 1/7 |
| `AKDEF` | 1/4 | 1/4 |
| `ASKQ` | 0/8 (Never) | 0/8 (Never) |

`TCALL 0→6` and `GREP 0→6` were never facts about the model: `cursor-agent -p`
takes one prompt string and returns one text blob, so tool schemas had nowhere
to go. The protocol has a tool channel; the CLI's argv interface does not
expose it.

Two numbers not to lean on:

- **Context window "1,200,000" is not a measurement.** It comes from an
  oversized prompt being *accepted*, and this protocol never reports an input
  token count (the shim emits `prompt_tokens: 0`), so there is nothing to
  confirm ingestion. The harness most likely truncated. Read it as "did not
  reject".
- **`STRM 0/1`** is an artefact of llmprobe's `--script` mode being one-shot.
  The protocol streams natively (`textDelta` frames).

## Available models

Cursor publishes the same catalogue twice, under two naming schemes.

### Parameterised catalogue — `GET https://api.cursor.com/v1/models` (39)

Each id carries a knob grid whose cross-product the flattened catalogue
spells out. Both naming schemes are accepted where a model id is expected.

| Model | Name | Knobs | Variants |
|---|---|---|---|
| `auto-smart` | Auto | optimize_for=intelligence / balanced / cost | 3 |
| `default` | Auto | - | 1 |
| `grok-4.6` | Cursor Grok 4.6 | effort=low / medium / high / xhigh fast=false / true | 8 |
| `composer-2.5` | Composer 2.5 | fast=false / true | 2 |
| `claude-opus-5` | Claude Opus 5 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max fast=false / true | 32 |
| `claude-opus-4-8` | Claude Opus 4.8 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max fast=false / true | 40 |
| `gpt-5.6-sol` | GPT-5.6 Sol | context=272k / 1m reasoning=none / low / medium / high / xhigh / max fast=false / true | 24 |
| `gpt-5.5` | GPT-5.5 | context=272k / 1m reasoning=none / low / medium / high / extra-high fast=false / true | 15 |
| `claude-fable-5-1` | Claude Fable 5.1 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max | 20 |
| `claude-fable-5` | Claude Fable 5 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max | 20 |
| `grok-4.5` | Cursor Grok 4.5 | effort=low / medium / high fast=false / true | 6 |
| `gemini-3.8-flash` | Gemini 3.8 Flash | reasoning_effort=low / medium / high | 3 |
| `gemini-3.7-flash` | Gemini 3.7 Flash | effort=low / medium / high | 3 |
| `muse-spark-1.3` | Muse Spark 1.3 | context=300k / 1m effort=minimal / low / medium / high / xhigh / max | 12 |
| `gpt-5.6-terra` | GPT-5.6 Terra | context=272k / 1m reasoning=none / low / medium / high / xhigh / max fast=false / true | 24 |
| `claude-sonnet-5` | Claude Sonnet 5 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max | 20 |
| `claude-sonnet-4-6` | Claude Sonnet 4.6 | thinking=false / true context=200k / 1m effort=low / medium / high / max | 16 |
| `gpt-5.3-codex` | Codex 5.3 | reasoning=low / medium / high / extra-high fast=false / true | 8 |
| `claude-opus-4-7` | Claude Opus 4.7 | thinking=false / true context=300k / 1m effort=low / medium / high / xhigh / max fast=false / true | 40 |
| `gpt-5.4` | GPT-5.4 | context=272k / 1m reasoning=none / low / medium / high / extra-high fast=false / true | 15 |
| `claude-opus-4-6` | Claude Opus 4.6 | thinking=false / true context=200k / 1m effort=low / medium / high / max | 16 |
| `claude-opus-4-5` | Claude Opus 4.5 | thinking=false / true | 2 |
| `gpt-5.2` | GPT-5.2 | reasoning=low / medium / high / extra-high fast=false / true | 8 |
| `gpt-5.6-luna` | GPT-5.6 Luna | context=272k / 1m reasoning=none / low / medium / high / xhigh / max fast=false / true | 24 |
| `gemini-3.6-flash` | Gemini 3.6 Flash | effort=minimal / low / medium / high | 4 |
| `gemini-3.1-pro` | Gemini 3.1 Pro | - | 1 |
| `gpt-5.4-mini` | GPT-5.4 Mini | reasoning=none / low / medium / high / xhigh | 5 |
| `gpt-5.4-nano` | GPT-5.4 Nano | reasoning=none / low / medium / high / xhigh | 5 |
| `claude-haiku-4-5` | Claude Haiku 4.5 | thinking=false / true | 2 |
| `claude-sonnet-4-5` | Claude Sonnet 4.5 | thinking=false / true context=200k | 2 |
| `gpt-5.1` | GPT-5.1 | reasoning=low / medium / high | 3 |
| `gemini-3-flash` | Gemini 3 Flash | - | 1 |
| `gemini-3.5-flash` | Gemini 3.5 Flash | - | 1 |
| `claude-sonnet-4` | Claude Sonnet 4 | thinking=false / true context=200k | 2 |
| `gpt-5-mini` | GPT-5 Mini | - | 1 |
| `gemini-2.5-flash` | Gemini 2.5 Flash | - | 1 |
| `kimi-k3` | Kimi K3 | reasoning=low / high / max | 3 |
| `kimi-k2.7-code` | Kimi K2.7 Code | - | 1 |
| `glm-5.2` | GLM 5.2 | reasoning=high / max | 2 |

### Flattened catalogue — `AgentService/GetUsableModels` (223)

The ids this endpoint accepts directly, one per knob combination.

- **claude-opus** (56): `claude-opus-5-thinking-high`, `claude-opus-5-thinking-high-fast`, `claude-opus-5-low`, `claude-opus-5-low-fast`, `claude-opus-5-medium`, `claude-opus-5-medium-fast`, `claude-opus-5-high`, `claude-opus-5-high-fast`, `claude-opus-5-thinking-low`, `claude-opus-5-thinking-low-fast`, `claude-opus-5-thinking-medium`, `claude-opus-5-thinking-medium-fast`, `claude-opus-5-thinking-xhigh`, `claude-opus-5-thinking-xhigh-fast`, `claude-opus-5-thinking-max`, `claude-opus-5-thinking-max-fast`, `claude-opus-4-8-low`, `claude-opus-4-8-low-fast`, `claude-opus-4-8-medium`, `claude-opus-4-8-medium-fast`, `claude-opus-4-8-high`, `claude-opus-4-8-high-fast`, `claude-opus-4-8-xhigh`, `claude-opus-4-8-xhigh-fast`, `claude-opus-4-8-max`, `claude-opus-4-8-max-fast`, `claude-opus-4-8-thinking-low`, `claude-opus-4-8-thinking-low-fast`, `claude-opus-4-8-thinking-medium`, `claude-opus-4-8-thinking-medium-fast`, `claude-opus-4-8-thinking-high`, `claude-opus-4-8-thinking-high-fast`, `claude-opus-4-8-thinking-xhigh`, `claude-opus-4-8-thinking-xhigh-fast`, `claude-opus-4-8-thinking-max`, `claude-opus-4-8-thinking-max-fast`, `claude-opus-4-7-low`, `claude-opus-4-7-low-fast`, `claude-opus-4-7-medium`, `claude-opus-4-7-medium-fast`, `claude-opus-4-7-high`, `claude-opus-4-7-high-fast`, `claude-opus-4-7-xhigh`, `claude-opus-4-7-xhigh-fast`, `claude-opus-4-7-max`, `claude-opus-4-7-max-fast`, `claude-opus-4-7-thinking-low`, `claude-opus-4-7-thinking-low-fast`, `claude-opus-4-7-thinking-medium`, `claude-opus-4-7-thinking-medium-fast`, `claude-opus-4-7-thinking-high`, `claude-opus-4-7-thinking-high-fast`, `claude-opus-4-7-thinking-xhigh`, `claude-opus-4-7-thinking-xhigh-fast`, `claude-opus-4-7-thinking-max`, `claude-opus-4-7-thinking-max-fast`
- **gpt-5.6** (36): `gpt-5.6-sol-high`, `gpt-5.6-sol-high-fast`, `gpt-5.6-sol-xhigh`, `gpt-5.6-sol-xhigh-fast`, `gpt-5.6-luna-high`, `gpt-5.6-sol-none`, `gpt-5.6-sol-none-fast`, `gpt-5.6-sol-low`, `gpt-5.6-sol-low-fast`, `gpt-5.6-sol-medium`, `gpt-5.6-sol-medium-fast`, `gpt-5.6-sol-max`, `gpt-5.6-sol-max-fast`, `gpt-5.6-terra-none`, `gpt-5.6-terra-none-fast`, `gpt-5.6-terra-low`, `gpt-5.6-terra-low-fast`, `gpt-5.6-terra-medium`, `gpt-5.6-terra-medium-fast`, `gpt-5.6-terra-high`, `gpt-5.6-terra-high-fast`, `gpt-5.6-terra-xhigh`, `gpt-5.6-terra-xhigh-fast`, `gpt-5.6-terra-max`, `gpt-5.6-terra-max-fast`, `gpt-5.6-luna-none`, `gpt-5.6-luna-none-fast`, `gpt-5.6-luna-low`, `gpt-5.6-luna-low-fast`, `gpt-5.6-luna-medium`, `gpt-5.6-luna-medium-fast`, `gpt-5.6-luna-high-fast`, `gpt-5.6-luna-xhigh`, `gpt-5.6-luna-xhigh-fast`, `gpt-5.6-luna-max`, `gpt-5.6-luna-max-fast`
- **claude-fable** (20): `claude-fable-5-thinking-high`, `claude-fable-5-thinking-xhigh`, `claude-fable-5-1-low`, `claude-fable-5-1-medium`, `claude-fable-5-1-high`, `claude-fable-5-1-xhigh`, `claude-fable-5-1-max`, `claude-fable-5-1-thinking-low`, `claude-fable-5-1-thinking-medium`, `claude-fable-5-1-thinking-high`, `claude-fable-5-1-thinking-xhigh`, `claude-fable-5-1-thinking-max`, `claude-fable-5-low`, `claude-fable-5-medium`, `claude-fable-5-high`, `claude-fable-5-xhigh`, `claude-fable-5-max`, `claude-fable-5-thinking-low`, `claude-fable-5-thinking-medium`, `claude-fable-5-thinking-max`
- **gpt-5.4** (17): `gpt-5.4-low`, `gpt-5.4-medium`, `gpt-5.4-medium-fast`, `gpt-5.4-high`, `gpt-5.4-high-fast`, `gpt-5.4-xhigh`, `gpt-5.4-xhigh-fast`, `gpt-5.4-mini-none`, `gpt-5.4-mini-low`, `gpt-5.4-mini-medium`, `gpt-5.4-mini-high`, `gpt-5.4-mini-xhigh`, `gpt-5.4-nano-none`, `gpt-5.4-nano-low`, `gpt-5.4-nano-medium`, `gpt-5.4-nano-high`, `gpt-5.4-nano-xhigh`
- **cursor-grok** (14): `cursor-grok-4.6-high-fast`, `cursor-grok-4.5-high`, `cursor-grok-4.5-high-fast`, `cursor-grok-4.6-low`, `cursor-grok-4.6-low-fast`, `cursor-grok-4.6-medium`, `cursor-grok-4.6-medium-fast`, `cursor-grok-4.6-high`, `cursor-grok-4.6-xhigh`, `cursor-grok-4.6-xhigh-fast`, `cursor-grok-4.5-low`, `cursor-grok-4.5-low-fast`, `cursor-grok-4.5-medium`, `cursor-grok-4.5-medium-fast`
- **gemini-3** (13): `gemini-3.7-flash-high`, `gemini-3.8-flash-low`, `gemini-3.8-flash-medium`, `gemini-3.8-flash-high`, `gemini-3.7-flash-low`, `gemini-3.7-flash-medium`, `gemini-3.6-flash-minimal`, `gemini-3.6-flash-low`, `gemini-3.6-flash-medium`, `gemini-3.6-flash-high`, `gemini-3.1-pro`, `gemini-3-flash`, `gemini-3.5-flash`
- **claude-sonnet** (10): `claude-sonnet-5-thinking-high`, `claude-sonnet-5-thinking-xhigh`, `claude-sonnet-5-low`, `claude-sonnet-5-medium`, `claude-sonnet-5-high`, `claude-sonnet-5-xhigh`, `claude-sonnet-5-max`, `claude-sonnet-5-thinking-low`, `claude-sonnet-5-thinking-medium`, `claude-sonnet-5-thinking-max`
- **gpt-5.5** (10): `gpt-5.5-none`, `gpt-5.5-none-fast`, `gpt-5.5-low`, `gpt-5.5-low-fast`, `gpt-5.5-medium`, `gpt-5.5-medium-fast`, `gpt-5.5-high`, `gpt-5.5-high-fast`, `gpt-5.5-extra-high`, `gpt-5.5-extra-high-fast`
- **gpt-5.3** (8): `gpt-5.3-codex-low`, `gpt-5.3-codex-low-fast`, `gpt-5.3-codex`, `gpt-5.3-codex-fast`, `gpt-5.3-codex-high`, `gpt-5.3-codex-high-fast`, `gpt-5.3-codex-xhigh`, `gpt-5.3-codex-xhigh-fast`
- **gpt-5.2** (8): `gpt-5.2`, `gpt-5.2-low`, `gpt-5.2-low-fast`, `gpt-5.2-fast`, `gpt-5.2-high`, `gpt-5.2-high-fast`, `gpt-5.2-xhigh`, `gpt-5.2-xhigh-fast`
- **muse-spark** (6): `muse-spark-1.3-minimal`, `muse-spark-1.3-low`, `muse-spark-1.3-medium`, `muse-spark-1.3-high`, `muse-spark-1.3-xhigh`, `muse-spark-1.3-max`
- **claude-4.6** (6): `claude-4.6-sonnet-medium`, `claude-4.6-sonnet-medium-thinking`, `claude-4.6-opus-high`, `claude-4.6-opus-max`, `claude-4.6-opus-high-thinking`, `claude-4.6-opus-max-thinking`
- **claude-4.5** (4): `claude-4.5-opus-high`, `claude-4.5-opus-high-thinking`, `claude-4.5-sonnet`, `claude-4.5-sonnet-thinking`
- **kimi-k** (4): `kimi-k3-low`, `kimi-k3-high`, `kimi-k3-max`, `kimi-k2.7-code`
- **gpt-5.1** (3): `gpt-5.1-low`, `gpt-5.1`, `gpt-5.1-high`
- **composer-2** (2): `composer-2.5`, `composer-2.5-fast`
- **claude-4** (2): `claude-4-sonnet`, `claude-4-sonnet-thinking`
- **glm-5** (2): `glm-5.2-high`, `glm-5.2-max`
- **default** (1): `default`
- **gpt-5** (1): `gpt-5-mini`
