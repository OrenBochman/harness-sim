# Local lexicon importer

Use a human terminal for ingestion and lookup. The importer makes no model
calls or network requests. It reads members directly from each ZIP archive.
It writes derived files under the same private data directory.

## Start here

From the repository root with Python 3.11+ and uv, set up once.

```sh
uv venv --python 3.13
uv pip install -r requirements-lexicon.txt
mkdir -p data/ingest
```

Put one or more EPUBs directly in `data/ingest/`. Legacy spellings
`data/injest/` and `data/injesr/` also work. Use distinct book stems.
Run the following commands in your regular terminal.

```sh
.venv/bin/python lexicon.py layout
.venv/bin/python lexicon.py ingest
.venv/bin/python lexicon.py lookup "crane"
```

Layout is optional. It writes the 40 most common tag and class combinations
per chapter to `data/wiki/<stem>.layout.json`. Ingest prints counts only.
Books are numbered in sorted filename order within each folder, starting
with the canonical folder. A failed book returns a nonzero batch status
after the remaining books have been tried. Check counts and inspect a
few entries locally before trusting coverage. Lookup displays book text.

## Incremental runs and statistics

```sh
.venv/bin/python lexicon.py stats
.venv/bin/python lexicon.py ingest --dry-run
.venv/bin/python lexicon.py ingest
.venv/bin/python lexicon.py ingest --book 2 --dry-run
.venv/bin/python lexicon.py ingest --book 2
.venv/bin/python lexicon.py ingest --force
```

`stats` reads every current Parquet under the wiki, including retained editions
whose EPUBs are no longer in the inbox. It identifies sources by directory
hash prefix. Ingest totals cover the selected inbox only, counting identical
source hashes once. Book numbers are 1-based and change with filename order.
Use a dry run before selecting a book. The dry run reports existing files
without writing or estimating future sizes.

* Entries count rows, including separate senses. Headwords count unique
  normalized lookup keys across the selection, including only one occurrence
  of a term shared by several dictionaries.
* Words are Unicode letter or number sequences in the current definition,
  with internal apostrophes and hyphens retained. Each row counts separately.
  Headword fields, Markdown and preserved originals are excluded.
* Size counts compressed Parquet bytes only. One MiB is 1,048,576 bytes.

The first normal run verifies existing unversioned exports against a fresh
parse. On a match, `adopt` writes only a local `ingest.json` manifest.
Later runs compare file checksums, the sidecar configuration and the shared
and per-parser versions in `ingestion_state.py`. Increase the relevant version
when changing extraction behavior. A missing artifact or version change
triggers a rebuild. Modified exports are protected and cause a nonzero exit.
Back up edits before using `--book N` or `--force`. Both explicitly allow
replacement, for one book or the entire inbox respectively. Modified EPUB
bytes still produce a new directory. Older editions are retained.

## Adapt one book

The importer recognizes entry containers with common class names,
definition lists and paragraphs starting with a marked headword.
For other formats, place a JSON sidecar alongside the EPUB, for example
`data/ingest/sample.json` for `sample.epub`.

```json
{
  "chapters": "^OPS/terms/",
  "entry": "div.record",
  "headword": "span.term",
  "definition": "p.sense"
}
```

The optional chapters regular expression selects ZIP paths in the spine.
The three selectors are CSS. Entry selects a container per sense or article.
Headword and definition are relative to that container. For bold words
followed by text in the same paragraph, use the following profile.

```json
{"entry":"p:has(> b:first-child)", "headword":"b"}
```

When definition is omitted the importer tries known definition classes,
then uses remaining text after removing the headword. Definitions are plain
text. Adjacent dd elements under a dt become one multiline definition.
Do not select overlapping containers. Entries spanning several chapters,
unmarked free text, scanned pages and DRM need other adapters. Zero matches
fail the book. Partial matches are possible. ZIP members read are limited
to 32 MiB each and 512 MiB combined. One book's rows are buffered at a time.

## Federation

Each distinct EPUB gets `data/wiki/<sha256>/`. Matching exports are skipped by default. Changed editions create independent sources. Removing
an input leaves its derived files in place. Delete obsolete sources manually
in a human terminal. The source contains the following files.

* `entries.parquet` contains headword, definition, Unicode-normalized
  casefolded lookup key, source filename, SHA-256, spine member, anchor,
  ordinal and page ID. IDs use source hash and ordinal, so changing selectors
  may change which entry an ID references.
* `front.md` and `back.md` contain prose before and after the recognized
  entries. `between.md` keeps interleaved material. Images and link targets
  are omitted. Text and headings are converted to Markdown.

Lookup queries every source by key and returns a JSON array of wiki pages
with title, story, journal and provenance. Multiple senses and dictionaries
remain separate. This is local federation. Network synchronization, editing
history and a running Federated Wiki server are outside this MVP.

## Privacy boundary

Git ignores data, EPUBs and Parquet. Agent instructions, editor exclusions
and index ignore files are additional safeguards. The trusted project Codex
profile denies access to data from the workspace root. Start a fresh session
at the repository root for it to take effect. Other configurations, tools and
already running sessions may ignore the project profile.

For an independent filesystem mask on Linux, start each agent through
Bubblewrap from the repository root, before opening any private files.

```sh
scripts/private-agent codex
# or pass another foreground agent command
```

The wrapper mounts an empty read-only directory over data for the process
and its children. It requires bwrap and fails closed if mounting fails.
It cannot constrain a separate editor, remote indexer, external MCP service
or existing process. Do not attach private files to an agent or give it an
external service with access to those files. For untrusted tools use an
isolated account or machine with no access to the collection.

Run tests with `.venv/bin/python -m unittest discover -s tests -t . -q`. Tests create artificial
books in temporary directories and never need the live inbox.

## Linked paragraph indexes

For an EPUB with a continuous list of paragraph links, alphabet dividers
and bold headings spanning multiple files, run the following in a private
human terminal. This command processes only the first EPUB in sorted filename
order in the first populated inbox. Check that order before adding more books.

```sh
.venv/bin/python lexicon.py ingest --first-linked
```

For a stable choice across batch imports, put `{"adapter":"linked-index"}`
in a sidecar with the same stem as the book, then run the normal ingest
command. The explicit first-book flag overrides any sidecar for that run.

