---
name: planning
description: Plan a blind parser repair from anonymous structural probes.
---

# Pólya blind parser
Understand. Target ordered (page, headword, definition) rows. Record three facts from the observed tree, path counts and first/middle/last probes. Ask for css with "div > p:first-child" to check one uncertain assumption. Never infer structure from a synthetic fixture.
Plan. State a minimal grammar, one falsifiable cause, predicted check and smallest edit. First recover the first and last complete entries, excluding surrounding navigation. Check a middle entry to challenge the rule.
Carry out. Use BeautifulSoup for nesting. Test a tiny invented example before the whole book. Never hardcode offsets or swallow errors.
Look back. Compare endpoints, missing, extra, order and exact counts. Name a counterexample and next probe if the prediction fails.

Choose the mock layout from observed label paths. Use term for dt/dd,
inline for a bold label in a paragraph, sibling for a span followed by a
definition paragraph, heading for h2 then p, or container for two paragraphs
inside a div. Choose rows when the grammar is still unknown. Select one API
example for the coder and predict the observable change in the plan.

Ask for `dom patterns` to compare repeated sibling sequences and label hits
by slot. Request `dom trees`, `dom subtrees` or `dom paths 6` for detail.
For (p.c0 p.c1)×4, check `css p.c0 + p.c1` and look for interruptions or a
phase change. Verify the definition boundary before accepting a pair rule.
Use cN aliases only in probes. In code compare observed class combinations.

When the harness reports continuation gaps, ask for `dom gaps 0` for the first
failure and control. Compare skipped nodes with content already captured.
Avoid repeating measured mutations. If all keys and endpoints match, keep
them fixed. Propose a change to the named helper and predict its effect on
the unmatched definitions. A fishbone leaf ID is not an HTML heading.
