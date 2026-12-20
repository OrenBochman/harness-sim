"""A text-free, counted DOM for a book. Never retain BS nodes between scans."""
from collections import Counter, defaultdict
import re

from bs4 import BeautifulSoup
from structural import TAGS, plain


def label(node,classes):
    name = node.name if node.name in TAGS else 'other'
    # Same traversal and numbering as parser_trial.diagnostics.
    values = tuple(node.get('class',()))
    return name + ('.c'+str(classes.setdefault(values,len(classes))) if values else '')


def labels(nodes,classes):
    # diagnostics previews the first five children before descending.
    for node in nodes:
        yield label(node,classes)
        for child in node.find_all(True,recursive=False,limit=5):
            label(child,classes)


def runs(seq,max_period=6):
    """Nonoverlapping, local, primitive tandem runs. Never bridge a gap."""
    i=0
    while i<len(seq):
        best=(1,1)
        for width in range(1,min(max_period,(len(seq)-i)//2)+1):
            unit=seq[i:i+width]
            end=i+width
            if seq[end:end+width]!=unit:
                continue
            # A period that is itself a repetition adds no information.
            if any(width%k==0 and unit==unit[:k]*(width//k) for k in range(1,width)):
                continue
            while seq[end:end+width]==unit:
                end+=width
            if end-i>best[0]:
                best=(end-i,width)
        length,width=best
        yield i,seq[i:i+width],length//width
        i+=length


def xpath(path):
    parts=[]
    for token in path[1:]:
        tag,_,alias=token.partition('.')
        parts.append(tag+(f"[@class='{alias}']" if alias else ''))
    return './'+'/'.join(parts) if parts else '.'


def scan(pages,expected):
    classes={}
    wanted=defaultdict(set)
    for page,w,_ in expected:
        wanted[page].add(plain(w))
    paths=Counter()
    matches=Counter()
    summaries=Counter()
    positions=defaultdict(lambda: [Counter(),Counter()])
    signatures={}
    descriptions={}
    layouts=Counter()
    examples={}
    patterns={}
    for page,body in enumerate(pages):
        nodes=[body,*body.find_all(True)]
        names={id(body):'body'}
        names.update((id(node),name) for node,name in zip(nodes[1:],labels(nodes[1:],classes)))
        route={id(body):('body',)}
        children=defaultdict(list)
        aligned=set()
        for node in nodes[1:]:
            parent=id(node.parent)
            children[parent].append(id(node))
            path=route[parent]+(names[id(node)],)
            route[id(node)]=path
            paths[path]+=1
            if node.name in TAGS and node.name not in ('body','section','article','ul','ol','dl','table'):
                if plain(node.get_text()) in wanted[page]:
                    aligned.add(id(node))
                    matches[path]+=1
        # Intern structural subtrees, then collapse identical consecutive shapes.
        # Repetition counts are measured separately on the original sibling list.
        shape={}
        for node in reversed(nodes):
            key=id(node)
            ids=children.get(key,[])
            tokens=[names[t] for t in ids]
            if len(tokens)>=2:
                for j,token in enumerate(tokens):
                    positions[route[key]][j%2][token]+=1
            for pos,unit,count in runs(tokens):
                if count<2:
                    continue
                group=(route[key],tuple(unit))
                stats=patterns.setdefault(group,dict(repeats=0,runs=0,pages=0,first_page=page,
                            first_child=pos+1,last_page=-1,max_run=0,offsets=Counter(),hits=[0]*len(unit)))
                stats['repeats']+=count
                stats['runs']+=1
                stats['max_run']=max(stats['max_run'],count)
                if stats['last_page']!=page:
                    stats['pages']+=1
                    stats['last_page']=page
                stats['offsets'][pos%len(unit)]+=count
                for j in range(len(unit)):
                    stats['hits'][j]+=sum(t in aligned for t in ids[pos+j:pos+count*len(unit):len(unit)])
            child_shapes=[shape[t] for t in ids]
            groups=[(tuple(fragment),times) for _,fragment,times in runs(child_shapes)]
            # Exact keys prevent clipping the displayed tree from merging distinct shapes.
            identity=(names[key],tuple(groups))
            if identity not in signatures:
                number=len(signatures)
                signatures[identity]=number
                parts=[]
                for fragment,times in groups[:10]:
                    text=' '.join(descriptions[x] for x in fragment)
                    parts.append(f'({text})×{times}' if times>1 else text)
                if len(groups)>10:
                    parts.append(f'…{len(groups)-10} more groups')
                display=names[key]+('['+' '.join(parts)+']' if parts else '')
                descriptions[number]=display if len(display)<=550 else display[:549]+'…'
            shape[key]=signatures[identity]
            if ids:
                summaries[(route[key],shape[key])]+=1
        layouts[shape[id(body)]]+=1
        examples.setdefault(shape[id(body)],page)
    def describe(item):
        (path,unit),stats=item
        offsets=stats['offsets']
        period=len(unit)
        hint=None
        if len(offsets)==1:
            phase=next(iter(offsets))
            hint=[f'{tag}:nth-child({period}n+{(phase+j)%period+1})' for j,tag in enumerate(unit)]
        odd,even=positions[path]
        return dict(parent=' > '.join(path),sequence=list(unit),period=period,
                    odd=odd.most_common(4),even=even.most_common(4),siblings=odd.total()+even.total(),
                    css=' + '.join(unit),xpath=[xpath(path+(tag,)) for tag in unit],
                    phase_css=hint,**{k:v for k,v in stats.items() if k!='offsets'})
    ordered=sorted(patterns.items(),key=lambda x:(-int(len(x[0][1])>1),-sum(x[1]['hits']),-x[1]['repeats']))
    return dict(pages=len(pages),nodes=paths.total(),classes=len(classes),
        distinct_paths=len(paths),patterns=[describe(item) for item in ordered[:64]],
        pattern_count=len(patterns),
        trees=[dict(count=n,first_page=examples[k],tree=descriptions[k]) for k,n in layouts.most_common(8)],
        subtrees=[dict(path=' > '.join(k),tree=descriptions[shape],count=n) for (k,shape),n in summaries.most_common(24)],
        paths=[dict(css=' > '.join(k),xpath=xpath(k),count=n,aligned=matches[k])
               for k,n in sorted(paths.items(),key=lambda item:(-matches[item[0]],-item[1]))[:80]])


def brief(report):
    lines=['Anonymous DOM. cN = local class combination, never a literal class.']
    for p in report['patterns'][:3]:
        lines.append(f"{p['parent']} [{p['css']}] ×{p['repeats']} across {p['pages']} pages, "
                     f"longest {p['max_run']}, label hits {p['hits']}.")
    if report['trees']:
        lines.append(report['trees'][0]['tree'][:200])
    return '\n'.join(lines)[:560]


def detail(report,arg):
    topic,_,start=arg.strip().partition(' ')
    if topic not in ('patterns','trees','subtrees','paths'):
        return brief(report)
    offset=int(start) if start.isdecimal() and len(start)<=5 else 0
    return report[topic][offset:offset+(2 if topic!='paths' else 6)]


def selector(pages,expected,css):
    """Query an anonymous mirror. No mutation or selector interpolation of raw attributes."""
    atom=r'(?:'+'|'.join(sorted(TAGS|{'other'}))+r')(?:\.c[0-9]{1,6})?(?::(?:first-child|last-child|nth-(?:child|of-type)\((?:odd|even|[1-9][0-9]{0,3}|[1-6]n\+[1-6])\)))?'
    if not isinstance(css,str) or len(css)>140 or not re.fullmatch(atom+r'(?:(?:\s*[>+~]\s*|\s+)'+atom+r'){0,7}',css.strip()):
        return {'error':'Expected anonymous tags, .cN, sibling, child, descendant or position selectors'}
    classes={}
    wanted=defaultdict(set)
    for page,w,_ in expected:
        wanted[page].add(plain(w))
    count=covered=0
    hits=set()
    for i,body in enumerate(pages):
        mirror=BeautifulSoup('<body></body>','html.parser')
        copies={id(body):mirror.body}
        originals={id(mirror.body):body}
        nodes=body.find_all(True)
        for node,token in zip(nodes,labels(nodes,classes)):
            name,_,alias=token.partition('.')
            copy=mirror.new_tag(name)
            if alias:
                copy['class']=[alias]
            copies[id(node.parent)].append(copy)
            originals[id(copy)]=node
            copies[id(node)]=copy
        found=mirror.select(css.strip())
        count+=len(found)
        covered+=bool(found)
        for copy in found:
            original=originals[id(copy)]
            for candidate in (original,original.find(True)):
                if candidate:
                    w=plain(candidate.get_text())
                    if w in wanted[i]:
                        hits.add((i,w))
        mirror.decompose()
    return dict(matches=count,pages=covered,matching_keys=len(hits))


def pair_candidate(report):
    """Infer a local class pair from repeated consecutive paragraphs on each page."""
    for p in report['patterns']:
        unit=p['sequence']
        if (p['period']==2 and all(t.startswith('p.c') for t in unit)
                and unit[0]!=unit[1] and p['hits'][0]>p['hits'][1]):
            return """def extract(pages):
    rows=[]
    for i,page in enumerate(pages):
        for parent in [page]+page.find_all(True):
            elements=parent.find_all(True,recursive=False)
            if len(elements)<4:
                continue
            labels=[tuple(t.get('class',())) if t.name=='p' else () for t in elements]
            j=0
            while j+3<len(labels):
                a,b=labels[j:j+2]
                if not a or not b or a==b or labels[j+2:j+4]!=[a,b]:
                    j+=1
                    continue
                while labels[j:j+2]==[a,b]:
                    word,text=[' '.join(t.get_text().split()) for t in elements[j:j+2]]
                    if word and text:
                        rows.append((i,word,text))
                    j+=2
    return rows"""