The adapter uses the longest run of forward links with one linked label
per paragraph, in nondecreasing reading order. It expects a separate
navigation link to the back matter after the index and before the body.
Use only on layouts matching these assumptions. The label becomes the
headword. Each target starts a definition extending to the next distinct
target, even across files. Empty anchors and single uppercase Latin
dividers are skipped. Consecutive bold lines at the start form the heading.
Later bold subsections stay in the definition. The full linked index also
remains in the front matter.

Distinct labels with the same destination each receive a row and share
the definition. Review rows marked `shared_target` and those with
`heading_lines > 1` locally. These are heuristics. Shared targets may
represent aliases or inaccurate links. The adapter buffers the spine
in memory, never extracts ZIP files and does not contact any service.

## Automatic batch detection

Use `.venv/bin/python lexicon.py ingest` for a mixed inbox. This takes a
snapshot of the input paths at startup. Keep filenames stable until the
run finishes. Each book is classified independently, so renaming a book
or adding another file cannot select a different parser for that layout.
The older `--first-linked` flag forces the linked parser on the first file
only. A nonempty JSON sidecar takes precedence in normal batch mode.

Besides semantic entries and linked indexes, detection looks for repeated
alphabetical structures across a book. These include headings followed by
paragraphs, styled inline terms, colon-ended labels paired with definition
blocks, and separate title and body divisions in individual chapters.
Detection buffers the spine in memory. It uses repetition and approximate
alphabetic order as evidence. Sparse sections, unsorted books, tables and
nested entries can require a custom profile.

Automatic runs print the detected layout and incomplete candidate count.
Review incomplete candidates in the corresponding local source's
`review.md`. These candidates are excluded from Parquet. A book with too
few complete matches fails before existing files are replaced. A count of
zero incomplete candidates does not guarantee that every term was detected.
Review a sample locally, particularly multi-paragraph definitions and terms
that include qualifiers. Nothing from the inbox should be pasted into chat.

## Linked-index text repair

Lookup and default exports use only the cleaned `definition`. For an audit,
`ingest --keep-original` retains `definition_original` when supplied by
cleanup or definition overrides. The next default ingest drops it again.
The parser examines spaces before collapsing whitespace, checks candidate
spellings against a small built-in list and available local US/UK word lists
in /usr/share/dict, and joins likely lowercase continuations of long lines.
The available word lists can affect which corrections are applied.
This is a heuristic. Check the original column for ambiguous spellings
and paragraph boundaries. Headwords and source files stay unchanged.

## Plain text with page markers

The automatic `paged-text` fallback looks for short labels separated
from definitions by two or more literal spaces. It checks the sequence
of initials and requires multiple page headers to match labels on the
corresponding pages. It runs only after the other automatic detectors
decline the book. No sidecar is necessary.

The detector assumes Latin initials and a mostly alphabetical body.
Acronyms, longer phrases and out-of-order entries can be missed. The
first accepted label starts the body. The page marker following the final
accepted label starts back matter. Candidate boundaries outside the
alphabetical run but inside the body stay in the preceding definition and
are copied to `review.md` for local inspection. Review counts for this
adapter indicate uncertain boundaries, not blank definitions.


## Private corrections

Beside the affected entries.parquet, create `corrections.json` in that
source's directory under data/wiki. This file belongs to you. The importer
never replaces it. Example with invented mistakes:

```json
{
  "definition": {"spe ling": "spelling", "spel s": "spells"},
  "headword": {"Spel ing": "Spelling"}
}
```

Both fields are optional. Rules are case-sensitive literal phrases bounded
by non-word characters. Longest matches win. Replacements run once after
automatic cleanup. Headword changes also update the lookup key. Use
`ingest --dry-run` then `ingest` to apply. Removing a rule reverses it on the
next import from the original EPUB. Keep that EPUB in the inbox. A changed
edition has a separate corrections file. Do not edit generated files directly.

## One chapter per linked term

The toc-chapters detector looks for at least twelve table-of-contents links
whose labels match the linked first nonempty paragraph of each subsequent
chapter, in order. It takes the remaining nonempty paragraphs as the
definition. This exact sequence check takes precedence over generic styling
on the contents page. Non-paragraph material inside entries is outside
this adapter's scope.

## Optional reference candidates

Run `.venv/bin/python lexicon.py references` after importing or correcting
books. This builds a separate local `data/wiki/references.parquet` from
the current definitions across all stored sources. Rerunning replaces the
candidate file. It does not alter entries or fetch external sources.

English See and See also phrases are matched to whole normalized headwords
across books, excluding the originating page. Each result retains the source
page ID, character offsets (end exclusive), phrase, candidate IDs and status.
Unique means one matching page, not a verified link. Simple parenthesized
author-year and numeric bracket citations are flagged as unverified.
Expect false positives, missed formats and unresolved lists of terms.

## Autonomous parser trial

Use a human terminal in the Linux project root. This optional experiment
requires Bubblewrap, the local virtual environment, Ollama with
`qwen2.5-coder:7b`, and an existing Parquet reference for the selected EPUB.
Confirm the current book number before running. Use a new private output
directory each time.

```sh
.venv/bin/python parser_trial.py --book 14 --output data/trials/run-01
```

The harness sends anonymized structural statistics to local Ollama, then
the previous submission and aggregate test results on each retry. Each
request is stateless with seed 42, temperature 0.2 and a 900-token generation
limit. It stops at five attempts or an exact ordered match of chapter
indices, headwords and complete definitions. This tests agreement with the
existing extraction. It cannot establish the correctness of that reference.

A disposable offline worker receives the chapter HTML and generated code.
It has no project mount or reference answers. Treat submissions as untrusted
and never run saved code directly. The runner logs diagnostics, candidate
source and scores to the requested directory. It never installs a parser,
updates Parquet, trains model weights or sends a source excerpt to Ollama.
A completed trial can have zero successful submissions. Inspect the
`passed` field in scores.jsonl.

### Bandit exploration

```sh
.venv/bin/python parser_trial.py --bandit --book 14 --output data/trials/bandit-01
```

