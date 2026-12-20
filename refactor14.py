"""Bounded priority phase. Refactors are separate from competitive repair scores."""
import ast
import json
from time import monotonic

import function_edits as edits
import meta_trial as meta
from meta_memory import read
import sim_trial as sim

SPEC = {
    'accept_page': 'Require at least four paragraphs and a link in the second paragraph.',
    'blocks': 'Return all p tags except the first, retaining blanks and continuations.',
    'headword': ('Return the whole text only for the linked second paragraph of the body. '
                 'Compare Tag identity using is. Later links are continuations. Otherwise return an empty string.'),
    'definition': ('Skip group[0]. Normalize each remaining paragraph, drop blanks and '
                   'join with two newlines. Preserve links as text.'),
    'accept_entry': ('Require nonempty word and text. Reject a word already in seen '
                     'even with a different definition. seen contains (word, text) pairs.'),
}
# Keep model attribution separate from these literal translations of the replay.
FALLBACK = {
    'headword': """def headword(block):
    body = block.find_parent('body')
    first = body.find_all('p', limit=2) if body else []
    if len(first) == 2 and block is first[1] and block.find('a') is not None:
        return block.get_text()
    return ''""",
    'accept_entry': """def accept_entry(word, text, group, seen):
    return bool(word and text) and all(previous != word for previous, _ in seen)""",
}
SIGNATURES = edits.SEED | edits.FILTERS
PAGE = ('<body><p>title</p><p><a> Alpha </a> A</p><p> </p>'
        '<p>first   part</p><p><a>later</a></p></body>')
PAGES = [PAGE, PAGE.replace('first','other'), PAGE.replace('Alpha','Beta'),
         PAGE.replace('<a> Alpha </a>', ' Alpha '), '<body><p></p></body>',
         '<body><p></p><p><a>X</a></p><p></p><p> </p></body>',
         '<body><p></p><p><a>Y</a></p><p>short</p></body>']
CHECKS = {
    'accept_page': 'list(map(accept_page,pages)) == [True,True,True,False,False,True,False]',
    'blocks': 'list(blocks(pages[0])) == tags[1:]',
    'headword': ("[normalize(headword(t)) for t in tags] == ['', 'Alpha A', '', '', ''] "
                 "and not headword(pages[3].find_all('p')[1])"),
    'definition': r"definition(tags[1:], 'Alpha A') == 'first part\n\nlater'",
    'accept_entry': ("accept_entry('A','text',tags,seen) is True and "
                     "accept_entry('B','new',tags,seen) is False and "
                     "accept_entry('B','old',tags,seen) is False and "
                     "accept_entry('C','',tags,seen) is False and "
                     "accept_entry('','text',tags,seen) is False"),
}


def assemble(parts):
    # Keep the replay's document-level guard outside the per-page functions.
    return edits.assemble(parts).replace('def extract(pages):',
        'def extract(pages):\n    if len(pages) < 3:\n        return []')


def parse(answer, reasons=None):
    if reasons is None:
        reasons = {}
    try:
        body = ast.parse(sim.candidate(answer)[0]).body
    except (SyntaxError, ValueError, RecursionError):
        reasons.update(dict.fromkeys(SPEC,'invalid Python'))
        return {}
    result = {}
    for fn in body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in SPEC:
            continue
        if any(isinstance(n, (ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom,
                               ast.Delete, ast.AugAssign)) or
               isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.ctx, ast.Store)
               or isinstance(n, ast.Attribute) and n.attr in {
                   'add','update','clear','pop','remove','append','extend','extract',
                   'decompose','replace_with','insert','discard','sort','reverse'}
               for n in ast.walk(fn)):
            reasons[fn.name] = 'disallowed mutation or statement'
            continue
        code = edits.replacement(fn.name, ast.unparse(fn))
        if code:
            result[fn.name] = code
        else:
            reasons[fn.name] = 'signature or return mismatch'
    return result


def probe_error(role, code):
    script = edits.SEED['normalize'] + '\n' + code + f'''
def extract(pages):
    tags = pages[0].find_all('p')
    seen = {{('B','old')}}
    before = str(pages)
    ok = {CHECKS[role]}
    return [(0,'ok','ok')] if ok and before == str(pages) and seen == {{('B','old')}} else []
'''
    output = edits.trial.execute(script,PAGES)
    if output == [[0,'ok','ok']]:
        return ''
    if isinstance(output,str):
        return output
    return 'failed synthetic check: '+CHECKS[role]+' (inputs must remain unchanged)'


def probe(role, code):
    return not probe_error(role, code)


def verified(folder, source, original):
    saved = json.loads(read(folder/'refactor-14.json') or '{}')
    if (saved.get('source') == source and saved.get('original') == sim.fingerprint(original)
            and saved.get('passed') and saved.get('code') == assemble(saved['parts'])):
        return saved


def install(study, saved):
    if not study.research:
        return
    cards = study.research.cards
    for i, role in enumerate(SPEC, 1):
        # Negative IDs reserve a namespace outside the positive repair turns.
        cards.observe(dict(book=14,id=-i,helper=role,cause='verified refactor',
                           exact_entries=saved['count'],expected=saved['count'],
                           review=dict(coder=saved['cards'][role])))


