# Cursor's tool vocabulary: shadowed, not fixed

Three models probed through the native Connect-RPC shim, 2026-09-17:
`composer-2.5` (Cursor), `auto-smart` (Cursor's router), `grok-4.6` (xAI).

The first question was whether Cursor's insistence on its own tool names is
model-dependent. It is not — but neither is it a hard limit. It is **shadowing**:
the built-in tools occupy the slots, and a caller's tools lose. Remove the
built-ins and every model adopts the caller's vocabulary.

## 1. The vocabulary is harness-level

Asked in free text, with **no tool schema attached**, what function they would
call, all three answer identically:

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

Byte-identical, including the gap: none volunteers a name for listing a
directory. Three training lineages do not independently invent the same eight
CamelCase names and then fail on the same ninth. The vocabulary comes from
Cursor's system prompt.

Unrestricted, the model reports 22 tools: Shell, Grep, Delete, WebSearch,
WebFetch, ReadLints, EditNotebook, TodoWrite, StrReplace, Write, Read, Glob,
AskQuestion, Task, Await, GetDynamicTools, FetchMcpResource, SwitchMode,
CallDynamicTool, CreateGoal, GenerateImage, UpdateGoal.

## 2. With the built-ins loaded, a caller's names lose

Declaring your own tools and seeing what actually gets called:

| Caller declared | composer-2.5 | auto-smart | grok-4.6 |
|---|---|---|---|
| `Read` | `read` | `read` | `read` |
| `Shell` | `shell` | `shell` | `shell` |
| `Glob` | `glob` | `glob` | `glob` |
| `Grep` | `grep` | `grep` | **`Grep`** ✅ |
| `Write` | **`Write`** ✅ | *(no call)* | *(no call)* |
| `StrReplace` | `read` | **`StrReplace`** ✅ | *(no call)* |
| `ask_user_question` | *(no call)* | *(no call)* | *(no call)* |

`read`, `shell` and `glob` are pinned to Cursor's lowercase wire names
(`ExecServerMessage.readArgs` / `shellArgs` / `globArgs`) for every model. The
CamelCase names are how the harness *describes* its tools; lowercase is what
goes on the wire. Which of the remaining tools a model will adopt varies, and
varies in different directions per model — useful only as evidence that nothing
principled is happening here.

Scores in this configuration: `TSEL 1/7` and `AKDEF 0-1/4` for all three.

## 3. Strip the built-ins and the vocabulary is yours

Two undocumented mechanisms, together:

```http
x-cursor-agent-allowed-tools: mcp_tool_call
```
an HTTP header (not a request field — which is why it appears in no protobuf
capture) that leaves only MCP tools, and

```json
"mcpTools": {"mcpTools": [{"name": "read_file", "toolName": "read_file",
                           "providerIdentifier": "probe",
                           "inputSchemaJson": "{…}"}]}
```
which registers the caller's OpenAI tools as MCP tools. The model then calls
them with the caller's name intact, nested in the MCP envelope:

```json
{"toolCall": {"mcpToolCall": {"args": {"name": "read_file",
                                       "args": {"path": "/etc/hostname"}}}}}
```

Result — both models, both naming conventions:

| Caller declared | composer-2.5 | grok-4.6 |
|---|---|---|
| `Read` | **`Read`** ✅ | **`Read`** ✅ |
| `Write` | **`Write`** ✅ | **`Write`** ✅ |
| `Shell` | **`Shell`** ✅ | **`Shell`** ✅ |
| `Grep` | **`Grep`** ✅ | **`Grep`** ✅ |
| `Glob` | **`Glob`** ✅ | **`Glob`** ✅ |
| `read_file` | **`read_file`** ✅ | **`read_file`** ✅ |
| `write_file` | **`write_file`** ✅ | **`write_file`** ✅ |
| `exec_shell` | **`exec_shell`** ✅ | **`exec_shell`** ✅ |
| `str_replace` | `read_file` ❌ | **`str_replace`** ✅ |

## 4. One more thing that was measurement, not model

`AgentMode` matters. `mode: 2` is **ASK — read-only**, and the harness refuses
to write in it: *"I'm in Ask mode, so I can't create or change files."* No tool
call is emitted at all. Every write and edit failure in earlier runs was this,
not the model. `mode: 1` (AGENT) calls `write_file` immediately.

## Scores

| Codename | composer-2.5 | grok-4.6 | | composer via CLI |
|---|---|---|---|---|
| | *native + MCP + AGENT* | *native + MCP + AGENT* | | *cursor-agent -p* |
| `TCALL` | **8/8** | **8/8** | | 0/8 |
| `GREP` | **6/6** | **6/6** | | 0/6 |
| `QUOTE` | **3/3** | **3/3** | | 2/3 |
| `TSEL` | **6/7** | **6/7** | | 1/7 |
| `AKDEF` | **3/4** | **4/4** | | 1/4 |
| `ASKQ` | 6/8 (Often) | 7/8 (Often) | | 0/8 (Never) |
| `REASN` | 3/3 | 3/3 | | 2/3 |
| `RJSON` | 1/1 | 1/1 | | 1/1 |
| `APPLY_PATCH` | 1/2 | 1/2 | | 1/2 |
| `GRAMT` | 0/1 | 0/1 | | 0/1 |

Nearly every zero in the original run was infrastructure:

- `TCALL 0/8` — `cursor-agent -p` takes one prompt string and returns one text
  blob, so tool schemas had nowhere to go. The protocol has a tool channel.
- `TSEL 1/7`, `AKDEF 1/4` — built-in tools shadowing the caller's names.
- `QUOTE 2/3`, every write failure — ASK mode refusing to write.
- `ASKQ 0/8 "Never"` — the sharpest one. It was never a refusal to ask
  questions; Cursor's own `AskQuestion` occupied the slot. Stripped, both
  models ask *Often*.

What survives as genuine model behaviour, now that the harness is out of the
way:

- **composer-2.5 reads before it edits.** Asked for a targeted string
  replacement it calls `read_file` first, costing it `TSEL 6/7` and
  `AKDEF 3/4`. grok-4.6 goes straight to `str_replace` and scores 4/4.
- **grok-4.6 asks more readily** (`ASKQ 7/8` vs 6/8).
- `GRAMT 0/1` and `APPLY_PATCH 1/2` are identical everywhere and are endpoint
  properties, not model ones.

## Consequence

The earlier advice — "map Cursor's names onto your own" — was wrong. Send
`x-cursor-agent-allowed-tools: mcp_tool_call` with your tools in `mcpTools`,
run in AGENT mode, and Cursor will speak your vocabulary. Both headers are
undocumented: they appear in neither `cursor-agent --help` nor
<https://cursor.com/docs/cli/reference/parameters>, and in no public
reverse-engineering project. See
[`api-specifications/cursor-connect.md`](../../api-specifications/cursor-connect.md).

## Reproducing

```bash
for m in composer-2.5 grok-4.6; do
  CURSOR_MODEL=$m python3 probe_inference.py \
    --script ~/bin/cursor-completions.py --model $m \
    --server agentn.global.api5.cursor.sh-mcp \
    --no-cache-ttl-test --no-cors-test --no-tdef-test --no-context-test
done
```

The shim sets the header and AGENT mode automatically whenever the payload
declares `tools`. Unrestricted runs for comparison are in
`../agentn.global.api5.cursor.sh/`.
