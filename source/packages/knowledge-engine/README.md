# CROW engine adapter

**Engineering target, accepted 2026-11-09:** use native CROW interfaces;
retain adapters only for demonstrated integration or compatibility needs.
The engineering CLI now opens the **native 1.0.5 Wiki API directly** for normal
operations; it does not instantiate the product Engine or construct a product
request. The product Engine remains a separate integration using the same selected pin.
The transition and [update policy](../../docs/architecture/project-knowledge-system.md#сопровождение-и-обновления-native-crow)
require a checked corpus copy and preservation of existing data before changing
the writer. The selected library update does not change product authorization,
persistence, deletion, or model-provider identities and external-processing opt-ins.

**Product direction, also accepted 2026-11-09:** user/project memory and shared
game-development experience reuse native CROW inside the existing Cubica host.
Keep only justified integration seams; host authorization, model-call policy,
durable publication/recovery and deletion remain required responsibilities.
The shared update policy applies with separate product compatibility checks.
That architectural acceptance did not itself select a version; the subsequent
1.0.5 selection below still does not activate either scope.

This repository component uses **llmwiki2 1.0.5**, revision
`3333c71485bf271a89544090647a91abe25c70ca`. It retains native Wiki ingest,
raw persistence, CROW routing/matching/consolidation, merge/relate, select,
table helpers and diagnostics. It has no server, database, Git publisher or
provider credentials in product mode. The accepted boundary is documented in
[the CROW adaptation](../../docs/architecture/crow-knowledge-adaptation.md).

## Installation

Python >=3.11 is required. The checked lock targets CPython 3.12 on Linux x86_64;
other targets need a reviewed lock with matching wheel hashes. The source archive
URL, immutable Git revision and SHA256 are recorded in `upstream-lock.json`.
The archive was fetched independently from GitHub, rather than trusting a local
research installation's version string or `direct_url.json`.

From the repository root, create a task-local environment and install the hashed
build tools before the hashed runtime/test dependencies:

```sh
python3 -m venv .tmp/crow-engine-venv
.tmp/crow-engine-venv/bin/pip install -r packages/knowledge-engine/requirements-build.lock
.tmp/crow-engine-venv/bin/pip install --no-build-isolation -r packages/knowledge-engine/requirements.lock
python3 packages/knowledge-engine/scripts/generate_protocol.py
.tmp/crow-engine-venv/bin/pip install --no-deps --no-build-isolation ./packages/knowledge-engine
```

The lock includes upstream's declared dependencies. Product stdio and the
engineering CLI remain process-only entrypoints. The engineering browser
viewer explicitly starts the native web application within a local read-only
boundary. The installed wheel includes a generated copy of the canonical
schema and works outside the repository. Generate the copy after schema edits.

Upstream AGPL-3.0-or-later, Apache-2.0 and copyright notices are preserved under
`notices/`. These notices do **not** establish compatibility with Cubica's root
`UNLICENSED` designation or approve a deployment model. Production delivery and
activation remain gated on that review, permitted real data/model access and
functional acceptance with the selected models. The deterministic tests below
make no provider calls and prove integration behavior, not real model quality.

## Product protocol

Run the fixed executable with a sanitized environment:

```sh
PYTHONPATH=packages/knowledge-engine/src .tmp/crow-engine-venv/bin/python -B -m cubica_knowledge_engine.stdio
```

The [canonical JSON Schema](../../docs/architecture/schemas/product-knowledge/crow-engine.schema.json)
is the structural source of truth. Python validates with `jsonschema`; TypeScript
generates types and uses Ajv. The child handles **one operation**, with one JSON
object per line. Send a request with `version: 1`, `kind: "request"`, `id`, absolute
`bundle` staging directory, `space_id`, host `revision`, `operation` and `args`.
Operations are `ingest`, `ingest_file`, `select`, `search`, `read`, `patch`,
`forget`, `check`, `health`, and read-only `audit`. Product stdio rejects `ask`.
`search` lists, finds exact text, or ranks notes with CROW BM25 and Russian
stemming on one authorized snapshot. It pages locators, titles and file
revisions. `where` filters before ranking. The host rejects model callbacks
during search. Read an article by path and revision with the same host checks.

Every model call emits `kind: "model_call"`, a unique `id`, `request_id`,
`channel` (`llm`, `classifier` or optional `embedder`), native upstream `op`, and native request
`payload`. The host rechecks authorization and transmission policy on **each**
callback, including retries and fallback. Reply with the matching
`kind: "model_response"`, `id`, `ok: true` and the native provider `payload`, or
`ok: false` and a safe `error` code. The child never builds an environment-based
provider client. The pinned upstream clients are injected with a network-denying
transport and overridden HTTP seam, preserving native prompts and typed decisions.

Policy/auth denial, cancellation, unknown delivery outcomes, malformed classifier
responses and unknown exceptions terminate the operation. They are not upstream
`ModelError`, so they cannot trigger retry/fallback. Only an explicit
`classifier_unavailable` callback outcome plus request
`config.allow_classifier_fallback: true` enables native classifier-failure
fallback. Native low-confidence navigation and valid JSON repair may still call
the host again. Incomplete LLM responses (`finish_reason` other than `stop`) are
terminal before upstream's partial-reply path can keep them. Raw provider errors
and prompts are never printed to stderr or safe error results.

A successful result contains `operation`, `data` and the actual full `changes`
manifest. A failure has a safe code and exits nonzero. **Failure may leave partial
files in staging.** The host discards that entire copy; it must never publish
failed output. Before starting, the host supplies a complete isolated copy and
keeps it immutable except for this child. Symlinks, hard links, special files,
`.git` and traversal locators are rejected. This is a trusted library adapter,
not an operating-system sandbox for adversarial Python code.

`config.max_bundle_bytes` and `max_upload_bytes` are configurable operational
guards (defaults 256 MiB/25 MiB), not a permanent corpus quota. An exceeded guard
fails closed. The host also chooses process/message/time limits independently.

## Engineering CLI

The CLI is a thin native API entrypoint using `engineering.open_wiki`. It does not
create a corpus until `init` is requested, commit files, push, or discover API
keys implicitly. Native initialization is idempotent and preserves an
existing corpus. The intended engineering corpus root is `docs/knowledge/`;
creating and publishing that repository content belongs to the coordinating task.

```sh
cubica-knowledge --bundle docs/knowledge init
cubica-knowledge --bundle docs/knowledge check
cubica-knowledge --bundle docs/knowledge read index.md
cubica-knowledge --bundle docs/knowledge search 'Какие границы у CROW?'
cubica-knowledge --bundle docs/knowledge --config .tmp/approved-crow-provider.json ingest-file docs/architecture/crow-knowledge-adaptation.md --source-id architecture/crow-knowledge-adaptation.md --source-version reviewed-version
cubica-knowledge --bundle docs/knowledge --config .tmp/approved-crow-provider.json select 'Какие границы у CROW?'
cubica-knowledge --bundle docs/knowledge --config .tmp/approved-crow-provider.json ask 'Какие границы у CROW?'
```

The private config explicitly selects providers. Existing project settings can
be reused without copying their secrets: `llm.connection: "pks"` reads only
`PKS_KEY`, `PKS_BASE_URL`, `PKS_MODEL` from the process environment and requires
GLM-5.3-flash at the existing Coding Plan endpoint. It never loads `.env`.
For `llm.connection: "editor-zai"`, use `ZAI_API_KEY`,
`CUBICA_EDITOR_ZAI_ENDPOINT`, and optional `CUBICA_EDITOR_ZAI_MODEL` (defaults
to `glm-5.3-flash`). Coding Plan also requires the existing
`CUBICA_EDITOR_ZAI_ALLOW_CODING_ENDPOINT=1`. Billing endpoints are never replaced
automatically. The sidecar/AG-UI token is not used.

For the Luna Decisions engineering classifier, explicitly select the provider
while retaining the existing GLM writing connection:

```json
{
  "llm": { "connection": "pks" },
  "classifier": {
    "provider": "luna-decisions",
    "model": "gpt-6-luna",
    "api_key_env": "OpenAI_API_KEY"
  }
}
```

The operator may instead provision `api_key` in the private config with mode
0600; use either a literal key or `api_key_env`, not both. Environment lookup is
opt-in: `OpenAI_API_KEY` is the exact requested variable. An explicitly selected
`OPENAI_API_KEY` alias is supported, with `OpenAI_API_KEY` taking priority when
present. No `.env` file or ambient key is discovered automatically. Missing or
invalid credentials fail closed. Neither keys nor private config are sent to the
child/product protocol, corpus or model request body.

The adapter uses only `https://api.openai.com/v1/decisions` with `gpt-6-luna`;
custom hosts and other models are rejected. Following the
[official Decisions contract](https://developers.openai.com/api/docs/guides/decisions),
native CROW state becomes `input`, keyed questions become named array entries,
choice criteria become `choices`, and `noul` becomes a `predicate`. Complete
named answers map back to native choice probability dictionaries or `noul`
probabilities without changing CROW thresholds or decisions. A single request
accepts 1–400 questions; excess input is rejected before HTTP, without splitting
or truncation. Refusal, auth/rate errors, malformed/incomplete answers, timeout
and unknown outcomes are terminal, including when a fallback flag is present.
They never switch to JEV, Clef or GLM. Response size, redirect and timeout bounds
remain those of the existing transport. The engineering Wiki's classifier model
label reflects the configured model. JEV and Clef remain explicit rollback
options; this code does not change any deployed host selection or product grant.

For an explicitly reviewed **engineering-only** pass without a classifier, both
settings below opt into the existing native classifier-unavailable → LLM fallback:

```json
{
  "llm": { "connection": "pks" },
  "classifier": { "provider": "disabled" },
  "allow_classifier_fallback": true
}
```

`disabled` without literal `true` is rejected before model use. The flag alone
does not disable Jev/Clef or turn a missing configuration, rejected credentials,
rate limit, timeout, malformed response or unknown outcome into fallback. An
explicit keyless Jev gateway remains supported; an actual authentication denial
remains terminal. No classifier HTTP request is constructed in disabled mode.
The CLI forwards the flag to the injected provider seam; native routing,
merge and Researcher fallback remain unchanged. This private CLI choice
does not activate or configure a product host.

Example with the existing project Coding Plan and explicit Clef adapter:

```json
{
  "llm": { "connection": "pks" },
  "classifier": {
    "provider": "clef-flash",
    "account_id": "00000000000000000000000000000000",
    "api_key": "replace-with-cloudflare-token",
    "max_input_bytes": 16384
  },
  "max_response_bytes": 8388608
}
```

Protect the untracked config file. Clef uses a fixed Cloudflare endpoint and
model, stable batches of at most 64 questions that fit the byte ceiling,
bounded streamed responses, and no
redirects, retries or provider fallback. Every batch must validate before the
next send; any failed batch aborts the operation. Input over the conservative
16 KiB serialized byte ceiling is split into smaller question batches while
preserving the full state. If one question with that state still cannot fit,
the whole call is rejected before any send, without truncation.
`max_input_bytes` may tighten that guard; it is not a corpus-size limit.

Legacy explicit endpoint/key configs remain supported; without `llm.connection`
no environment-based provider is selected. No `latest` default is used:

```json
{
  "llm": {
    "base_url": "https://approved-gateway.example/v1",
    "model": "glm-5.3-flash",
    "api_key": "explicit-key"
  },
  "classifier": {
    "base_url": "https://api.typesafe.ai/v1",
    "model": "jev-1.13.0",
    "api_key": "explicit-key"
  }
}
```

`search QUESTION` uses CROW BM25 with Russian stemming. Omit the question
to list articles. Use `--mode literal` for an exact, case-sensitive match in
the Markdown body, and add `--include-sources` to include raw Markdown.
`--where '{"players":{"min":6}}'` filters the article fields before ranking.
`--limit` controls the page size (default eight, maximum 50). Continue with
the returned `--offset` on an unchanged working copy. Search ignores provider
configuration. Use a returned path and revision with `read --revision` to
open an exact working-copy file. For a known file or a repository-wide exact
scan, use a direct read or `git grep -F` on the authorized Git revision.

Manual `read`, exact `patch`, `check` and `health` work without a provider config.
`audit` uses the classifier but always `apply=False`. `ask` uses the complete
native Researcher, including table preparation/history/conflict hints; the
product path uses native select plus explicit read. Source versions should
identify the material actually read. Raw text hashes and retained uploaded bytes
also record dirty-file content; a commit SHA alone is insufficient for a dirty
source. Only explicitly approved non-secret engineering sources may be sent.

### Native Python API and configuration

Native `llm.reasoning` and `llm.extra_body` are passed to upstream `LLMConfig`.
For GLM-5.3-flash/max use `"reasoning": true` with
`"extra_body": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"}`;
these fields reach the actual model request. The direct TypeSafe classifier
uses base URL `https://api.typesafe.ai/v1`, model `jev-1.13.0` and the existing
`TYPESAFE_API_KEY` in a private configuration. The earlier gateway model name
`typesafe/jev-1.13` remains accepted for existing configurations. Keep
`allow_classifier_fallback: false` for a working JEV connection; a disabled
classifier is an explicit optional engineering profile, not the target setup.


Normal CLI operations (`init`, `ingest`, `ingest-file`, `search`, `select`, `read`, `ask`,
`patch`, `check`, `health`, read-only `audit`) have no product Engine dependency.
The Python entrypoint returns a native `Wiki` subclass; its documented single-
source ingest methods add exact originals and existing-forget fences. Routing,
synthesis, merge, relations, indexes and answer preparation remain upstream.
The JSON CLI output retains its old shape for callers; it is not a request to
product stdio. Normal native snapshots have no whole-corpus size ceiling;
path/symlink/hard-link checks and read-only change detection still apply.
Product staging budgets, including the explicit legacy `forget` path, remain
unchanged. No job, authorization service or Git publisher is created.

```python
from pathlib import Path
from llmw2.bundle.origin import Origin
from cubica_knowledge_engine.engineering import open_wiki, read, select
from cubica_knowledge_engine.providers import ExplicitProviders

# Initialize/copy this permitted corpus explicitly before opening it.
with open_wiki(Path(".tmp/reviewed-wiki-copy"),
               ExplicitProviders(Path(".tmp/approved-crow-provider.json"))) as wiki:
    result = wiki.ingest("Reviewed source text", title="Example",
                         origin=Origin("engineering", "local", "example", version="reviewed-1"))
    notes = select(wiki, "What does the example explain?")
    source = read(wiki, notes[0]["sources"][0]["resource"])
    answer = wiki.ask("What does the example explain?")
```

An optional `wiki` object in the private config accepts the pinned upstream
`WikiConfig` settings, for example `{"max_depth": 12, "crow": {"k": 8}}`.
Unknown settings and attempts to replace this profile's bundle, provider,
CROW mode, actor, embedder or merge-history boundary are rejected. A separate
top-level `select` object accepts `candidate_limit` (1–64, default 16) and
`passage_chars` (64–2400, default 600). `llm.read_chars` sets the context
guard. The upstream
1.0.5 defaults (10 top folders, depth 4, selection shortlist) govern
organization/shortlisting, never
an ACL or a limit on direct/continued reads of permitted files. Configure
layout depth/root limit explicitly when needed; known paths and the full
corpus stay readable. The existing ADR-025 corpus has one root and depth one.
A synthetic 12-root/depth-seven fixture proves index/tree/direct reads still
reach all notes beyond those defaults without enlarging the defaults; classifier
selection remains a nonexhaustive starting point, not permission to stop reading.

An approved top-level `embedder` profile specifies `base_url`, `model`
and an optional `api_key`. Fragment retrieval is the default with a configured
embedder. It embeds 3,000-character passages with 250
characters of overlap and ranks each article by its best matching passage.
Select still links to the original article and revision. The profile uses
CROW 1.0.5's native hybrid score and reuses vectors in a private SQLite cache
for matching inputs. Each select embeds the question and any missing fragments.
The engineering cache is under `${XDG_CACHE_HOME:-$HOME/.cache}/cubica/knowledge-fragments`.
Keep this location stable for all operations on the corpus. Clear the old
derived cache before relocating it. Forget resolves the same corpus cache
even without provider settings.
The cap remains 1,024 inputs and 4 MiB of text per operation. Set
`fragments: false` for the whole-article comparison.
For a local-only engineering selection, set `embedder.local_only: true`
and `embedder.base_url: "http://127.0.0.1:11434/v1"` with the admitted model.
This profile can use an embedder-only config file. CROW hybrid ranking
runs directly over the eligible corpus, with no classifier or navigation
callback for this select. Existing explicitly configured models remain
available to their separate commands.
On upgrades run the parity checks under
[LEGACY-0096](../../docs/architecture/project-knowledge-system.md#временные-доработки-crow).
Direct read and local search use the canonical files only.
Do not use inherited batch/file-mutation methods as an alternative ingestion
entrypoint: this preservation profile currently covers the documented
single-source `ingest` and `ingest_file` workflows.

`forget` is the sole lazy compatibility command that still opens the legacy
Engine. Its existing deterministic whole-note deletion is not equivalent to
native removal/purge. Normal opening creates no tombstone file or product
state; if a previous explicit forget left tombstones, only those origin keys
(and their sheet origins) are barred from replay. Independent sources remain
writable. The accepted Git/history/backup deletion rules still apply.

### Adapter inventory and writer transition

| Seam | Demonstrated need | Removal condition |
|---|---|---|
| Explicit provider/model clients | Existing GLM connection selection, terminal provider errors and opt-in classifier-unavailable fallback; Clef requires its own typed protocol/batching | Native configuration/API passes the same endpoint, failure/fallback and Clef full-state/batch fixtures without changing the approved providers |
| `native_files.PreservingStore` and exact-original attachment | Native 1.0.5 replaces generated metadata, shallow-merges fields and stores extracted text rather than the exact upload; existing preservation cases and native roundtrip retain nested metadata, stable source IDs and original versions | Native store passes those preservation/verification/original-byte regression cases |
| Guarded native merge | An existing note can exhaust the model input room; an incomplete replacement must not publish | Native context/full-target and completed-response cases pass without this guard |
| Explicit legacy `forget` | Existing CLI promises deterministic citing-note/original cleanup and replay prevention, which native file deletion does not provide | A narrow shared helper or native operation passes the same deterministic cleanup/replay cases; no automatic substitution of generative purge |

Switch the engineering writer only after stopping the old writer and validating
an isolated regular-file copy of the existing corpus. Keep that unchanged
snapshot together with its old runtime, private config and dependency locks.
Review all changed files and retain IDs, raw, exact originals, nested metadata
and history. Do not run old/new writers against one live corpus concurrently.
For a new, nonexistent rehearsal destination, the read-only rehearsal is:

```sh
cp -a docs/knowledge .tmp/native-transition-copy
cubica-knowledge --bundle .tmp/native-transition-copy check
cubica-knowledge --bundle .tmp/native-transition-copy read index.md
PYTHONPATH=packages/knowledge-engine/src .tmp/crow-engine-venv/bin/python -B -m pytest packages/knowledge-engine/tests/test_native_engineering.py -q
```

Keep a separate pre-switch corpus snapshot and copies of `upstream-lock.json`,
`requirements.lock` and `requirements-build.lock`, plus the matching old installed
runtime and private provider config. Do not commit private config. Before any
restore, save subsequent work (`git diff --binary -- docs/knowledge` plus any
untracked files) and review how it will be retained; the copy command is a
rehearsal, not permission to overwrite the working corpus.
The current implementation tests synthetic roundtrips and reads a byte-exact
copy; it does not write/migrate the repository corpus or call live models.

Rollback restores the matching data snapshot and old runtime/config/locks after
preserving/reconciling any subsequent work. Running an old executable against
newly mutated data is not rollback. No re-ingest/rebuild is automatic.
The [shared maintenance policy](../../docs/architecture/project-knowledge-system.md#сопровождение-и-обновления-native-crow)
and product-specific checks govern any dependency update; engineering success
never upgrades the product implicitly. The shared selected pin is 1.0.5;
product host acceptance and live activation remain separate.

### Selected update and provenance (2026-11-19)

[CROW v1.0.5](https://github.com/crow-hq/llm-wiki-v2/releases/tag/v1.0.5)
updates upstream MCP startup and tool metadata and changes the OpenRouter
default writer. Cubica supplies its own explicit provider clients, keeps
embeddings disabled, and uses the same native Wiki paths as 1.0.2. The Git
revision is `3333c71485bf271a89544090647a91abe25c70ca`. Its independently
downloaded GitHub source archive is 9,250,376 bytes, SHA256
`9990720fd1b995b533d51704b6f03fdfc1627182ac9ec51a2d5a1c6c37db74c6`.
The package requirement, hashed runtime lock, upstream lock and Engine version
guard select this release. The existing build-tool pins and dependency wheels
satisfy the unchanged upstream constraints. The preserved upstream NOTICE and
both license texts match the selected source byte for byte.

CROW 1.x changes native `select`/`ask` retrieval: BM25 finds candidates first;
with multiple matches, the classifier reranks the remaining hits while keeping
the first in place. One matching note needs no classifier request. With no
matches, native navigation may use the LLM. `select` remains a nonexhaustive
model-assisted operation; offline callers should use `search`. Existing
terminal provider errors still stop an actual classifier call, and explicit
fallback settings and provider identities are unchanged.

Verification uses only synthetic providers, an isolated locked CPython 3.12
environment and a byte-exact corpus copy. Direct-file fixtures cover two topic
notes, indexes/log, revision-bound rereads, lifecycle separate from verification,
and a subsequent native import preserving source and extension metadata and
exact primary bytes. No canonical corpus write, live model call, rebuild,
re-ingest, deployment or provider activation is part of this update. Keep the
pre-switch data snapshot with its matching old runtime/config/locks for rollback.
The selected source passes 138 package tests, `pip check` and protocol generation
`--check`; product TypeScript/PostgreSQL consumer checks are a separate gate.

### Direct Markdown authoring

An engineering agent may create or edit ordinary `type: Note` OKF Markdown
inside its allowed working copy. The next native `Wiki.search`/read sees the
files outside batch-import sessions; there is no registration or mandatory
classifier/apply pipeline. A completed investigation can update several topic
notes directly. Update the affected folder indexes (ordinary
`* [Title](note.md) - Description` entries), links and root `log.md`; `check` reports omitted index
entries. Preserve existing IDs, structured sources and unknown nested fields.
Keep input documents in `raw/` separate from authored notes. Send an unprocessed
source document through `ingest`/`ingest-file`, with stable Origin ID/version.

After a semantic direct edit, clear obsolete top-level and generated `verified`;
only add a new verification for the actual reviewed revision. If retaining
`generated`, record the actual writer/time without discarding its extensions,
and refresh an existing `generated.body_hash` with upstream
`body_hash(split_see_also(body)[0])` from `llmw2.bundle.store` and
`llmw2.bundle.tree`. The helper hashes the body excluding managed See-also.
A stale optional hash is a profile diagnostic; do not label agent-written text
as unchanged output of the previous writer. Re-read the whole changed set and
run `check` before ordinary review/publication. Coordinate direct edits with
native imports under the existing single-writer/revision boundaries.

Omitted lifecycle `status` means stable; `draft` and `deprecated` are separate
from trust metadata `verified`. Native search includes all those states and
unverified notes. This engineering profile preserves them without imposing a
new status filter or schema. A consumer needing only current notes must apply
its own existing policy. Rebuilding from raw can lose direct authored content;
back up the full working copy and use the reviewed rollback procedure.

### Engineering browser viewer

Run the viewer from the repository root with the installed package and an
engineering corpus the local operator is allowed to read.

```sh
cubica-knowledge-view --bundle docs/knowledge --port 8765
```

Open `http://127.0.0.1:8765/`. When the viewer runs on the development host,
forward its loopback port through your existing SSH access.

```sh
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 user@development-host
```

The native catalogue, note view and Brain graph show the current corpus.
The header searches note text with CROW BM25 and Russian stemming. Select a note to follow its
related notes, raw Markdown sources or archived versions. Use the engineering
CLI for indexes, the log and original binary attachments.

The process binds to IPv4 loopback and accepts same-origin browser reads.
The HTTP allowlist covers the installed UI assets, its startup diagnostics,
catalogue, graph, lexical search and native note reads. Model connections and
embeddings are disabled. The viewer checks filesystem metadata for symlinks,
hard links and special files before corpus requests and applies the
engineering removed-source and legacy tombstone rules. Keep the corpus in a
directory managed by trusted local writers. The checks and read occur
separately, so filesystem access by other local processes is governed by
host permissions. The engineering CLI retains its existing writer lock.

## Preservation, reads and forgetting

`revisions="merge"` is fixed. The full existing note body reaches the native merge;
an existing body that exhausts the configured context is rejected before merge.
The adapter does not claim semantic completeness for arbitrary model output.
Native semantic guards and a representative old/new fact test are retained.
Unknown top-level and nested generated/field/source extensions survive updates.
Application metadata comes from host fields, never model-assigned `fields`.
Changed bodies invalidate top-level and generated `verified`; new `body_hash`
uses the upstream body's hashing convention. Patching records its local creator.

Writes validate changed Markdown before success using canonical JSON Schema
profiles and semantic generated-body hashes and source links. `check` separates native
`problems` from Cubica `profile_problems`, scanning hidden Markdown too. The
compatible profile requires a nonempty string `type` and validates standard
metadata when present; valid external OKF may omit optional Cubica fields and
use unknown types. The stronger generated-note/raw profile applies only to this
adapter's own canon. Reading is not blocked by optional-profile diagnostics.
Index/log structure and link quality remain native diagnostics. Optional `verified`,
lifecycle, `stale_after`, and attested-computation metadata are preserved as data;
their semantics are deferred until a consumer requires them ([OKF compatibility rules,
§§4–5](../../docs/architecture/crow-okf-compatibility.md#4-минимальные-доработки)).

Raw copies and note source entries share a stable source ID derived from the
origin key. Native note-local source IDs remain unchanged in stored metadata.
Original uploaded bytes are kept at `raw/files/<sha256>/original.bin`, with
`original_files` immutable revision references and a latest `original_file`
pointer on the corresponding extracted raw. When native equal-text detection
reuses raw across a new binary version (for example CRLF versus LF), both exact
originals and their separate origin versions remain referenced; the raw's old
origin, note source IDs and note-generation metadata are preserved without a
model rerun. Sheet raw
retains all rows even when native summarization sees only the first twenty.

Text ingests retain their exact UTF-8 primary bytes through that same original
artifact mechanism. Native OKF parse/serialize may normalize terminal newlines;
`Raw.hash` remains the pre-serialization input-text hash and is structurally
validated, never overwritten or falsely compared with a normalized parsed body.
Read the original artifact for an exact primary copy, including dirty whitespace.

Select returns note content, identity, metadata, disputed flag and raw references.
Read supports **every safe bundle file**, including index/log/metadata, archives
and originals; the host must authorize history independently. Text returns
`encoding: "utf8"`, arbitrary bytes return `encoding: "base64"`. Offsets count
Unicode code points or base64 characters; concatenate slices before decoding
base64. Continuation requires the exact document revision, preventing mixed
versions. With a question, read also returns native `rows_for` output. The full
raw remains directly readable when a selected table excerpt is insufficient.

Forgetting is deliberately **conservative whole-note removal**: every synthesized
note citing that origin is deleted using native link/index/archive cleanup,
including unrelated facts merged into that note. This is not surgical removal
of individual facts. All current raw versions and unshared original bytes for
the origin are erased, and
`.llmw2/cubica-tombstones.json` records the origin key. Old ingests cannot revive
it. Folder descriptions and diagnostic log entries have no per-source provenance
and may quote erased facts. Forget therefore replaces **all current generated
folder labels with deterministic neutral labels**, preserves the folder hierarchy,
replaces descriptions with neutral text, clears the current diagnostic log,
and rebuilds native indexes without
a model. Surviving note IDs and source references remain stable; their paths and
document revisions may change. Native link maintenance remaps retained links;
links to erased notes/raw are removed with their display labels. Changed bodies
receive a current hash and lose obsolete verification. This is explicit structural
cleanup under the whole-citing-note rule, not arbitrary unstructured semantic
redaction. Physical erasure remains a separate delivery gate. Git
history remains separately controlled by the host. The host exposes/authorizes this explicit destructive policy, handles durable
source tombstones, historical Git reachability and undo/publication. The Python
adapter neither deletes Git history nor makes a physical-erasure claim for it.

A compatible foreign OKF corpus can be rehearsed by copying its regular files
into an isolated directory, comparing every byte/hash, and reading those files
with `OKFDocument` plus `check_profile` without constructing `Engine` or `Wiki`.
The synthetic copy test retains IDs, source/version references, known declared
authors, unknown nested metadata and exact original attachments. Missing history
is recorded as unavailable; copying does not invent raw versions or authenticate
an author's permissions. Product admission, homogeneous scope and provenance
checks remain separate requirements before a writer-mode switch.

A canonical legacy `knw_*` page uses lowercase `type: note`, `cubica_id` and
`source_refs`; it can pass broad OKF reading while failing the existing native
`cubica_note_metadata` schema (`type: Note`, `id`, structured `sources` and
`generated`). Its derived body is not evidence of the original source bytes,
source versions or author chain. Do not relabel it as native raw, invent source
IDs/authors, or interpret a mixed corpus as an admitted CROW bundle. Legacy
consumers retain their literal contract; this package adds no converter or
import command. The compatibility tests validate the fixture against the actual
legacy schema and prove that distinction without running CROW.

## Verification

From the repository root with the locked environment:

```sh
.tmp/crow-engine-venv/bin/python packages/knowledge-engine/scripts/generate_protocol.py --check
.tmp/crow-engine-venv/bin/python -m pytest packages/knowledge-engine/tests -q
```

Tests use native upstream steps and deterministic host callback responses. They
cover raw and original preservation, native merge/select/read, a table fact
beyond the first twenty rows, exact patch/revision conflicts, terminal callback
failures and permitted fallback, partial-write confinement, nested metadata,
safe generic reads, erased-source/navigation marker removal, nested neutral-folder
collision handling and retained/erased link maintenance, delayed
replay, traversal and symlink/hard-link rejection. They do not prove product
PostgreSQL/Git atomicity or independent history authorization; those are host
integration checks in `packages/product-context`.