def priority(study, enabled):
    if 14 not in study.winners:
        if enabled:
            study.report('B14 refactor skipped · no saved winner')
        return
    source = study.config['sources']['14']
    winner = study.winners[14]
    name = f"{winner['id']}.code.txt" if 'id' in winner else 'replay-14.txt'
    original = read(study.folder/name)
    if not original:
        if enabled:
            study.report('B14 · saved winner unavailable')
        return
    saved = verified(study.folder,source,original)
    if saved and not enabled:
        install(study,saved)
        return
    if not enabled:
        return
    from mutation_tests import regressions
    cases = regressions(study.folder,original)
    expected = [(pages,edits.trial.execute(original,pages)) for pages in cases.values()]
    if any(not isinstance(rows,list) for _,rows in expected):
        study.report('B14 · synthetic reference unavailable')
        return

    def passes(code):
        return all(edits.trial.execute(code,pages)==rows for pages,rows in expected)

    study.report(f'B14 · {len(cases)} synthetic regression cases')
    if saved and passes(saved['code']) and probe('accept_entry',saved['parts']['accept_entry']):
        install(study,saved)
        study.report('B14 · verified refactor passed regression suite')
        return
    study.book(14)
    baseline,_ = meta.evaluate(original,study.task)
    if not baseline['passed']:
        study.report('B14 · original failed recheck, conversion skipped')
        return
    reference = edits.trial.execute(original,PAGES)
    if not isinstance(reference,list) or len(reference)!=2:
        study.report('B14 · unexpected synthetic baseline, conversion skipped')
        return
    parts = {'normalize':edits.SEED['normalize']}
    authors = {}
    feedback = ''
    if saved and not probe('accept_entry',saved['parts']['accept_entry']):
        parts = dict(saved['parts'])
        authors = dict(saved['authors'])
        parts.pop('accept_entry')
        authors.pop('accept_entry')
        feedback = 'Reject repeated headwords even when both the word and definition are identical.'
        study.report('B14 · repairing duplicate filter only')
    history = study.folder/'refactor-14.jsonl'
    models = sorted(study.models,key=lambda m:'gemma4' not in m)
    seed = 14000 + sum(1 for _ in meta.records(history))
    failures = dict.fromkeys(SPEC,0)
    for model in models:
        for retry in range(2):
            if (study.folder/'STOP').exists():
                return
            missing = [k for k in SPEC if k not in parts]
            prompt = ('Convert this solved parser to the B10 functional interface. '
                      'Return only the requested Python functions in one code block. '
                      'Pure functions only. Use expressions, comprehensions and any(). '
                      'No imports, annotations, input mutations, global state or extract. '
                      'The fixed driver handles document length, grouping, normalization '
                      'of labels and updating seen. Only normalize is shared. Builtins and Tag methods '
                      'are available. Return actual bool values from filters, including for '
                      "empty strings. For headword use block.find_parent('body') to locate "
                      'the second p, and return its entire text including text outside the anchor.\n'
                      +original+'\nProvided:\n'+'\n'.join(parts.values())+
                      '\nImplement:\n'+'\n'.join(SIGNATURES[k].split(':')[0]+': '+SPEC[k]
                                               for k in missing)+'\n'+feedback)
            study.report(f'B14 refactor · {model} · {", ".join(missing)}')
            start = monotonic()
            answer,usage = sim.generate(model,prompt,seed,.15+.15*retry,900)
            seed += 1
            reasons = {}
            proposed = parse(answer,reasons)
            rejected = {}
            for role in missing:
                error = (probe_error(role,proposed[role]) if role in proposed
                         else reasons.get(role,'missing function'))
                if not error:
                    parts[role] = proposed[role]
                    authors[role] = model
                    continue
                rejected[role] = error
                failures[role] += 1
                if role in FALLBACK and failures[role] >= min(4,2*len(models)) and probe(role,FALLBACK[role]):
                    parts[role] = FALLBACK[role]
                    authors[role] = 'harness fallback'
                    study.report(f'B14 · {role} · using tested harness fallback')
            failed = [k for k in SPEC if k not in parts]
            feedback = ' · '.join(f'{k}: {rejected[k]}' for k in failed)
            accepted = dict(authors)
            passed = False
            if not failed:
                code = assemble(parts)
                if edits.trial.execute(code,PAGES)!=reference or edits.trial.execute(code,PAGES[:2])!=[]:
                    feedback = 'Synthetic integration failed. Check links, duplicates and blanks.'
                elif not passes(code):
                    feedback = 'Failed synthetic replay regression. Check identical duplicates and boundaries.'
                else:
                    result,checks = meta.evaluate(code,study.task)
                    passed = result['passed']
                    feedback = 'Exact match' if passed else 'Full check failed '+json.dumps(checks)
                if not passed:
                    parts = {'normalize':edits.SEED['normalize']}
                    authors = {}
            row = dict(model=model,requested=missing,accepted=list(accepted),authors=accepted,
                       rejected=rejected,draft=answer,feedback=feedback,
                       seconds=round(monotonic()-start,2),tokens=usage.get('eval_count'),passed=passed)
            with history.open('a') as f:
                print(json.dumps(row),file=f)
            study.report(f"B14 · {feedback} · {row['seconds']}s · {row['tokens']} tokens")
            if passed:
                cards = {k: (f'{authors[k]} · For similar one-entry pages: {rule} '
                             + ' '.join(parts[k].split())[:140])
                         for k,rule in SPEC.items()}
                saved = dict(cards=cards,source=source,original=sim.fingerprint(original),code=code,
                             parts=parts,authors=authors,count=result['exact_entries'],passed=True)
                saved['regression_cases'] = list(cases)
                meta.save(study.folder/'refactor-14.json',saved)
                install(study,saved)
                study.report('B14 · verified six helpers · five SIM cards · ready for mutations')
                return
    study.report('B14 · refactor budget exhausted · original retained')
