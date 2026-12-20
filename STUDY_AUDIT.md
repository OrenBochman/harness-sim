# Where the study stalled

**Study 20261216-164513-714107-meta · through attempt 8264 · 17 December 2026**

[Project map](PROJECT.md) · [Action checklist](TODO.md)

The main failure is the distance between what the harness can measure and what it asks the coder to change. We can identify a four-row gap. The normal action still replaces the whole parser. The scheduler then moves on, even if the agent learned something specific.

## What the ledger supports

Two of 24 books passed. B14 first passed at 28 and B10 at 3450 in this ledger. All 22 unsolved books received focused attempts and had a DOM-version turn by the cutoff. A visit does not establish that the planner understood the layout.

Of 620 focused turns, 70 were replays, 20 were structural templates and 530 were coder attempts. The latter used about 8.33 hours of logged attempt time and 3.58 million input and output tokens combined. They span multiple revisions. Do not attribute the totals to the latest code.

Only four focused turns increased retained exact count. Templates added 203 on B9, 290 on B3 and 31 on B8. A deep coder added 55 on B19 at 7857. The last 407 turns added no exact rows. Other accepted changes improved secondary metrics. The three template gains account for 524 of 579 new exact rows. Template and coder tasks were selected differently, so this is descriptive evidence.

## What to solve next

**B5 first.** Incumbent 6854 has 7,272 of 7,276 exact, all keys in order, no extras, both endpoints correct, four wrong definitions and no whitespace-only differences. All 24 focused coder attempts used that same parent. Twelve reached reference scoring. Ten got zero exact, one got 25 and one matched 7,272. The score records establish regressions. They cannot establish why the four definitions differ.

Proposed first experiment. Locally derive a text-free difference for each of those four failures and a matched correct neighbor. Compare DOM path, class transitions, sibling count, page crossing, missing or additional token counts and normalized punctuation. Identify the first stage where behavior diverges. Check the reference convention too. Build one invented failing fixture and one passing neighbor. Change only the implicated expression or function. Replay the four cases and controls before a full ordered check. Keep the parent on any regression. If the evidence cannot distinguish two causes, request a probe instead of generating code.

**B23 second.** Incumbent 3329 has 2,847 of 2,848 exact, zero missing keys by multiplicity, 16 extras, one wrong definition and a failed first endpoint. Its larger percentage hides more defects. Identify the extra cluster and test the exclusion separately from the definition fix. B24 follows with 11 extras, 84 wrong texts and no missing keys. B7 and B21 still have missing keys as well as extras.

### All 24 books at the same cutoff

Each row is one actual incumbent selected by focused rank. Missing and extra count page/headword occurrences. Wrong and space compare one definition per distinct key and may undercount repeated keys. These columns need not sum to the exact deficit. The ledger contains no book text in this report.

|Book|Attempt|Exact / expected|Missing|Extra|Wrong|Space|Key order|First / last|
|---:|---:|---:|---:|---:|---:|---:|---|---|
|1|8112|0 / 28|0|3|27|1|no|no / no|
|2|7532|3044 / 3139|0|136|95|0|no|yes / yes|
|3|8019|290 / 560|0|209|270|0|no|no / no|
|4|5768|5580 / 5863|37|303|248|0|no|no / no|
|5|6854|7272 / 7276|0|0|4|0|yes|yes / yes|
|6|5048|4760 / 5243|18|634|478|0|no|no / no|
|7|4796|8586 / 8695|10|93|99|0|no|no / no|
|8|7907|31 / 759|22|2075|706|0|no|no / no|
|9|7702|4573 / 5207|0|0|634|0|yes|yes / no|
|10|3450|2670 / 2670|0|0|0|0|yes|yes / yes|
|11|7291|535 / 945|0|847|410|0|no|no / yes|
|12|8207|0 / 21|0|1|21|0|no|no / no|
|13|7408|1309 / 1397|0|177|86|0|no|no / yes|
|14|28|153 / 153|0|0|0|0|yes|yes / yes|
|15|6131|0 / 1664|1621|0|43|0|no|no / no|
|16|7574|4514 / 4855|1|618|343|0|no|no / no|
|17|3517|1109 / 1242|1|3|132|0|no|no / no|
|18|7221|3367 / 3910|0|876|533|8|no|no / no|
|19|7857|1059 / 3240|1761|3771|456|0|no|no / no|
|20|6048|317 / 344|0|50|27|0|no|no / yes|
|21|7428|8591 / 8725|15|151|119|0|no|no / no|
|22|43|0 / 2568|2568|0|0|0|no|no / no|
|23|3329|2847 / 2848|0|16|1|0|no|no / yes|
|24|4569|5650 / 5734|0|11|84|0|no|no / no|

### Four kinds of zero progress

Four books have zero exact triples. Two have complete key coverage.

