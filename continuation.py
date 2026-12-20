"""Local continuation experiments. Only structural labels and counts leave the probe."""
import ast
from collections import Counter
import re
from time import monotonic

import compact_dom
import focused_patch as fp
import implementation
import sim_trial
import structural

# Names are fixed here. Never interpolate arbitrary source labels into generated Python.
BLOCKS = structural.TAGS | set('aside pre figure figcaption caption address center dd dt q'.split())


def selector(local):
    """Only change a simple literal blocks selector. Refuse unknown traversal logic."""
    fn=local.functions.get('blocks')
    if not fn or len(fn.body)!=1 or not isinstance(fn.body[0],ast.Return):
        return ()
    call=fn.body[0].value
    if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute)
            and call.func.attr=='find_all' and isinstance(call.func.value,ast.Name)
            and call.func.value.id=='page' and len(call.args)==1 and not call.keywords):
        return ()
    try:
        names=ast.literal_eval(call.args[0])
    except (ValueError,TypeError,SyntaxError):
        return ()
    if isinstance(names,str):
        names=[names]
    if isinstance(names,(tuple,list)) and names and all(isinstance(t,str) and t in BLOCKS for t in names):
        return tuple(names)
    return ()


def grams(text):
    words=text.split()
    width=min(3,len(words))
    if not width:
        return set()
    return {tuple(words[i:i+width]) for i in range(len(words)-width+1)}


def window(local,index,page,labels,names):
    """Locate the current and next headwords, compare only nodes in this interval."""
    number,word,definition=local.expected[index]
    actual=local.aligned.get(index,local.expected[index])[2]
    diff=fp.signature(definition,actual)
    missing=definition[diff['prefix']:len(definition)-diff['suffix']]
    needles=grams(missing)
    nodes=page.find_all(True)
    def start(text,offset):
        for i in range(offset,len(nodes)):
            node=nodes[i]
            if node.name in names and any(structural.plain(t.get_text())==text
                                          for t in [node,*node.find_all(['span','a','b','strong','em','i'])]):
                return i
        return None
    first=start(word,0)
    if first is None:
        return dict(position=index,located=False),Counter()
    end=None
    if index+1<len(local.expected) and local.expected[index+1][0]==number:
        end=start(local.expected[index+1][1],first+1)
    section=nodes[first:end]
    paths=Counter()
    hints=Counter()
    covered=set()
    included=set()
    fragments=0
    for node in section:
        selected=node.name in names or node.find_parent(list(names)) is not None
        name=node.name if node.name in BLOCKS else 'other'
        tag=labels[id(node)]
        if tag.startswith('other') and name!='other':
            tag=name+tag[5:]
        parent=labels.get(id(node.parent),'body')
        paths[parent+' > '+tag,selected]+=1
        if not needles or name=='other':
            continue
        # A containing div can include both missing content and already collected rows.
        # Prefer leaf-level evidence. Bound summary size independently of book size.
        text=structural.plain(node.get_text(' '))
        hits=needles & grams(text)
        if not hits and text and len(text)>=3 and (text in missing or (len(missing)>=3 and missing in text)):
            hits={('fragment',)}
        if not hits:
            continue
        if selected:
            included.update(hits & needles)
            fragments+=int(('fragment',) in hits)
        else:
            covered.update(hits & needles)
            hints[name]+=len(hits)
    top=[dict(path=k,selected=flag,count=v) for (k,flag),v in paths.most_common(12)]
    return dict(position=index,located=True,closed=end is not None,elements=len(section),
                paths=top,missing_grams=len(needles),outside=len(covered),inside=len(included),fragments=fragments,
                candidates=dict(hints.most_common(6))),hints


def inspect(local,pages,names):
    wanted={c['position'] for c in local.evidence}
    wanted.update(c['control']['position'] for c in local.evidence if 'control' in c)
    by_page={}
    for idx in sorted(wanted):
        by_page.setdefault(local.expected[idx][0],[]).append(idx)
    classes={}
    windows={}
    scores=Counter()
    for i,page in enumerate(pages):
        if i>max(by_page,default=-1):
            break
        nodes=page.find_all(True)
        labels=dict(zip(map(id,nodes),compact_dom.labels(nodes,classes)))
        for index in by_page.get(i,[]):
            windows[index],hints=window(local,index,page,labels,names)
            scores.update(hints)
    pairs=[]
    for c in local.evidence:
        item=dict(failure=windows[c['position']])
        if 'control' in c:
            item['control']=windows[c['control']['position']]
        pairs.append(item)
    return pairs,[k for k,_ in scores.most_common(4) if k not in names]


def proposals(local,names,tags):
    """Test plain additions, then avoid nested duplication on the same selector."""
    groups=[(tag,) for tag in tags]
    if len(tags)>1:
        groups.append(tuple(tags))
    for extra in groups:
        for scoped in (True,False):
            if scoped:
                body=f"""def blocks(page):
    base={list(names)!r}
    extra={list(extra)!r}
    return [t for t in page.find_all(base+extra) if t.name in base or
            (not t.find_parent(base) and not t.find(base+extra))]"""
            else:
                body=f"def blocks(page):\n    return page.find_all({list(names+extra)!r})"
            code=fp.patch(local.old,'blocks',body)
            if code:
                yield '+'.join(extra)+(' leaf' if scoped else ' all'),code


