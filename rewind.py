"""Bounded suffix resampling for repeated parser helpers."""
import ast
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
import re
from time import monotonic

import function_edits as edits
import learning
from meta_memory import read
from parser_tokens import alternatives, category, helper, plausible
import sim_trial as sim
from sim_portfolio import diverse


@lru_cache(maxsize=512)
def signature(code):
    """Retain operators and literals, omitting the common function declaration."""
    fn = ast.parse(code).body[0]
    return tuple(re.findall(r"\w+|'[^']*'|[()\[\]]",ast.dump(ast.Module(body=fn.body,
                 type_ignores=[]),annotate_fields=False)))


def classify(raw, role, parts, book, seen, references):
    edit = edits.replacement(role,sim.fix_joins(raw)[0])
    if not edit:
        return 'invalid',0.
    digest = learning.key({**parts,role:edit})
    if digest==learning.key(parts) or (book,digest) in seen:
        return 'duplicate',1.
    tokens = signature(edit)
    best = 0.
    for code in references:
        ref = signature(code)
        if ref==tokens:
            best = 1.
            break
        # A one-token correction to a tiny helper may change its entire meaning.
        if min(len(tokens),len(ref))<45:
            continue
        match = SequenceMatcher(None,tokens,ref,autojunk=False)
        if match.quick_ratio()>=.96:
            best = max(best,match.ratio())
    return ('near' if best>=.96 else 'fresh'),round(best,5)


def branch_pool(answer,rows,role,limit,exclude):
    """Select distinct continuation points, allowing an incompatible old suffix."""
    start = answer.find('def '+role+'(')
    if start<0:
        return []
    colon = answer.find(':',start)
    if colon<0:
        return []

    def features(text):
        terms = re.findall(r'\w+|[^\s\w]',text)[-20:]
        return Counter(zip(['^']+terms,terms))

    anchor = dict(features=features(answer[start:]))
    entries = [(anchor,100.)]
    seen = set()
    choices = sorted(alternatives(answer,rows),reverse=True)
    if not choices:
        return []
    offset = -''.join(r['token'] for r in rows).rfind(answer)
    positions = []
    for row in rows:
        positions.append(offset)
        offset += len(row['token'])
    for lp,i,old,new,variant in choices:
        offset = positions[i]
        if offset<=colon or (i,new)==exclude or lp>0:
            continue
        prefix = variant[start:offset+len(new)]
        if prefix in seen or not prefix or '\n\ndef ' in prefix:
            continue
        seen.add(prefix)
        item = dict(features=features(prefix),prefix=prefix,index=i,old=old,new=new,
                    logprob=lp,kind=category(old,new))
        entries.append((item,2**(.35*lp)))
        if len(entries)>64:
            break
    return [item for item,_ in diverse(entries,limit+1) if item is not anchor]


def resample(trial, model, prompt, role, parts, book, seen, seed, temp, answer, rows,
             raw, info, budget, usage, add_usage, boundary=None):
    """Keep the original near edit if exploration produces nothing better separated."""
    refs = [parts[role]]
    for i in trial.failures[book,role]:
        code = helper(read(trial.folder/f'{i}.code.txt'),role)
        if code:
            refs.append(code)
    reason,score = classify(raw,role,parts,book,seen,refs)
    info.update(rewind_budget=budget, similarity=score, trigger=reason)
    if reason not in ('duplicate','near'):
        return raw,[]
    start = monotonic()
    first = info.get('change',{})
    paths = branch_pool(answer,rows,role,budget,(first.get('index'),first.get('new')))
    attempts = []
    output = raw
    for j in range(budget):
        path = paths[j] if j<len(paths) else None
        intent = ('Try a different decision rule for this helper.' if not j else
                  'Reconsider boundary cases. Change the structure of the solution.')
        retry_seed = seed+1000000+10*j
        t = min(1.2,temp+.12*(j+1))
        request = prompt+'\nPrevious proposal repeated an existing parser. '+intent
        if path:
            # Raw completion must start exactly at the selected token boundary.
            request = '\n'.join('# '+line for line in request.splitlines())+'\n'+path['prefix']
            suffix,metrics = sim.generate(model,request,retry_seed,t,192,continuation=True)
            text = path['prefix']+suffix
        else:
            response,metrics = sim.generate(model,request,retry_seed,t,320)
            text,_ = sim.candidate(response)
        add_usage(usage,metrics)
        verdict,similarity = classify(text,role,parts,book,seen,refs)
        edit = edits.replacement(role,sim.fix_joins(text)[0])
        if metrics.get('done_reason') in ('length','repeat_limit'):
            verdict = metrics['done_reason']
        elif edit and not plausible(edit,role):
            verdict = 'invalid'
        if verdict=='fresh' and info.get('constrained'):
            candidate = {**parts,role:edit}
            error = edits.contract_error(candidate,role,strict=True)
            info.setdefault('retry_screens',[]).append(dict(error=error))
            if not error and boundary:
                error,_,_ = boundary.check(candidate,info)
            if error:
                verdict = error
            else:
                info['screened'] = learning.key(candidate)
                info.pop('survival',None)
        step = dict(mode='suffix' if path else 'helper',seed=retry_seed,temperature=t,
                    intent=intent,raw=text,verdict=verdict,similarity=similarity,
                    input=metrics.get('prompt_eval_count') or 0,output=metrics.get('eval_count') or 0)
        step['repeat_aborts'] = metrics.get('repeat_aborts',0)
        step['stop'] = metrics.get('done_reason','stop')
        if path:
            step['branch'] = {k:v for k,v in path.items() if k!='features'}
        attempts.append(step)
        if verdict=='fresh':
            output = text
            if first:
                info['initial_change'] = info.pop('change')
            if path:
                info['change'] = {k:v for k,v in step['branch'].items() if k!='prefix'}
            info.pop('fallback',None)
            info['recovered'] = True
            break
    info.update(rounds=len(attempts),suffixes=sum(s['mode']=='suffix' for s in attempts),
                retry_tokens=sum(s['input']+s['output'] for s in attempts),
                retry_seconds=round(monotonic()-start,4))
    return output,attempts
