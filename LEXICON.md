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

Each distinct EPUB gets `data/wiki/<sha256>/`. Re-importing identical bytes
refreshes that source. Changed editions create independent sources. Removing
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

A linked-index book with repeated evidence of lost double Ls gets a second
definition column. `definition_original` preserves the previous extraction,
including its paragraph breaks. Lookup uses the cleaned `definition`.
The parser examines spaces before collapsing whitespace, checks candidate
spellings against a small built-in list and available local US/UK word lists
in /usr/share/dict, and joins likely lowercase continuations of long lines.
The available word lists can affect which corrections are applied.
This is a heuristic. Check the original column for ambiguous spellings
and paragraph boundaries. Headwords and source files stay unchanged.
