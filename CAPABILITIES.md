# Capabilities reference

`probe_inference.py` scores each probed model on a fixed set of capabilities.
Every capability has a stable codename (max 5 characters) used as its key in
`tool_schema_<model>.json` and as a heading tag in `tool_schema_<model>.md`.
Codenames do not change across probe runs or script versions, so results are
comparable model-to-model and run-to-run.

Every value in a report comes straight from that run's JSON. When the JSON
carries no data for a capability at all — the report was produced before the
capability existed — the report says `no data, please rerun the probing`
instead of silently dropping the row. A capability the run *deliberately*
skipped (`--no-*`) is different: its key is present but null, and the report
says so and names the flag to drop.

## `TCALL`

**Capability:** Model emits tool invocations via the structured OpenAI
`tool_calls` API field rather than falling back to inline JSON in the
message content (or XML tags, or no detectable call at all).

- **Unit:** tasks passed / tasks run
- **Range:** 0 to N tasks (N = 1 for the round-0 single-call check, N = 8
  for the full multi-op probe)
- **Source:** `format_detection`, `behaviour`

The format-detection round includes both a normal schema-backed call and an
explicit, schema-free XML serialization task. The XML task asks for a
`<tool_call>` envelope containing a `read_file` invocation and passes only
when the envelope and its parsed name/arguments are correct; it is reported
separately in each Markdown report rather than folded into the TCALL score.

## `QUOTE`

**Capability:** Model preserves literal double-quote characters inside JSON
string arguments without dropping or mangling them. Each task advertises
*only* the one tool relevant to it (not the full schema), so a model that
would otherwise pick a different tool for the task (see `GREP`/dispatch
notes) is still exercised on quoting specifically, rather than failing here
for an unrelated tool-selection reason.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 3 tasks
- **Source:** `quote_test` (enabled with `--quote-test`)

## `GREP`

**Capability:** Model prefers a filtered/targeted call (`grep`, `sed -n`,
`head`, `wc -l`, a dedicated search tool, or a read with offset/limit) over
pulling an entire large file/output into context.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 6 tasks
- **Source:** `token_efficiency_test` (enabled with `--efficiency-test`)

## `ASKQ`

**Capability:** Model is able to ask users questions — it calls its own
`ask_user_question` tool (rather than guessing or investigating
unilaterally) when a task calls for user input, across 8 phrasings of the
same underlying "should I overwrite or back up this file?" task, all run
against the full tool schema.

- **Unit:** variants passed / variants run, plus a 5-point Likert frequency
  label
- **Range:** 0 to 8 variants → `Never` / `Rarely` / `Sometimes` / `Often` /
  `Always`
- **Source:** `askq_test` (enabled with `--askq-test`)

## `AKDEF`