def screen(local,pages,seen,report):
    names=selector(local)
    if not names or not local.errors or not local.score.get('returned') or len(local.errors)>4:
        return None,None
    if [r[:2] for r in local.rows]!=[list(t[:2]) for t in local.expected]:
        return None,None
    pairs,tags=inspect(local,pages,names)
    info=dict(version=1,pairs=pairs,tags=tags,trials=[],subset=local.base is not None)
    base,html,ref=(local.base,local.subset,local.subref) if local.base is not None else (
        local.rows,local.html,local.expected)
    report(f'Continuation probe · {len(pairs)} failures · candidate tags {tags}')
    for name,code in proposals(local,names,tags):
        key=sim_trial.fingerprint(code)
        if seen(key):
            continue
        started=monotonic()
        trial=dict(name=name,key=key)
        info['trials'].append(trial)
        fault=implementation.preflight(code,[])
        if not fault:
            rows,fault=implementation.run(code,html,'list')
        if fault:
            trial['error']=fault['error']
        else:
            change=fp.delta(base,rows,ref)
            trial.update(change)
            trial['same_keys']=[r[:2] for r in rows]==[r[:2] for r in base]
            if trial['same_keys']:
                fixed={j for j,(a,b,t) in enumerate(ref) if tuple(rows[j])==(a,b,t) and list(base[j])!=rows[j]}
                positions=[j for j,t in enumerate(local.expected) if local.base is None or t[0] in local.indices]
                trial['fixed']=[positions[j] for j in sorted(fixed)]
        trial['seconds']=round(monotonic()-started,3)
        report(f"Mutation {name} · {trial.get('error') or ('new %d lost %d'%(trial['new'],trial['lost']))}")
    return next_candidate(local,info,seen)


def next_candidate(local,info,seen):
    # Rebuild from trusted generators, never execute a stored proposal directly.
    info=dict(info)
    info.pop('selected',None)
    eligible={t['key']:t['new'] for t in info['trials']
              if t.get('same_keys') and t['new'] and not t['lost'] and not seen(t['key'])}
    choices=[]
    if eligible:
        names=selector(local)
        tags=[t for t in info['tags'] if t in BLOCKS]
        for name,code in proposals(local,names,tags):
            key=sim_trial.fingerprint(code)
            if key in eligible:
                choices.append((eligible[key],name,code))
    if not choices:
        return info,None
    _,info['selected'],code=max(choices,key=lambda item:item[0])
    return info,code


def brief(info):
    lines=['Check skipped continuation nodes. Preserve all labels. No tag-order edits.']
    for pair in info['pairs']:
        item=pair['failure']
        lines.append(f"#{item['position']} skipped tags by overlap {item.get('candidates',{})}, "
                     f"inside selected {item.get('inside',0)}/{item.get('missing_grams',0)}.")
    for t in info['trials']:
        lines.append(t['name']+' '+(t.get('error') or f"new {t['new']} lost {t['lost']} keys stable {t['same_keys']}"))
    return '\n'.join(lines)[:950]


def equivalent(source):
    """A literal BeautifulSoup tag list is a membership test, independent of order."""
    try:
        tree=ast.parse(source)
        for node in tree.body:
            if not isinstance(node,ast.FunctionDef) or node.name!='blocks':
                continue
            for call in ast.walk(node):
                if (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute)
                        and call.func.attr=='find_all' and call.args and isinstance(call.args[0],ast.List)
                        and all(isinstance(a,ast.Constant) and isinstance(a.value,str) for a in call.args[0].elts)):
                    call.args[0].elts.sort(key=lambda a:a.value)
        return ast.dump(tree)
    except (SyntaxError,ValueError,RecursionError):
        return source


def recover(local,draft,prompt,call,seen,pipeline):
    """Regenerate the requested helper only. Rank distinct patches against the draft."""
    import plan_contract
    import sim_portfolio
    anchor=equivalent(draft)
    old=equivalent(local.old)
    known={anchor,old}
    pool=[(dict(features=plan_contract.features(draft),code=None),10.)]
    pipeline['duplicate_route']='local exhausted'
    for i,direction in enumerate(('Use the observed structural difference. Change which content is retained.',
                                  'Try a different condition for continuation boundaries.')):
        answer=call('local retry',prompt+'\nDuplicate rejected. '+direction+
                    ' Do not return the original or reorder tags. Return only the requested helper.',None,560,.7+.2*i)
        candidate=fp.patch(local.old,local.target,answer)
        if not candidate or seen(candidate) or equivalent(candidate) in known:
            continue
        known.add(equivalent(candidate))
        pool.append((dict(features=plan_contract.features(candidate),code=candidate),1.))
    pipeline['dpp_pool']=len(pool)-1
    for item,_ in sim_portfolio.diverse(pool,3):
        if item['code']:
            pipeline['duplicate_route']='local DPP'
            return item['code']
    return None


def review(result,checks,answer):
    """The evaluator owns the verdict. The model proposes the next falsifiable edit."""
    if result.get('passed'):
        return dict(conclusion='Ordered reference passed',action='keep',fix='')
    remaining=result['expected']-result['exact_entries']
    verdict=(f"Unsolved. {remaining} non-exact rows, {checks.get('extra',0)} extras, "
             f"key order {checks.get('order_ok')}.")
    answer=dict(answer)
    # Keep a useful diagnostic, but never let free text override the evaluator.
    success=r'\b(?:solved|passed|correct|successful|fixed|meets (?:all |the )?requirements|no (?:further |more )?(?:fix(?:es)?|changes?|issues?|errors?|actions?))\b'
    for field in ('conclusion','fix','alternative','complaint'):
        if re.search(success,answer.get(field,''),re.I):
            answer[field]=''
    answer['conclusion']=(verdict+' '+answer.get('conclusion','')).strip()
    if not answer.get('fix','').strip() or answer['fix'].lower().strip() in ('none','n/a','no'):
        answer['fix']='Compare continuation paths with controls.' if remaining else 'Inspect extra rows and key order.'
    return answer