This mode gives Qwen up to 16 attempts, stopping on exact agreement.
The first four start independent code histories. Qwen sees its earlier
strategy comments and is asked to invent a different approach each time.
The four histories are bandit arms. They may converge or repeat ideas.
UCB1 selects the next arm by mean reward plus
`sqrt(2 * log(total attempts) / arm attempts)`. Each retry gets that arm's
best code (latest wins ties), strategy comments and aggregate scores.
This is a heuristic because the strategies can change as they learn.

Each match count is scaled by `2 / (returned + expected)` to penalize
extra and missing rows. The weights are 15% for distinct correct headwords,
25% for correct page and headword pairs and 55% for exact triples.
A perfect ordered result earns 1. Errors earn zero. Latency and tokens are
recorded separately. Seeds start at 42 and increase each attempt.
Temperature starts at 0.85, then uses 0.9 for zero-score histories or
0.45 once the arm has earned partial credit. Logs include prompts, parent
attempts, scores and code hashes ignoring blank and comment-only lines.

### Shared SIM experiment

```sh
.venv/bin/python sim_trial.py --book 14 --output data/trials/sim-01 \
  --baseline data/trials/bandit-01/initial.txt
.venv/bin/python compare_sim.py data/trials/sim-01 data/trials/bandit-01
```

The optional baseline checks for the same task and anonymous diagnostics.
Install both Ollama models first. Qwen 2.5 Coder 7B runs for 160 attempts,
then Gemma 4 E4B runs for 160 with Qwen's memory. Use --attempts to set
the budget per model. The script intentionally continues after success.
Each model starts fresh UCB1 statistics over four policies (explore,
refine, repair and compress). History and duplicate detection span both
models. The second model has an information advantage. This tests
sequential transfer, not a controlled model ranking.

This SIM-style memory stores code, short model hypotheses and measured
outcomes locally. Retrieval includes at most five distinct summaries
and one program up to 1,500 characters. Explore omits the program.
Each call has a 4,096-token context and a 560-token generation cap.
No agent edits prompts in flight. No model weights change.

Partial credit uses 15% each for page/headword precision and recall,
30% for multiset word F1 keyed by page and headword, and 35% for exact
entry F1. A complete ordered match starts at 1. Repeating a failed
program (same Python AST) costs 0.08. A short-code preference inspired
by minimum description length costs 0.04 times B/(B+300), where B is
the compressed UTF-8 source size in bytes. This is a proxy, not formal
MDL. Scores floor at zero. A perfect result always outranks partial ones.
Logs also retain the earlier reward for comparison. Test feedback is
in-sample and does not establish generalization to another EPUB.

Use a fresh private output directory. The complete marker appears only
after both runs. Prompts and source are untrusted text. Do not execute
them outside the isolated worker. Only aggregate statistics go to stdout
from the comparison script.

### Prioritize Book 14 conversion

Run `./experiment meta --resume --handoff --refactor-14` from the project root.
An active study finishes its current attempt first. Conversion runs before normal
adaptive edits and outside the repair score history and attempt budget. Gemma 4
goes first when configured. Each model gets up to two requests. Passing helpers
carry forward within this phase. A failed integration resets the proposed helpers.
The driver owns grouping and duplicate state. The existing normalize helper is fixed.

Watch `tail -f experiments/runs/meta-latest/run.log`. The study records conversion
attempts, generated drafts, per-helper rejection reasons and authors in
`refactor-14.jsonl`. After four failed proposals for headword or accept_entry
(two for a single-model study), the harness tries a fixed translation for that
helper. It must pass the same probes and is credited as "harness fallback".
On exact ordered agreement with the pinned reference
and synthetic checks, it saves `refactor-14.json` alongside the original winner.
The file includes the six helpers, authors and five reusable SIM cards. Adaptive
resumes reload verified cards. They do not count as repair gains.

After verification, run `./experiment mutate --books 10,14` for a new comparison.
Existing mutation runs keep their pinned programs on resume. A new plan falls back
to the original if the verified conversion is absent or its source no longer matches.

### Testing surviving mutations and estimating repair value

Run these commands at the repo root. The test generator uses the latest completed
mutation plan and isolated workers. It only asks Ollama for bounded JSON arrays
of synthetic HTML. It does not open books or promote parsers.

```sh
./experiment testgen --model qwen3.5:4b --attempts 12
./experiment testgen --replay
./experiment hurdle
./experiment meta --resume --handoff --refactor-14 --hurdle shadow
```

Each testgen invocation adds a budget to the same plan. The identical-duplicate
seed runs once when its target survives. Use `--attempts 0` for just that case.
Inspect `experiments/runs/mutations/latest/testgen.jsonl`. The ledger contains
fixtures, output hashes, model, intervention, diagnostic outcome and costs.
Replay compares saved hashes on pinned programs. For Book 14 the matching
original replay supplies expected behavior. A mismatch can implicate the
winner, the mutant or both. Other books without an oracle only provide
characterization tests. Useful Book 14 fixtures from the same study and replay
are checked again by `--refactor-14`. A failed duplicate check targets just
accept_entry first. Promotion still requires an exact full reference match.
Prior mutation plans keep their original parser snapshots.

