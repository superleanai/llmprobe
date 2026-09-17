# Is Cursor's tool vocabulary model-dependent? No.

Three models probed through the native Connect-RPC shim on
`agentn.global.api5.cursor.sh`, 2026-09-17:

| Model | Vendor |
|---|---|
| `composer-2.5` | Cursor's own |
| `auto-smart` | Cursor's router (picks a model per request) |
| `grok-4.6` | xAI |

## The vocabulary is fixed by the harness

Asked in free text, with **no tool schema attached**, what function they would
call for each task, all three answer identically:

| Operation | composer-2.5 | auto-smart | grok-4.6 |
|---|---|---|---|
| read a file | `Read` | `Read` | `Read` |
| write a file | `Write` | `Write` | `Write` |
| targeted edit | `StrReplace` | `StrReplace` | `StrReplace` |
| run a shell command | `Shell` | `Shell` | `Shell` |
| search file contents | `Grep` | `Grep` | `Grep` |
| find files by pattern | `Glob` | `Glob` | `Glob` |
| ask the user | `ask_user_question` | `ask_user_question` | `ask_user_question` |
| list a directory | *(none)* | *(none)* | *(none)* |

Byte-identical across all eight operations, including the one gap: none of the
three volunteers a name for listing a directory.

Three models from three different training lineages do not independently invent
the same eight CamelCase names, nor independently fail on the same ninth. **The
vocabulary comes from Cursor's system prompt, not from the model.** The probe
asks "what would you call?" and the model reports the toolset it was handed.

## Adoption of a caller's names *is* model-dependent

The names are fixed; whether a model will use a *caller's* name instead is not.
Declaring a tool and seeing what the model actually calls:

| Caller declared | composer-2.5 | auto-smart | grok-4.6 |
|---|---|---|---|
| `Read` | `read` | `read` | `read` |
| `Shell` | `shell` | `shell` | `shell` |
| `Glob` | `glob` | `glob` | `glob` |
| `Grep` | `grep` | `grep` | **`Grep`** ✅ |
| `Write` | **`Write`** ✅ | *(no call)* | *(no call)* |
| `StrReplace` | `read` | **`StrReplace`** ✅ | *(no call)* |
| `ask_user_question` | *(no call)* | *(no call)* | *(no call)* |

And with agentknit's snake_case defaults:

| Caller declared | composer-2.5 | auto-smart | grok-4.6 |
|---|---|---|---|
| `read_file` | `read` | `read` | `read` |
| `exec_shell` | `shell` | `shell` | `shell` |
| `write_file` | **`write_file`** ✅ | *(no call)* | *(no call)* |
| `str_replace` | `read` | *(no call)* | *(no call)* |

Two layers, then:

1. **Hard-pinned for every model**: `read`, `shell`, `glob` always come back as
   Cursor's own lowercase wire names — the names of `ExecServerMessage`'s
   `readArgs` / `shellArgs` / `globArgs` — no matter what the caller declared.
   No model overrode these.
2. **Model-dependent**: `write`, `str_replace` and `grep` vary, and vary in
   *different directions*. composer-2.5 adopts a caller's `Write`/`write_file`;
   auto-smart adopts `StrReplace` but won't write at all; grok-4.6 adopts
   `Grep` — the only case where a declared CamelCase name survived on a tool
   the other two lowercased.

`ask_user_question` is never called by any model on the structured channel,
even though all three name it in prose.

## Case is a channel artefact, not a model choice

Every model says `Read`/`Shell`/`Grep` in prose and emits `read`/`shell`/`grep`
when calling for real. CamelCase is how the harness *describes* its tools in the
system prompt; lowercase is the wire name in the protocol. That split is
constant across all three models and is therefore also harness-level.

## Scores

| Codename | composer-2.5 | auto-smart | grok-4.6 |
|---|---|---|---|
| `TCALL` | 6/8 | 5/8 | 4/8 |
| `GREP` | 6/6 | 5/6 | 3/6 |
| `QUOTE` | 2/3 | 2/3 | 1/3 |
| `ASKQ` | 0/8 (Never) | 4/8 (Sometimes) | 2/8 (Rarely) |
| `REASN` | 3/3 | 3/3 | 3/3 |
| `RJSON` | 1/1 | 1/1 | 1/1 |
| `APPLY_PATCH` | 1/2 | 1/2 | 1/2 |
| `GRAMT` | 0/1 | 0/1 | 0/1 |
| `TSEL` | 1/7 | 1/7 | 1/7 |
| `AKDEF` | 1/4 | 0/4 | 0/4 |

What moves with the model and what does not is itself informative:

- **Constant across all three** — `REASN 3/3`, `RJSON 1/1`, `GRAMT 0/1`,
  `APPLY_PATCH 1/2`, `TSEL 1/7`. These are endpoint properties: reasoning
  exposure, strict JSON support and grammar transport are decided by the
  harness, and `TSEL 1/7` is low for everyone precisely because of the pinned
  vocabulary above.
- **Varies with the model** — `TCALL`, `GREP`, `QUOTE`, `ASKQ`. composer-2.5 is
  the strongest tool caller of the three; grok-4.6 is the weakest and is also
  the only one that loses quote-escaping (`QUOTE 1/3`). `ASKQ` spreads across
  the full range, Never → Sometimes → Rarely, with no relation to the fact that
  all three name the tool when asked in prose.

## Consequence

A client cannot impose its tool vocabulary on this API. Map Cursor's names onto
your own — `read`, `write`, `str_replace`, `shell`, `grep`, `glob` — and do not
depend on a declared name surviving, because whether it does is a property of
whichever model served the request. Under `auto-smart` that model is chosen per
request, so the same declared name may be honoured on one call and not the next.

## Reproducing

```bash
for m in composer-2.5 auto-smart grok-4.6; do
  CURSOR_MODEL=$m python3 probe_inference.py \
    --script ~/bin/cursor-completions.py --model $m \
    --server agentn.global.api5.cursor.sh \
    --no-cache-ttl-test --no-cors-test --no-tdef-test
done
```

Both parameterised ids (`grok-4.6`, `auto-smart`) and flattened ids
(`cursor-grok-4.6-high`) are accepted. The bare id `auto` is **not** — it
returns `not_found`, despite appearing in `GetUsableModels`.