- B1 recovered all 28 keys, with three extras. One definition differs only by whitespace and 27 by other text. Test the definition convention on a matched example.
- B12 recovered all 21 keys with one extra. All definitions differ. Check systematic prefix, suffix, grouping and linkage before more headword work.
- B15 reached 43 of 1,664 keys, about 2.6%. Test whether the selected path occurs across the full spine. Compare coverage by layout cluster with the fraction of pages visited.
- B22 never recorded a correct page/headword pair in this ledger. The top-ranked attempt returned nothing. Other outputs include hundreds of rows. First validate scorer alignment, page indexing, text normalization and node visibility with a known reference-side control. No direct evidence yet distinguishes harness error from unsuitable extraction.

## What is connected, and where it fails

**Allocation.** Solver.choose gives the configured focus its first six visits over the lifetime of the study. Resume restores that count. It then favors short cached blocks and sorts by oldest visit before exact fraction. B15 got 35 focused visits including replays, B5 got 28. Changing the flag to an already visited B5 would not pin it.

**Feedback.** Solver.issue picks broad buckets. The prompt always emphasizes endpoints. B5 was told to preserve both on 21 turns. The exact mismatches have no equivalent per-case witness. The planner schema has no complaint field although the harness checks for one. The harness prompt still says CSS takes bare tags only even though the planner can query anonymous classes. In the 51 contract-bearing turns, the coder's incumbent prefix budget was shorter than the saved parent on 15. Inspect actual prompt sections before assuming a model ignored evidence.

**Generation.** Of 530 coder attempts, 284 reached scoring and 246 did not. Failures include 71 duplicate ASTs, 56 invalid parsers, 31 fixture mismatches, 25 NameErrors and 21 TypeErrors. Of the 284 scored candidates, 203 recovered zero exact rows and 63 returned nothing. The latter are included in the 203. Distinct syntax frequently produces the same useless outcome. Successful execution teaches the seen set. Repeated rejected programs lack an equivalent persistent failure cache.

**Testing.** In the 51 turns with a planner contract, 37 incumbents failed the contract. All 24 final fixture mismatches came from this group. A generic mock can certify that a test is internally consistent while saying nothing about its relevance to this book. An intended new capability may legitimately fail the parent. Without a witness we cannot tell. Only 4 of 38 layout-specific turns reached scoring, versus 10 of 13 rows-only turns. Layout choice was adaptive. These numbers justify auditing the gate, not discarding every test. The rows-only fallback permits an empty list.

**Metrics.** parser_trial.score counts distinct matching page/headword keys but sim_trial.evaluate divides by total rows. Exact matching uses a multiset of triples. B23 has 2,791 distinct matching keys and 2,847 exact rows. A perfect parser with repeated keys can show recall below one. meta_trial.tests uses multisets for missing and extra, dictionaries for text checks and ordered key lists for order. Definition F1 counts overlapping page/headword/token occurrences. The pass condition is stricter than any of these. Name and version these metrics before training a new policy.

**Learning.** Helper-mode hurdle forecasts appeared on 2,904 rows, all in shadow. The focused forecast replay through 8223 had one positive exact gain among 490 eligible coder attempts. After warm-up, Brier error 0.002408 was worse than the running rate's 0.002311. On 222 scored AST comparisons, mean absolute change error was 37.69 percentage points versus 41.77 for no change and 20.37 for a candidate recovering zero. Low absolute Brier error on rare wins is weak evidence. Repeated failures can teach implementation risk, but the current forecast does not direct the next edit.

**Memory.** Focused coders' planner histories include 258 SIM searches, 152 test queries, 89 fishbone requests and six DOM requests. DOM was added late. Automatic evidence can also appear in histories. Request counts do not demonstrate adoption. Link the returned evidence ID to a prediction, edit and measured result. Keep the helper-mode lineage view as the starting point.

## An inexpensive DDPP screen

The repository already has an isolated synthetic lab. Run from the root with no model or book access.

```sh
./experiment ddpp --seeds 10 --budget 24
```

Local run 20261217-230941-683955 completed in about two seconds. Ten seeds times four synthetic filters give 40 cases per arm. A solve means discovering a perfect training mask within 24 draws. Sample solved 17, DPP 19, spin and multi-spin 25 each, fuzz 23. Held-out accuracy was 0.956 for sample and 0.971 for fuzz. These are small, related cases with simulated probabilities. They do not validate Python editing or Ollama performance.

On real helper attempts, draft recorded 228 duplicates in 693 attempts versus 4 in 696 for spin. Both recorded seven positive quality improvements and no pass. Multi-spin recorded ten improvements in 692 attempts. The arms ran under changing conditions. Treat this as evidence that reducing duplicates alone was insufficient. The next screen should involve executable HTML parser patches with known faults and hidden tests.

## Reproduction and limits

The snapshot uses the first 8,264 scores in the named study, before later turns. Filter for a solve card to find focused turns and fast/deep coder policies to isolate generation. For each book maximize solve_mode.rank over rows without errors. Sum solve.exact_gain only for retained progress. For the contract cohort require solve.pipeline.contract. For the DDPP counts group by mutation and count positive improvement. The older forecast cutoff is intentional. No private book contents, generated parser executions or new live trials were needed for this audit. The study records behavior on its saved references, not independent reference accuracy.
