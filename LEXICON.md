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

Run tests with `.venv/bin/python -m unittest -q`. Tests create artificial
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