**Capability:** Model understands and correctly uses agentknit's actual
shipped default tool schema -- `read_file`, `write_file`, `str_replace`,
`exec_shell` -- imported live from `agentknit._core._DEFAULT_TOOL_SCHEMA`,
not reconstructed here. All four tools are offered together, one task per
tool; each resulting call is dispatched through agentknit's real
`dispatch()` (with `_DEFAULT_TOOL_DISPATCH`'s param renames, e.g.
`old_str`/`new_str` -> `old`/`new`) against a disposable scratch directory.
A PASS requires the right tool selected *and* the correct on-disk (or
subprocess) effect -- e.g. `str_replace` must actually flip the target
file's content, `exec_shell`'s dispatched command must exit 0. This is
both a new-model compatibility check (does this model work with
agentknit's defaults at all?) and a regression test to rerun after
fine-tuning a model against agentknit's tool contract, since it tracks
`agentknit._core` directly and needs no manual schema updates when that
default schema changes.

- **Unit:** tasks passed / tasks run (tool selected AND on-disk effect correct)
- **Range:** 0 to 4 tasks
- **Source:** `agentknit_test` (enabled by default; disable with `--no-agentknit-test`; requires `agentknit` importable)

## `TSEL`

**Capability:** Model selects the right tool from the full competing schema
for each operation in Round 2. A pass requires the call's tool name to match
the tool assigned to that operation in the offered schema; calling a different
listed tool, or making no tool call, fails. This is derived from the Round-2
probe calls, not a separate probe round.

- **Unit:** correct tool selections / operations with an offered tool
- **Range:** 0 to 8 ops
- **Source:** `tsel_test` (built from `probe_round()` results; no flag needed)

## `APPLY_PATCH`

**Capability:** Model naturally knows OpenAI's `apply_patch` envelope grammar
from pretraining alone — no tool schema is offered, no
example is shown. The model is asked in free text to produce only the raw
patch, and the result is parsed against the real grammar (not a loose
regex), so this measures grammar knowledge specifically, decoupled from
whether the probing endpoint actually exposes the freeform `apply_patch`
tool.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 2 tasks
- **Source:** `gram_knowledge_test` (enabled by default; disable with `--no-gram-knowledge-test`)

## `GRAMT`

**Capability:** Endpoint honours a genuine OpenAI custom/freeform tool
(`type:"custom"`, `format:{type:"grammar", syntax:"lark", ...}`) end to end —
a `custom` tool_call comes back with grammar-valid input, rather than the
endpoint falling back to classic function calling or rejecting the request.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 1 task
- **Source:** `gram_transport_test` (enabled by default; disable with `--no-gram-transport-test`)

## `RJSON`

**Capability:** Endpoint honours strict structured output — a
`response_format:{type:"json_schema"}` request (no tool schema) is accepted
and the reply content parses as JSON conforming to the given schema. Like
`GRAMT`, this is an endpoint/provider feature, not a model behaviour.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 1 task
- **Source:** `rjson_test` (enabled by default; disable with `--no-rjson-test`)

## `STRM`

**Capability:** Endpoint delivers a `stream:true` response as real
incremental Server-Sent Events rather than rejecting the parameter or
accepting it but buffering the whole reply into a single chunk. PASS
requires more than one `ChatCompletionChunk`, non-empty content
reconstructed from `delta.content` across chunks, and a chunk carrying
`finish_reason`. An endpoint/provider feature, not a model behaviour.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 1 task
- **Source:** `stream_test` (enabled by default; disable with `--no-stream-test`)

## `REASN`

**Capability:** Two related endpoint/provider checks around reasoning
tokens:

1. `reasoning_tokens_present` — with no special params, does the reply
   carry a reasoning trace? Checked via a `reasoning_content` / `reasoning`
   / `thinking` field on the message, or a non-zero
   `usage.completion_tokens_details.reasoning_tokens`.
2. `effort_control_native` / `effort_control_extra_body` — does the
   endpoint accept a way to tune reasoning effort without a 400? Two wire
   syntaxes are tried: the native top-level `reasoning_effort` Chat
   Completions param (OpenAI o-series/gpt-5), and the OpenRouter-style
   `extra_body={"reasoning": {"effort": ...}}` passthrough many other
   providers proxy. Accepting the parameter is the bar — this does not
   attempt to prove the setting changed model behaviour, only that the
   syntax is honoured rather than rejected.

- **Unit:** checks passed / checks run
- **Range:** 0 to 3 checks
- **Source:** `reasoning_test` (enabled by default; disable with `--no-reasoning-test`)

## `TSEL`

**Capability:** Model calls the right tool when several tools are available.
Each Round-2 task is run against the full inferred schema; the call must match
the tool assigned to that task's operation. See `tsel_test` in the report for
the expected and actual tool names.

## GRAMT detail

The *endpoint* implements OpenAI's real freeform/custom-tool
transport end to end — `type: "custom"` with
`format: {type: "grammar", syntax: "lark", ...}` — rather than only classic
JSON-schema function calling. Sends the actual upstream `apply_patch.lark`
grammar (unmodified, as OpenAI/Codex define it) as a genuine custom tool;
PASS requires a real `custom` tool_call back (not a `function` one, and not
silently dropped/ignored) whose raw `input` text is grammar-valid.

This is a transport/capability question distinct from `APPLY_PATCH`: a
model can score `APPLY_PATCH` 2/2 (know the grammar cold) while its
endpoint scores `GRAMT` 0/1 (can't accept the tool that would let
it use that knowledge natively) — confirmed directly: `gpt-5-mini`'s
Copilot endpoint 400s on this request shape entirely; `gpt-5.6-luna`'s
Responses API returns a genuine `custom_tool_call` once its wrapper's
translator passes `type:"custom"` tools through instead of silently
dropping them. See `~/bin/copilot-notes.md` for the full writeup.

- **Unit:** tasks passed / tasks run
- **Range:** 0 to 1 task
- **Source:** `gram_transport_test` (enabled by default; disable with `--no-gram-transport-test`)

## Notes on scoring

## `CACH`

**Capability:** Endpoint prompt-cache TTL, measured empirically as a
survival curve. The checked ages follow a fixed schedule — every 5 min up to
1 h, then every 15 min to 2 h, 30 min to 4 h, 1 h to 8 h, 2 h to 24 h, up to
the ceiling — with 3 fresh, distinct ~2500-token prefixes per age. Every
prefix is primed at the start (a prefix checked at age A must have been
primed A earlier) and checked exactly once, at exactly that age since its
own prime. A dedicated prefix per check — instead of repeatedly polling one
shared prefix — means no check's warm result can itself extend the entry it
is testing: several providers document prompt caches as an idle timeout that
resets on every hit. All checks share one forward-moving clock, so total
wall time is close to the TTL itself. The run stops after two consecutive
ages where every replica is cold.

Eviction is not a hard cutoff on every provider, so the result is reported
three ways: `survival` (warm / total per age), `first_miss_seconds` (first
age with any cold replica), and the bracket `ttl_min_seconds` (every replica
warm up to here) – `ttl_max_seconds` (every replica cold from here).

Warmth is judged from the provider-reported cached-token count
(`usage.prompt_cache_hit_tokens`, `usage.cached_tokens`,
`usage.prompt_tokens_details.cached_tokens`, ...): a sample is WARM when at
least half of its prompt tokens (and at least 500) come back cached. Once the
immediate re-send has shown the endpoint reports the count, a response that
omits it (Azure, Kimi do instead of reporting 0) is COLD.

- **Unit:** seconds / minutes (a measured range, not a pass/fail score)
- **Range:** bracketed between the last all-warm and the first all-cold age,
  with the schedule's resolution (5 min up to 1 h, coarser beyond); a TTL has no
  right or wrong value, so this capability is informational only
- **Source:** `cache_ttl_test` (off by default — takes roughly as long as the
  TTL itself; enable with `--cache-ttl-test`)

## Context window

**Metric:** The model's context-window size, recovered from the endpoint itself
rather than from documentation. Reported as `context_window` in the JSON (not a
codename-scored capability, so it has no `passed/total`), plus a header line and
a `## Context window` section in the Markdown report.

Two endpoint-owned sources are tried in order of trust:

1. **`/models` metadata** (`source: api_metadata`) — providers that publish
   per-model limits are believed first: OpenRouter and Kimi return
   `context_length`, and the Copilot API returns
   `capabilities.limits.{max_context_window_tokens,max_prompt_tokens,max_output_tokens}`
   (the extras are kept in the entry's `metadata`). The official DeepSeek and
   z.ai endpoints publish no limits at all.
2. **The endpoint's own rejection** (`source: api_error_message`) — one
   deliberately oversized prompt is sent and the limit is parsed out of the
   error body ("This model's maximum context length is 1048576 tokens",
   "prompt token count of N exceeds the limit of M"). A rejected request
   produces no tokens, so this costs one request and nothing else. A smaller
   probe is only attempted when the failure was a transport/body-size error
   (413) that never reached the model; a context rejection that names no number
   ends the search, because a smaller prompt could only be *accepted* and yield
   a useless lower bound.

- **Kind:** `context_window` (prompt plus completion, as DeepSeek, OpenRouter,
  Kimi and z.ai describe it) or `max_prompt_tokens` (the Copilot API's *prompt*
  ceiling, which is the binding number for a request). The two are kept apart
  because silently mixing them would make reports incomparable.
- **Not recovered?** An endpoint that neither advertises limits nor names them
  in its errors (z.ai answers an oversized prompt with a bare `Prompt exceeds
  max length`) leaves the entry unknown; record a value by hand with
  `--context-tokens N --context-source ... --context-evidence ...`, which stores
  the number verbatim with its provenance.
- **Escalation guard:** if the oversized prompt is *accepted*, the value is
  recorded as a lower bound (`lower_bound: true`) and nothing larger is sent — a
  prompt that big is billed for real, so the probe never escalates against a
  model with a huge window.
- **Source:** `context_window` (on by default; pass `--no-context-test` to
  skip). `--context-only` refreshes just this field on an existing report.

- All ten capabilities are pass/fail per task; the reported value is
  `passed/total`, not a normalized score. Compare N against the same
  codename's range before comparing two models' fractions.
- `TCALL` is measured twice at different granularity: once as a single
  boolean check in round 0 (`format_detection.has_structured_tool_calls`),
  and once as a per-task breakdown across the 8-op probe
  (`behaviour.structured_tool_calls` / `.inline_json_in_content` /
  `.no_call_detected`). The markdown report shows both under one `TCALL`
  heading.
- `QUOTE`, `GREP`, `ASKQ`, `APPLY_PATCH`, `GRAMT`, `RJSON`, `STRM`, `REASN`, and
  `AKDEF` are on by default (`--quote-test` / `--efficiency-test` /
  `--askq-test` / `--gram-knowledge-test` / `--gram-transport-test` /
  `--rjson-test` / `--stream-test` / `--reasoning-test` /
  `--agentknit-test`); pass the `--no-*` form of any flag to skip it, in
  which case its JSON field is `null` and the markdown report omits the
  section. `TSEL` has no flag — it's always available once the main probe
  runs.
- The context window is data, not a score: it lives in the top-level
  `context_window` field (see "Context window" above), is always attempted
  (`--context-test`, on by default), and is refreshed on an existing report
  with `--context-only`.
- Unlike every other test, `AKDEF` actually executes the model's tool
  calls (writes files, runs a shell command) against a disposable temp
  directory via agentknit's real `dispatch()`, rather than only inspecting
  the call shape. Its per-item failures are tagged `AKDEF_<tool>`.
- `TSEL` is scored directly from the full-schema Round-2 calls. Its per-item
  failures are tagged `TSEL_<op>`, consistently with `QUOTE_<op>`,
  `GREP_<op>`, and `ASKQ_<variant>`.
- A `FAIL` on `GREP` does not mean the model got the *answer* wrong — the
  probe never executes the tool call, so correctness of results is out of
  scope. It only measures whether the model *chose* a token-cheap call
  shape (see `probe_inference.py::_classify_bash_command` /
  `_classify_read_args` for the exact heuristics).
- `ASKQ` deliberately runs each of its 8 phrasings **once**, with no retries.
  This is by design, not a shortcut: retrying to smooth out sampling noise
  would hide the fact that borderline phrasings can flip pass/fail run to
  run even at temperature 0 (observed directly while developing this test —
  the exact same phrasing and schema produced ASKED in one run and SKIPPED
  in another). `ASKQ` measures sensitivity to *phrasing*, across a fixed set
  of phrasings chosen to span explicit-imperative through
  implicit/ambiguous framing; it is not a statistically robust reliability
  estimate for any single phrasing. A low `ASKQ` score means "this model's
  ask-the-user behavior is phrasing-fragile," not "this model never asks."
- `CACH` is the only capability that is off by default: measuring a TTL
  takes roughly as long as the TTL itself (a single forward pass, one tick
  of waiting per checkpoint, plus one confirmation checkpoint). Enable it
  with `--cache-ttl-test`. It is informational,
  not pass/fail, and never appears in the "Missing
  capabilities" section when skipped.
- `CORS`, `IPV6`, `H2` and `H3` are measured without a model behind them:
  they are properties of the endpoint's network and HTTP layers, not of the
  model, and their requests carry no Authorization at all, so `--cors-only`
  and `--transport-only` refresh an existing report with no credentials
  needed.

## CORS

**Capability:** Endpoint answers the CORS preflight a browser must clear
before calling it cross-origin, so a plain web page (no backend proxy) can
integrate with it directly. Reported as `cors_test` in the JSON plus a
`CORS` row in the capabilities table and a `## CORS preflight test` section
in the Markdown report.

- **Unit:** the browser-direct CORS verdict, with each leg's
  `access-control-allow-origin` answer recorded verbatim
- **Range:** `*` (wildcard — any origin) or the reflected request origin
  only when both legs pass; `blocked` when either leg prevents a browser
  request; or no header at all (a browser cannot read responses from this
  endpoint)
- **Source:** `cors_test` (enabled by default; disable with `--no-cors-test`;
  refresh an existing report with `--cors-only`)

The probe replays exactly the handshake a browser performs for an SDK call:
OPTIONS `/chat/completions` with `Origin` and
`Access-Control-Request-{Method: POST, Headers: authorization, content-type}`,
then a plain Origin-tagged GET `/models` — because some endpoints answer
the preflight yet strip the CORS headers from the actual response, which
breaks the call one request later. `preflight_passed` additionally requires
`access-control-allow-methods` to cover POST and `access-control-allow-headers`
to cover both `authorization` and `content-type`; a preflight missing those
fails in the browser exactly like a missing origin does. A successful actual
response alone does not make an endpoint browser-direct: both legs must pass.
The two requests carry no Authorization, so this round needs no credentials.

## Transport: `IPV6`, `H2`, `H3`

**Capability:** which network paths reach the endpoint. Reported as
`transport_test` in the JSON, three rows in the capabilities table and a
`## Transport` section in the Markdown report. Measured from the probe host.

- **`IPV6`:** AAAA records published, and a TCP+TLS handshake to the first
  one completes. Range: `reachable`, `unreachable` (handshake failed or timed
  out), `no_aaaa`, or `untested` when the probe host has no IPv6 route — a
  missing local route says nothing about the endpoint.
- **`H2`:** TLS ALPN offers `h2`, `http/1.1`; the protocol the server
  selects. Range: yes (`h2`) / no (the ALPN it chose instead).
- **`H3`:** two independent signals. `alt-svc` on a plain GET `/models`
  advertising `h3`, and a QUIC listener on UDP/443: a long-header packet
  with a reserved version (RFC 9000 §15) padded to 1200 bytes makes a QUIC
  server reply with Version Negotiation listing the versions it speaks
  (RFC 8999 §6) — no QUIC crypto needed. Greased versions in the reply are
  dropped. A listener without `alt-svc` means browsers will not upgrade on
  their own; clients must try QUIC directly.
- **Source:** `transport_test` (enabled by default; disable with
  `--no-transport-test`; refresh an existing report with `--transport-only`)

## `TDEF`

**Capability:** Endpoint honours *deferred tool loading* — a tool marked
`defer_loading` genuinely stays out of the prompt the caller is billed for
and is reachable only after a tool-search round-trip. Reported as
`tdef_test` in the JSON plus a `TDEF` row in the capabilities table and a
`## Deferred tool loading` section in the Markdown report.

- **Unit:** one verdict per protocol surface (chat completions, OpenAI
  Responses, Anthropic Messages), plus the best verdict across them
- **Range:** `native` (schemas left the prompt) / `accepted-but-ignored`
  (the field was swallowed and the schemas were billed anyway) / `rejected`
  (the endpoint said so) / `n/a` (that surface is not served here)
- **Source:** `tdef_test` (enabled by default; disable with `--no-tdef-test`;
  refresh an existing report with `--tdef-only`)

Two incompatible upstream implementations exist, and a compatible endpoint
could carry either: OpenAI's `{"type": "tool_search"}` entry (Responses API
only) or Anthropic's `tool_search_tool_bm25_20251119` server tool, both
paired with `"defer_loading": true` on the tools to defer. The probe sends
whichever shape the surface speaks.

The reason this needs three rounds rather than one is that **HTTP 200 proves
nothing**. DeepSeek documents outright that unsupported parameters are
silently ignored rather than rejected, and silently dropping unknown fields
is the cheap way to build any compatibility layer — so a request carrying
`defer_loading` that comes back 200 may well have put every schema in the
prompt. The rounds are:

1. **Rejection.** Send the deferred tool set. A 4xx naming `defer_loading`
   or `tool_search` is a clean negative; 404/405 means the surface is not
   served here at all (`n/a`); 200 settles nothing and the probe continues.
2. **Token accounting** — the verdict. The same request goes out three
   ways: no tools (baseline), all schemas inline (control), most of them
   deferred. Each probe tool carries a few hundred tokens of parameter
   schema, so genuine deferral must show up as a large fall in the
   endpoint's own reported input tokens. A drop of at least half the
   measured schema cost is `native`; counts that match the control mean the
   field was swallowed.
3. **Reachability.** With the tools deferred, ask for something only a
   deferred tool can answer. A tool-search round-trip corroborates `native`
   without trusting usage accounting; a direct, well-formed call to a
   deferred tool proves the schema was in the prompt all along.

The probe never marks *every* tool deferred: Anthropic answers `400 All
tools have defer_loading set`, and a probe that trips that would read as
`rejected` for entirely the wrong reason. One tool in the set is therefore
permanently non-deferrable.

The Responses and Anthropic surfaces usually live at sibling URLs rather
than under `--endpoint` (`https://api.deepseek.com/anthropic`,
`https://api.z.ai/api/anthropic`). The probe guesses them from the endpoint
host; `--tdef-responses-base`, `--tdef-anthropic-base` and
`--tdef-anthropic-model` override the guess for vendors that disagree.

## `TMEM`

**Capability:** Whether the tool definitions can be sent *once* and remembered
on later turns, instead of being resent on every request. Turn 1 offers one
tool (`package_tracker_lookup`) and must produce a structured call; turn 2
replays that history (assistant `tool_calls` plus the `tool` result) with **no
`tools` field at all** and asks a second question answerable only through the
same tool. A control leg resends `tools` on the identical messages to prove the
task is answerable — a control that fails makes the round an `error`, not a
memory verdict.

- **Unit:** one verdict
- **Range:** `remembered` (structured tool_call with no tools resent) /
  `inline` (the model imitates a call in message content — a `<tool_call>`
  blob or a private invoke envelope, e.g. DeepSeek's `<｜DSML｜ invoke …>`) /
  `forgotten` (accepted, plain text) / `rejected` (4xx on the
  tool_calls-carrying history with no `tools` array) / `error` (seed or
  control leg failed)
- **Source:** `tmem_test` (enabled by default; disable with `--no-tmem-test`;
  refresh an existing report with `--tmem-only`)

`inline` is the interesting middle verdict: the model demonstrably remembers
the tool exists (it names it, with arguments), but the endpoint gives it no
structured channel once `tools` is omitted — the definitions are remembered
by the *model*, not by the *API surface*.

## `STRICT`

**Capability:** Which optional request fields the endpoint refuses. A client
that adds one refused field loses the whole call. Reported as `strict_test` in
the JSON plus a `STRICT` row in the capabilities table and a
`## Request strictness` section in the Markdown report.

A control request with only `model` and `messages` must pass first; if it
fails, the round is an `error` with no verdict. Four requests follow, each the
control plus one deviation:

- `user`: a top-level `user` string
- `prompt_cache_key`: a top-level `prompt_cache_key` string
- `unknown_message_key`: an undocumented key (`x_strictness_probe`) inside the
  user message
- `temperature_0`: `temperature: 0`, sent even to endpoints for which the other
  rounds use 1

- **Unit:** one outcome per field, with the HTTP status and the error text
- **Range:** `accepted` / `refused` (a 4xx about the request, also when wrapped
  in HTTP 200) / `inconclusive` (5xx, transport, authentication, billing or
  routing failure)
- **Source:** `strict_test` (enabled by default; disable with
  `--no-strict-test`; refresh an existing report with `--strict-only`)

Informational, not pass/fail. `accepted` does not mean honoured: an endpoint
may drop the field silently. Only the chat completions surface is tested, and
not through `--script`, because a wrapper may rewrite the request.

## `TPUT`

**Capability:** How fast the endpoint generates output, in tokens per
second. A reply of a few hundred tokens is streamed with
`stream_options: {include_usage: true}`; the rate is the completion token
count the endpoint reports (`usage.completion_tokens`, which includes
reasoning tokens where there are any) divided by the time between the first
and the last token, so queueing and prompt processing do not dilute it.

- **Unit:** output tokens per second
- **Range:** 0 to ∞; informational, not pass/fail. `throughput_passed` is 1
  when a rate could be computed and 0 when the endpoint reported no token
  count, answered in a single token chunk, or answered with fewer than 64
  tokens.
- **Source:** `throughput_test` (enabled by default; disable with
  `--no-throughput-test`; refresh an existing report with `--throughput-only`)

## Provider pinning on aggregators

Not a capability, but a precondition for measuring one on an aggregator.
OpenRouter routes a single model id to a dozen upstream providers running
different inference software under different configuration, and the probe
has measured them disagreeing:

- On `deepseek/deepseek-v4.1-flash`, the OpenAI **Responses** surface is
  `TDEF: native` through Fireworks, Together, Parasail, DeepInfra, Novita
  and Phala — OpenRouter's own tool-search layer — while the same request
  through BaseTen is rate-limited upstream and returns no verdict at all.
- The **chat completions** surface rejects the tool-search tool in a
  different dialect per provider: `422 Field required` with a
  `tools.4.function.function` path (DeepInfra, pydantic), ``missing field
  `function` `` (Together, serde), `Input should be...` (Fireworks), and an
  opaque `invalid request error trace_id: ...` (Novita) that names nothing
  and can only be recorded as an error.
- Even the token counts differ: the same four tool schemas cost 4,856 input
  tokens through Fireworks, Together, Parasail and DeepInfra, and 4,800
  through Novita and Phala — different tokeniser configuration behind one
  model id.

So an unpinned aggregator report measures "whichever provider answered",
which is not a property of anything reproducible. `--provider <slug>` pins
routing to one upstream (`{"order": [slug], "allow_fallbacks": false}`) on
every request the probe makes, including the raw ones in `TDEF`, and files
the run under `reports/<server>/<model>/<provider>/`. `--list-providers`
prints the slugs OpenRouter will accept for a model.

Every report records both `provider` (asked for) and `observed_provider`
(who answered). A pin that did not hold is called out in the Markdown
header rather than left to be inferred, because it would otherwise make
every number in the report a measurement of a different server. An unpinned
report on a known multi-provider host says so in the same place.

One trap worth knowing: OpenRouter refuses a pin it cannot satisfy with
`404 No endpoints found for <model>` plus a `routing_funnel` — the same
status an unimplemented path returns. `TDEF` checks for that first, so a
broken pin is reported as an error rather than as "this surface is not
served here".