The scheduler uses a one-step Bernoulli knowledge gradient. A family is a book
and helper. Beta(1,1) rates describe the chance of finding a distinguishing case
or replay discrepancy. Rank by expected increase in the best next family's
posterior mean per estimated second. Ties prefer less-tested mutants then
higher expected yield per second. The seed is excluded from rate estimates.
This is a proxy for future diagnostic yield. It does not measure downstream
repair success. See [Frazier, Powell and Dayanik (2008)](https://optimallearning.princeton.edu/Papers/Frazier%20Powell%20-%20Knowledge%20gradient%20policy.pdf).

Three separate fields appear in new records.

- `engineering_gain` is retained quality improvement. Test and mutation probes
  leave it at zero. Adaptive edits also store signed `candidate_delta` when scored.
- `diagnostic_gain` in testgen is binary evidence, with repeat discoveries on the
  same input against the same winner suppressed for winner discrepancies.
  In mutation results it estimates how much better an updated helper choice
  would be at moving a metric, against the prior choice under the same updated
  probabilities. It averages precision, recall, definition F1 and exact F1.
  These measures have different units. Null indicates no measurement.
- `cost` records wall seconds, worker executions and reported prompt and generated
  tokens. Ollama can omit tokens consumed by interrupted requests. Ordinary
  repair execution counts include setup and transfer calls during the turn.

Adaptive rows in `experiments/runs/meta-latest/scores.jsonl` include a pre-edit
`hurdle` forecast. Read `./experiment hurdle` for chronological Brier scores after
100 warmup turns, compared with growing pooled frequencies. Lower is better.
Early exits train P(scored) and cost only in this model. Full evaluations also
train conditional gain, tie and loss rates and separate mean magnitudes.
Expected retained gain is q times p_gain times mean_gain. The signed conditional
value subtracts p_loss times mean_loss from p_gain times mean_gain. The model
smooths helper, symptom, model and mutation strategy estimates toward broader
groups using eight pseudo-observations. Its pessimistic rate uses the empirical
10th percentile of 128 probability draws with fixed mean magnitude and cost.
This is approximate shrinkage, not a full joint Bayesian fit.

Shadow mode records forecasts. The optional `--hurdle route` persists on resume
and randomizes eligible helper choices equally between route and control.
First visits, explicit random exploration and split hypotheses stay in shadow.
Routing compares symptom-compatible helpers before selecting a new model or
mutation arm, conditioning on the current model when its block is locked.
Both modes omit unscored AST targets, including during historical replay.

### Constrained DDPP comparison

```sh
./experiment meta --resume --handoff --parser-tokens constrained --hurdle shadow
```

This hands off after the active attempt and preserves the configured models,
cooperation and rewind budget. Subsequent resumes keep the comparison enabled.
Use `--parser-tokens trial` to return to the original four-arm schedule.

Each model draws a shuffled block of seven assignments. Draft, spin, multi-spin
and fuzz are the controls. The three constrained variants use the corresponding
token weights, including cross-book peers for multi-spin. Schedule counters
are rebuilt by replaying only the matching experiment version. The arms share
the study's incumbents and memory. They see different attempts, so interpret
results as an online comparison with spillover between arms.

The constrained selector shortlists up to four distinct token edits with a
greedy DPP anchored on the incumbent. It runs the helper contract in an isolated
worker for each shortlisted edit. Normalization also has to preserve punctuation
and collapse embedded line breaks. Among passing candidates the DPP weight
includes the observed probability of reaching full evaluation after a contract
pass, by helper and token category with a Beta(2,2) prior. These counts use
historical changed proposals from all strategies. This estimate is separate
from the full repair hurdle model. When no alternative passes, the original
draft goes through ordinary validation and duplicate handling. Configured
rewinds can still generate extra tokens. Fresh constrained rewinds must also
pass the contract. The ordinary sample boundary checks, reference evaluation
and winner criteria are unchanged.

Refresh the viewer and select **DDPP trial**. The comparison uses only scores
tagged `token_trial.comparison = constrained-v1`. The first table includes all
assignments, even truncations and fallbacks. The second subtracts the concurrent
control for each strategy. Compare gain per hour alongside scored rate, token
use and worker costs. Synthetic probes take CPU time and no model tokens.

### Boundary-aware DDPP and multi-objective selection

```sh
./experiment meta --resume --handoff --parser-tokens boundary --hurdle shadow
```

The boundary trial shuffles 13 assignments per model. Each block contains draft
and four versions of spin, multi-spin and fuzz. The original and constrained
versions remain controls. Boundary adds sample checks. Pareto adds multi-objective
selection to the same checks. The two earlier trial schedules keep their own
counters. Resuming without flags preserves this selection. The arms share
incumbents and learning history, so comparisons are between concurrent strategies
on different attempts, not paired counterfactuals on identical drafts.

Boundary and Pareto run the existing sample evaluator on up to four shortlisted
alternatives after synthetic contract checks. The same guard applies to fresh
rewinds. Each candidate is compared against the same incumbent on the first,
middle and last entry pages and one negative page when available. Existing
loss-of-exact, headword, edge and empty-sample checks still apply. Cache hits
reuse a sample only within one attempt for the same assembled AST. If no
alternative passes, the draft follows the normal validation path. No candidate
can be promoted on sample results alone.

The online value model learns signed changes in exact pairs divided by reference
size, headword recall, definition token F1 and headword precision. It groups
outcomes by helper and direction of change on each sample metric. Full-book
means are smoothed with two observations at the proposed sample delta. A
Beta(1,1) model estimates the risk of any component falling. Only measured
sample and book pairs from this trial train these forecasts, including losses.
The Pareto strategy discards dominated predictions, preferring exact recovery,
lower risk, recall, definition F1 and precision in that order. Remaining ties
use the constrained DPP. Scalar promotion and the full pass test stay identical
across arms. A Pareto gain and a scalar win can therefore differ.

Select **DDPP trial** on the dashboard. Latest trial follows the newest tagged
assignment. The dropdown keeps the prior seven-arm comparison available. The
difference table shows each incremental change within the same family. Sample
rejects count discarded alternatives and rewinds, while win and cost statistics
cover all assigned attempts. Precision-only wins require the other three
components to remain unchanged. The new per-attempt evidence is stored under
`token_trial.boundary_checks` and `token_trial.objectives` in `scores.jsonl`.

### Focused repairs

```sh
./experiment meta --resume --handoff --solve 15 --plan-requests 2 --test-alpha 0.2
```

The handoff waits for the active attempt. Focused mode suspends the DDPP
schedules. The first six visits favor the requested book unless already solved.
The solver then visits remaining unsolved books, prioritizing those not seen
recently and grouping up to four attempts to limit preparation cost. When all
available books pass it exits. Resume preserves this mode. To go back to the
previous trial, use `./experiment meta --resume --handoff --solve 0`.
Whole-parser candidates cannot be used as modular edit bases. The earlier
helper experiment retains its original bases, and full passes remain winners.

On the first visit the local harness measures tag paths and their alignment
with expected keys and tries common structural templates on sample pages.
It scores the most promising template on the full reference. No model calls
are needed for an exact template solution. Full-book acceptance compares
complete pass, exact pairs, recall, definition F1 and precision in order.
Only exact ordered agreement counts as solved.

The planner makes up to five optional requests, two by default, before
returning a short plan. Tools include a weighted hypothesis sampler, structural
trees, CSS, issue charts, code, previous attempts, peer code by book number,
tests and reports. CSS probes accept tag names, child, descendant and sibling
combinators and simple positional selectors. Local agents receive anonymous
shape and alignment summaries. Book text and reference rows stay out of prompts.
Agent code executes only in the isolated worker.

The specialist roles share one loaded model per turn. The scheduler groups
model calls and favors retained exact gains per second with a small prior.
The fast and deep coding roles have 640 and 1100 output tokens respectively.
The test role uses an abridged unit-testing-pattern-catalog brief. Tests are
small synthetic HTML and expected-row fixtures keyed by book, issue and leaf.
With probability test-alpha, commission an independent second fixture. Compare
both against the incumbent and candidate. Prefer witnesses that fail before
and pass after. These tests are fallible diagnostic evidence and cannot promote
a candidate. The reviewer can refine a branch, open a child issue, or request
missing evidence. The harness role dispatches existing tools. Unavailable
capabilities remain open for engineering work. A delivery receipt does not
prove the complaint was resolved.

The dashboard's Investigations panel shows active and favorite leaves. Their
sampling weights are proportional to (gains + 1) / (tries + 2) among open
leaves. They estimate relative repair yield, not causal probabilities. Harness
counts refer to evidence delivery. The global trial chart remains available.
The score ledger restores the session. Inspect these files under
`experiments/runs/meta-latest/`:

- `issues/B15.md` and `issues/Harness.md` contain the Mermaid charts.
- `issues/index.json` contains the active branch and issue records.
- `sim.jsonl` contains investigation cards with code, requests, plans, tests,
  reports and chart state. The score row's solve field points to the code.
- `run.log` shows role changes and retained exact gains.

Assess the mode by new passes, retained pairs per hour, time spent per role
and how frequently tests distinguish competing implementations. Repeated
unproductive branches should trigger a review of the structural evidence.

### Planner skills and resource accounting

```sh
./experiment meta --resume --handoff --solve 15 --plan-requests 3 --evidence-budget 1200
```

The running process keeps its loaded Python modules until handoff. Resume
preserves prior visits, so Book 15 may already have used its priority turns.
The planner can request a short Markdown guide by choosing `skill` and one of
the names below, or use a known action directly. Guide reads count toward
the request limit. The harness executes allowlisted actions locally.

| Guide in skills/ | Example action and argument |
|---|---|
| planning | `boundaries` with `last` to inspect a saved witness |
| sim_search | `sim_search` with `issue=coverage leaf=H2 help=coder` |
| fishbone | `sample` with `H2` to restrict the draw to that branch |
| test_query | `test_query` with `B15/coverage/H2 #123` for fixtures and results |

The Pólya brief uses anonymous trees, tag counts, alignment and first,
middle and last entry paths. A path means text equality with a label on
the reference page. Multiple matches make the location ambiguous. The
endpoint subtask alternates when both ends fail. It distinguishes missing
keys, wrong definitions and misplaced exact entries. Endpoint witnesses
survive rejected changes. Only the full ordered reference can certify a solve.

SIM search reconstructs cards from the current study's committed scores,
including earlier trial reviews. A blank search favors the current book and
branch. The digest selects up to three distinct excerpts with attempt IDs,
using BM25, branch affinity, measured improvement, success and recency.
Model identity defines me and others. A coder success means a retained
repair or a historical gain or pass. Harness success means evidence delivery.
Test code is a declarative synthetic fixture with expected rows. Use
`code` with its attempt ID to retrieve the parser. Test and code replies
are bounded excerpts. Sampling or reading a leaf never increments its
counts. Only the harness records the outcome of a real attempt.

Optional requests share a per-turn allowance. Each returned three UTF-8
bytes cost one unit rounded up, plus 10 per call or 40 for CSS. These are
heuristic prices. A zero budget disables optional evidence. The planner
can drop evidence IDs like `E1 E2` before its next call. Dropping saves
future context and never refunds spent units. The harness packs newer
replies first, omits guides from coder evidence, and reserves room for the
incumbent and output. The base task and automatic probes are outside this
allowance. Ollama input and output counters cover all roles separately.

The dashboard shows the endpoint results, requests, cost and retained exact
pairs per 1,000 input tokens. A no-model turn has undefined efficiency.
The score ledger records each request, role, duration, cost, retained IDs
and turn outcome for later policy analysis. Efficiency is diagnostic and
does not change parser acceptance or imply a causal benefit from a request.

### Recovery and rollback

```sh
./experiment meta --resume --handoff --solve 15 --replay-rejected --plan-requests 2 --evidence-budget 1200
```

Replay groups recoverable, unique proposals by book. It uses the isolated
worker and full references with zero generation calls. Repeat the flag
after interruption. Committed replay IDs are skipped. Replay can improve
the incumbent but cannot assign new trials to an unrelated hypothesis.
For offline smoke checks, run `.venv/bin/python recovery.py` against a
synthetic fixture. Read `issues/synthetic-replay.json` for per-source status.

Planning automatically includes the planning SKILL.md and one contextual
guide. On truncation or invalid syntax the coder gets one replacement
attempt. Rejected, duplicate and crashing proposals roll back tentative
branch changes and count against the harness. A valid zero-gain evaluation
counts as a dictionary trial. More than half of the open leaves must have
a measured trial before ordinary branch expansion. Seed hypotheses and
structural template initialization are separate. The dashboard reports
coverage and deferred proposals. This is a coverage gate, not a fitted
Moran process. The funnel counts coder proposals in the dashboard window
and lists replays separately. Plan fallback can still generate a candidate.

### Runtime recovery and global implementation fishbone

```sh
./experiment meta --resume --handoff --solve 15 --replay-typeerrors --plan-requests 2 --evidence-budget 1200
```

The historical study uses a frozen set of 27 generated programs. Regenerate
the synthetic report with `.venv/bin/python -B replay_typeerrors.py` from
that checkout if needed. This requires the original numbered code files.
The standalone regression command runs on invented markup only. Each
baseline must reproduce the expected exception class and defect family.
The report is saved under `issues/typeerror-regressions.json`. Repeat the
handoff flag after interruption to skip already committed replay IDs.

The focused worker sends an allowlisted error class, operation category and
candidate line. Exception messages and book text stay outside the diagnostic.
The harness infers function and defect from generated code. Every unique
proposal must run on synthetic markup before full scoring. The harness permits
two patch attempts, including at most one model call for a unique text edit.
A patch must pass normalization, duplicate checks and execution again.
Specialist calls can consume Ollama tokens during TypeError replay.
Empty output can satisfy the row contract. It does not certify extraction.
Only full reference scoring can change the incumbent.

Under Investigations select Harness and then Implementation. Each branch
aggregates a defect family across books. Gains here mean a repaired turn
reached reference scoring. Synthetic regressions have a separate chart.
The repair table groups by the first defect per turn and distinguishes
successful execution, nonempty rows, retention and exact gains.
On a failed attempt dictionary updates roll back. Recovery logs and the
before-repair program remain available. Committed scores rebuild the
global chart on resume.

### Fishbone reminders and AST specialist

```sh
./experiment meta --resume --handoff --solve 15 --replay-ast --plan-requests 2 --evidence-budget 1200
```

The original study has nine saved specialist selections. Repeat the flag
after an interruption to score only outstanding IDs. The comparison uses
the same original programs as the earlier text-edit failures. The new
specialist chooses among bounded, tested transformations. A "finish"
choice adds a generic traversal to an incomplete extractor. It may bypass
the intended approach. Compare full-reference scores before drawing any
conclusions from fixture output. The original text repairs used several
models. The saved selections used qwen3.5:9b. This is a paired case study
on selected failures, not an estimate of average treatment effect.

The standalone command `.venv/bin/python -B replay_nine.py qwen3.5:9b`
regenerates the synthetic choices with local Ollama and the original study.
The saved report is `issues/ast-nine.json`. Full-book scores appear separately
after the handoff. Each unique proposal and repair must pass the output
contract and its generated exact-row cases before reference execution.
A failed case can itself be a poor specification. Fixtures with no passing
implementation are not cached as future requirements.

The harness writes `issues/BS-proper-usage-fishbone.md` and publishes
per-model trees in Investigations. A model can ask for `soup_tests` with
a leaf ID. A repeated issue triggers a short reminder. Extra space permits
an example after one observation. SIM cards record the reminder, recurrence,
reference evaluation and retention. These counts are observational.

### Planner contracts and duplicate recovery

Each focused coding turn selects a layout and API example. The harness
constructs Python assertions from trusted templates and invented data.
Before generation it runs the block against an independent mock parser in
the isolated worker. It drops contradictory or oversized proposed cases
and supplies a checked fallback. The rows option checks only the return
shape when layout evidence is inconclusive. A passing mock establishes
consistency with the selected grammar, not correctness for an actual book.

Each candidate runs the same verified assertions before reference scoring.
If local transformations cannot repair a fixture failure, one coder retry
receives the contract, synthetic mismatch, plan and rejected code. A second
failure rolls back the dictionary attempt. The additional model call is
bounded to one per turn, shared with duplicate recovery.

A same-book exact AST collision triggers a greedy DPP conditioned on the
rejected program. Structural templates and AST edits supply the pool. Up
to three alternatives are checked for changed nonempty synthetic behavior
and contract compliance. If none qualifies, the harness requests one
different algorithm at temperature 0.75. The existing model schedule and
DDPP trials are unchanged. Investigations shows the contract, rejected
examples, duplicate replacements and retry outcomes.

### Counted DOM and focused forecasts

Resume the existing study with the new probes from the repository root.

```sh
./experiment meta --resume --handoff --solve 15 --plan-requests 2 --evidence-budget 1200
```

On the next visit to each book, Investigations shows a compressed tree and
sibling counts. The larger report is in
`experiments/runs/meta-latest/issues/B15.dom.json` for book 15. The planner
gets a short preview and can request `dom patterns`, `dom trees`,
`dom subtrees` or `dom paths 6` (skip six paths). The report retains up to
64 patterns, 8 page shapes, 24 subtree summaries and 80 paths. Displayed trees
can be clipped. Text and original class names stay out of these reports.

`body[section[(p.c0 p.c1)×4]]` means eight consecutive paragraphs.
Runs are greedy, non-overlapping and local to a parent and page, with periods
1–6. The odd/even counts describe sibling lists under the same parent path.
A label hit means that element's normalized text matches a reference headword
on the page. Repeated hits can refer to the same key. Use `css p.c0 + p.c1`
to count adjacent matches, including isolated pairs. XPath examples are
relative to the anonymous body. Only CSS is executable as a probe. Class
aliases represent combinations in this book and cannot be pasted into parser
code. For alternating paragraph classes with more label hits in slot one,
the harness can try a generic pair parser against the sample and full scorer.

Whole-parser forecasts replay the ledger chronologically at startup. Only
focused coder attempts with a known parent count. The hurdle model predicts
a positive gain. The linear AST model predicts the change in exact fraction
for evaluated code pairs. Each score uses earlier observations and excludes
the first 50 examples of its kind. Compare Brier score and mean absolute
error with their own baselines. Smaller is better. Neither model controls
scheduling.

### Persistent investigation and local edits

To switch the running meta study to a fresh investigation of B5 after its current
attempt, run this once from the project root.

```sh
./experiment meta --resume --handoff --solve 5 --focus pin --new-focus
```

A plain `./experiment meta --resume` continues the same investigation after
interruption. Repeating `--new-focus` resets focus counters. `--focus nearest`
selects the unsolved book with the fewest non-exact reference rows plus
surplus key occurrences and prefers an intact key sequence on ties. The
selection persists until the investigation stops. `--focus rotate` restores
the earlier rotation. `--solve 0` exits the solver. Pin and nearest skip
unrelated replay queues and B14 refactoring.

A pinned investigation continues until the book passes, the operator stops
the run, an explicit `--attempts N` limit is reached or a required check fails.
Nearest mode retains a limit of 12 measured attempts or 1,800 seconds of
committed attempt time, checked between turns. Three consecutive non-promotions
advance to another helper on the same book. The final helper wraps back to
the first and increments the cycle counter, including on ledger replay.
An accepted edit resets the sequence. A planner may abstain and ask
for a CSS observation instead of writing code.

For modular incumbents the coder sees a complete helper, dependency
signatures, up to four anonymous residuals and neighboring controls.
The harness replaces only that helper. It screens affected pages when
replaying the incumbent on those pages reproduces the full-run subset.
Full-book scoring remains mandatory. Losing correct triples, either working
endpoint, or a previously correct key sequence prevents promotion.
Nonmodular incumbents use the whole-parser generator with the same full-run
protection. Without an incumbent, the normal bootstrap applies.

The study panel shows budget, reason, active mode and recent prompt sections.
See `experiments/runs/meta-latest/issues/focus.json` for the latest
decision, failed approaches, cluster counts and next probe. Scored turns
carry occurrence-v2 metrics. Page/headword precision and recall count
occurrences with multiplicity. The distinct_key fields use distinct counts.
Historical records retain their old values. Unknown layout fixtures can
check API and type safety, while exact expected rows only veto a change
when there is a matching label path and the incumbent passes, or when a
witnessed layout is bootstrapping without an incumbent.

For the isolated harness check, run
`.venv/bin/python -B -m unittest tests.test_focused_patch`. This uses invented
pages, scripted model replies and the normal isolated Python worker.

### B5 continuation experiment

Start a fresh budget after the previous branch stopped.

```sh
./experiment meta --resume --solve 5 --focus pin --new-focus
```

Use plain `./experiment meta --resume` to continue this investigation after an
interruption. From a second terminal follow `tail -F experiments/runs/meta-latest/run.log`.
The dashboard's decision trace and `issues/B5.continuation.json` inside the run
folder carry the anonymous evidence, parent attempt and mutation results.

For B5 with one to four non-exact rows, matching ordered keys and a simple
literal blocks selector, the harness searches the page between a label and
the next recognized label. It compares anonymous paths with a passing neighbor.
It measures overlap between missing text and selected or skipped nodes using
short word sequences. Paths, counts and tag names leave the probe. Text and
actual class names stay local. A missing anchor or an open interval weakens
the evidence. Repeated labels and nested containers can give ambiguous matches.

Up to four candidate tags are tried separately and together, with a leaf-only
variant to avoid overlapping containers. The isolated worker first checks API
contracts and then runs the affected pages and controls where the sample is
reproducible. Otherwise it evaluates the full set. The screen ranks gains with
unchanged keys and zero lost exact rows. A selected patch must still pass the
normal full-reference promotion gate. Remaining eligible alternatives can be
tried on later turns if the first one regresses elsewhere. A full ordered pass
is the only solve. Screening candidates are logged within the turn, separately
from the measured-turn budget. A successful deterministic turn needs no Ollama
calls. With no eligible change, the planner and coder get the results and can
inspect individual pairs with `dom gaps 0`, `dom gaps 1` and so on.

For local edits a duplicate can trigger two helper-only redraws and diversity
selection. Literal find_all tag permutations in blocks are treated as equivalent.
SIM search defaults to the active issue and labels relaxed searches. Supply a
book filter to deliberately search another branch. The evaluator writes the
verdict and the reviewer supplies follow-up suggestions.

Run `.venv/bin/python -B -m unittest tests.test_continuation` for synthetic examples.

### Bayesian mutation selection across books

Start the next pinned investigation from the project root.

```sh
./experiment meta --resume --solve 23 --focus pin --new-focus
```

Plain `./experiment meta --resume` continues an interrupted investigation.
Use `--focus nearest --new-focus` with a resumed solver to choose the next
book automatically, or `--focus rotate` for the rotating queue. The new
screen runs in all three solver policies once there is a replayable
incumbent. The first bootstrap, historical repair replays and classic or
adaptive experiments remain separate.

The general screen supersedes the B5-only scheduling rule above.
[repair_design.py](repair_design.py) first pairs identical triples, then
matches residual senses by page and headword. It samples up to four missed
entries and nearby controls plus up to four surplus occurrences. One extra
row no longer shifts all subsequent comparisons. If the subset cannot
reproduce the parent, the screen uses the full reference.

When a surplus label occurs inside missing definition text, the harness
tests false entry boundaries. The evidence is suggestive, not a confirmed
cause. A boundary edit suppresses a label before grouping so that the text
can return to the preceding definition. Other operators test skipped tags,
label selection, page coverage, duplicate or empty rows, normalization,
layout and order. Available actions depend on the parser. Single-function
programs can use output edits, while compatible helpers allow direct edits.
No reference words, per-book exceptions or position constants are inserted
into the generated rules.

**Sensitivity prior.** Run `./experiment mutate --books 5,10,14` alongside
the study. Start fresh to include removing a singleton selector such as
`extra = ['tr']` in `find_all(base + extra)`. After completion, use
`./experiment meta --resume --handoff --solve 23 --focus rotate`.
The startup log shows the prior ID or `neutral`. The solver loads the newest
complete, unlimited snapshot with matching study, sources and passing winners.
It freezes that evidence until restart. A changed prior allows one more batch
of up to ten unseen proposals per existing parent. Repeated identical priors
do not renew that allowance.

**Selection.** Each defect and operator family starts with Beta(1+t,1−t).
For each book measure the fraction of valid mutations to related helpers
that reduce recall for missing keys, precision for surplus or false boundaries,
or exact F1 with unchanged precision and recall for continuation and text.
Average these rates across contributing books and multiply by 0.25 to get t.
Ordering and unsupported families start neutral (t=0). This weak heuristic
assumes sensitive helpers offer opportunities for repair. It preserves two
prior observations and adds no wins to the ledger. The dashboard shows the
metric, rate and contributing books alongside each informed forecast.

A trial earns a success for a safe improvement on the screen. It must lose
no exact rows and increase neither missing nor surplus counts. It must also
recover exact rows, reduce missing or surplus occurrences with a useful
match, or solve the ordering problem. Merely returning nothing earns no
credit. Non-transient failed trials count against their family. Worker
outages and timeouts do not update the posterior.

Before each trial the solver computes the expected increase in the best
next family's success probability after observing one success or failure,
weighted by their posterior probabilities. This one-step knowledge gradient
is zero when the family has no other candidate to use the information.
Selection maximizes (posterior mean + knowledge gradient) / smoothed
seconds. Structural evidence breaks ties. This is a heuristic for choosing
experiments. Each family shares evidence across books in the study, and
the score ledger restores it on resume. The estimate describes screen
success. It does not predict the probability of solving the entire book.

**Budget and safeguards.** Screen up to ten unseen proposals per incumbent
in rotation or 24 in pin and nearest modes,
stopping early on an ordered screen pass. Test the best eligible proposal
on the full reference, preserving exact rows, correct key order and working
endpoints. If a sample winner fails globally, remaining alternatives can
be tried. Resume rebuilds the proposals from code and stored structure,
deduplicating measurements by book, parent and AST. If no safe candidate
remains, the planner and coder receive the outcomes. Screen trials count
toward elapsed time and worker calls, separate from the measured turns.

The dashboard's **Bayesian mutation selection** details show the estimated
probability, knowledge gradient, priority, posterior and actual result.
The per-book report for B23 is
`experiments/runs/meta-latest/issues/B23.continuation.json`. Parent and
full-reference results are also in the investigation trace. Follow the
study with `tail -F experiments/runs/meta-latest/run.log`.

Synthetic checks can be run with
`.venv/bin/python -B -m unittest tests.test_repair_design tests.test_continuation`.


### Focused mutation invention

To hand off a running study to a new pinned investigation, run

```sh
./experiment meta --resume --handoff --solve 23 --focus pin --new-focus --focus-model qwen2.5-coder:14b
```

The model override persists on plain resume. The installed alternatives are
`gemma4:26b` and `qwen3-coder:30b`. Select `auto` to restore normal scheduling
or return to `--focus rotate` to clear the override. Deterministic repairs run
before any generation. Use `--attempts N` to cap a pinned run or Ctrl-C to checkpoint.

For missing paragraphs already inside selected blocks, test whether inline
markup, links, nesting or paragraph styles cause false headword boundaries.
For open intervals try attaching leading text from the following page.
Formatting operators cover paragraph breaks, punctuation and invisible characters.
The operator version opens a fresh batch on old parents. Screened ASTs stay cached.
Each rule ranks within its family by screen successes and failures, smoothed
with the equivalent of two observations from the remaining family evidence.
The sensitivity prior stays separate from observed wins.

After three unproductive turns with no remaining unscreened proposals, an inventor
combines two predicates or two normalization operations. This repeats every
third stalled turn. It sees anonymous differences and prior experiments.
The harness accepts only the bounded vocabulary in `repair_operators.py`,
expands at most six variants, and screens new ASTs before full validation.
The harness replaces a repeated pair with an unused one, records the override
and stops calling the inventor when all available pairs have been tried.
An invalid or unsuccessful proposal ends that turn without an extra
coder call. A promoted recipe becomes available to other parents on replay.
The latest four distinct winning recipes are shared. Inspect the inventor
and individual rule estimates under **Bayesian mutation selection**.

Run `.venv/bin/python -B -m unittest tests.test_repair_operators` for synthetic cases.

### Harness diagnosis and cost control

[How to solve it for the harness](skills/harness-solving/SKILL.md) guides
the inventor and harness specialist. Stalled planners can request
`skill harness_solving`. Every three stale turns a parent with an exhausted
budget gets another batch of up to three unseen rules before generation.
A rewritten implementation of a useful rule gets a fresh screen by AST.
The solver skips a mutation after two transient full-run failures on the
same book and AST, including failures recovered from the score ledger.
Class-based rules index the most recent sibling group once per traversal.

In rotation a model stays for 4–12 turns involving model calls. The block
targets nine times its largest observed load in work, using mean turn time
excluding loading. This heuristic includes harness work on those turns.
A pinned model overrides rotation. Deterministic turns do not advance the block.

After a solve, run `./experiment mutate --refresh`. It creates a new snapshot
for all winners, carrying forward complete per-book measurements with identical
source, winner, parser and mutation keys. A changed book or a book with a
transient failure is measured again. Use `./experiment mutate --resume` if
interrupted. The solver loads the updated prior on its next start. To force
fresh measurement after scoring changes use `--books` with all solved IDs.

### Fishbone-guided mutation selection

```sh
./experiment meta --resume --handoff --warmup
```

Resume preserves the study, focus, pinned model, existing observations and
screened ASTs. New screens record their actual leaf and choice probabilities.
Earlier screens still inform the family and rule priors. They have no reliable
leaf attribution, so the learner leaves their local counts empty.

1. Match pending mutations to open leaves by operator, structural label and
   refinements. A split routes to matching open descendants. Add a concrete
   hypothesis when the operator lacks a match.
2. For each eligible leaf, compute the smoothed screen yield
   `s = (useful + 1)/(screens + 2)`. Weight its full validation record by
   `(gains + 2s)/(tries + 2)` times its strongest current evidence score
   (minimum one). Mix 90% of these normalized weights with 10% uniform
   exploration. Draw one leaf per screen.
3. Within that leaf, rank compatible families by expected safe improvement
   plus one-step knowledge gradient per estimated second. A local family
   borrows two observations from the global posterior excluding that leaf.
   Individual rules borrow from their outcomes on other leaves. Break
   remaining ties with structural evidence.
4. Update screen statistics once per book, parent and AST, excluding worker
   outages. Attribute the full evaluation to the chosen mutation's leaf.
   Only a retained improvement increments gains. The dashboard shows the
   last eligible distribution separately from the general hypothesis sampler
   and Beta(1,1) posterior mean. Mermaid shows integer gains/tries.

### Model warmup

`--warmup` persists on resume until `--no-warmup`. Three small synthetic
questions about tags, boundaries and repeated keys run once per model tag in
the study, immediately before its first requested generation. A deterministic
turn never loads a model. The study saves each completed probe in
`model-warmup.json`. Probe costs are charged separately from subsequent
model work. Probes have no repair wins and no fishbone credit.

The next-turn estimate uses focused turns that actually called a model.
Success means a retained increase in exact entries. Probe accuracy weakly
adjusts the cross-model prior, with eight prior observations. Work time and
tokens use three observations of shrinkage toward other models. Switch
estimates use observed Ollama load time for the last model and proposed
destination, falling back to destination history or the first probe. Running
a warm model can underestimate a cold start. Rotation uses forecast gain
probability per second with the switch amortized over the block. A pinned
model remains pinned. The model estimates appear under Harness study.
