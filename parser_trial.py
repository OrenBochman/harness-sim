"""Local black-box parser experiment. No production writes or model tools."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile
from time import monotonic
from urllib.request import Request, build_opener, ProxyHandler
from zipfile import ZipFile

import pyarrow.parquet as pq
from lexicon import chapters, DATA, digest

MODEL = 'qwen2.5-coder:7b'
LIMIT = 5
TASK = """Write a Python function extract(pages) for a lexicon EPUB. Infer the entry structure from the diagnostics. pages is a list in spine order of BeautifulSoup body Tags, with zero-based indices. Return a list of tuples (page_index, headword_string, definition_string) in reading order. Extract all entries with complete definitions. Omit front/back matter, navigation and duplicate entries from the index. For text use ' '.join(tag.get_text().split()) and join separate definition paragraphs with two newline characters. No files or tools. Do not hardcode page numbers, counts or synthetic class names. bs4 and re are available. Return only a complete fenced Python code block.
Anonymous diagnostics (no actual text). Tag.cN denotes a CSS class combination anonymized per book. Shapes list direct child elements. Ranges are inclusive. Counts refer to elements, not entries.
"""
TAGS = set('p div span a b i em strong br ul ol li h1 h2 h3 h4 h5 h6 article section nav dl dt dd table td tr blockquote sup sub aside'.split())


def plain(tag):
    return ' '.join(tag.get_text().split())


def diagnostics(pages):
    classes, counts, docs, starts = {}, Counter(), defaultdict(set), Counter()
    shapes, empty, links, lengths = defaultdict(Counter), Counter(), Counter(), Counter()
    occurrences = defaultdict(set)

    def kind(node):
        name = node.name if node.name in TAGS else 'other'
        cls = tuple(node.get('class', ()))
        return name + ('.c' + str(classes.setdefault(cls, len(classes))) if cls else '')

    for idx, body in enumerate(pages):
        sequence = []
        for tag in body.find_all(True):
            k = kind(tag)
            value = plain(tag)
            counts[k] += 1
            docs[k].add(idx)
            empty[k] += not value
            lengths[k] += len(value)
            links[k] += bool(tag.get('href'))
            shapes[k][tuple(kind(n) for n in tag.find_all(recursive=False)[:5])] += 1
            if tag.name in ('p','li','dt','dd','h1','h2','h3','h4','td'):
                if len(sequence) < 5:
                    sequence.append(k + ('' if value else '(empty)'))
                if value:
                    occurrences[value].add((idx, k))
        starts[tuple(sequence)] += 1
    lines = [f'{len(pages)} documents. Common elements:']
    for k, n in counts.most_common(18):
        indices = docs[k]
        shape = ','.join(shapes[k].most_common(1)[0][0]) or '-'
        lines.append(f'{k} n={n} docs={len(indices)} range={min(indices)}..{max(indices)} '
                     f'empty={empty[k]} mean_chars={lengths[k]//n} href={links[k]} children={shape}')
    lines.append('First block patterns (including empty blocks):')
    lines.extend(f'{n} docs: {" ".join(pattern)}' for pattern,n in starts.most_common(8))
    repeated = Counter()
    for positions in occurrences.values():
        if len(positions) == 2:
            (i, a), (j, b) = sorted(positions)
            if i != j:
                repeated[a,b] += 1
    lines.append('Equal nonempty block text occurring twice across documents:')
    lines.extend(f'{a} -> {b}: {n}' for (a,b),n in repeated.most_common(8))
    return '\n'.join(lines)


# Run model code in a disposable namespace with no project, home, network
# or reference answers. Only the in-memory HTML and the submission go in.
WORKER = """
import sys, json, bs4, re, contextlib, io
code, html, contract = json.load(sys.stdin)
pages = [bs4.BeautifulSoup(s,'html.parser').body for s in html]
try:
    with contextlib.redirect_stdout(io.StringIO()):
        scope = dict(bs4=bs4,re=re,BeautifulSoup=bs4.BeautifulSoup,Tag=bs4.Tag)
        exec(compile(code, '<candidate>', 'exec'), scope)
        value = scope['extract'](pages)
        if value is None:
            kind = 'none'
            raise TypeError
        if contract=='list' and not isinstance(value,list):
            kind = 'list'
            raise TypeError
        if contract=='generator' and not isinstance(value,type((x for x in ()))):
            kind = 'generator'
            raise TypeError
        rows = list(value)
        for row in rows:
            if isinstance(row,(tuple,list)) and len(row)==3:
                if isinstance(row[0],bs4.Tag):
                    kind = 'tag'
                    raise TypeError
                if callable(row[0]):
                    kind = 'method'
                    raise TypeError
    print(json.dumps(rows))
except BaseException as exc:
    tb = exc.__traceback__
    line = 0
    while tb:
        if tb.tb_frame.f_code.co_filename=='<candidate>':
            line = tb.tb_lineno
        tb = tb.tb_next
    print(json.dumps({'error': type(exc).__name__, 'line':line, 'kind':globals().get('kind','')}))
"""
ERRORS = set('SyntaxError IndentationError ValueError AttributeError IndexError KeyError NameError TypeError ImportError ModuleNotFoundError UnboundLocalError StopIteration'.split())


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (100, 101))
    resource.setrlimit(resource.RLIMIT_AS, (512*1024**2,)*2)
    resource.setrlimit(resource.RLIMIT_FSIZE, (8*1024**2,)*2)
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))


# Process-local counter lets an attempt include setup, screening and transfers.
executions = 0


def execute(code, html, *, diagnostic=None,contract=None):
    global executions
    executions += 1
    base = Path(sys.base_prefix)
    import bs4
    site = Path(bs4.__file__).resolve().parents[1]
    cmd = ['bwrap','--unshare-all','--die-with-parent','--new-session','--clearenv',
           '--ro-bind','/usr','/usr','--ro-bind','/lib','/lib','--ro-bind','/lib64','/lib64',
           '--ro-bind',str(base),'/runtime','--dev','/dev','--tmpfs','/tmp',
           '--chdir','/tmp','--setenv','PYTHONPATH','/deps']
    for package in ('bs4', 'soupsieve', 'typing_extensions.py'):
        cmd += ['--ro-bind',str(site/package),'/deps/'+package]
    cmd += ['--','/runtime/bin/python3','-B','-S','-c',WORKER]
    with tempfile.TemporaryFile() as output:
        try:
            proc = subprocess.run(cmd, input=json.dumps([code,html,contract]).encode(), stdout=output,
                                  stderr=subprocess.DEVNULL, timeout=180, preexec_fn=limits)
            output.seek(0)
            if proc.returncode:
                return 'worker failure'
            result = json.load(output)
        except subprocess.TimeoutExpired:
            return 'timeout'
        except (ValueError, RecursionError):
            return 'invalid output'
    if isinstance(result, dict):
        error = result.get('error')
        if diagnostic is not None:
            line,kind = result.get('line'),result.get('kind')
            diagnostic.update(line=line if type(line) is int and 0<line<=code.count('\n')+1 else 0,
                              kind=kind if kind in ('none','tag','method','list','generator') else '')
        if not isinstance(error,str):
            return 'candidate exception'
        return error if isinstance(error,str) and error in ERRORS else 'candidate exception'
    return result if isinstance(result, list) else "invalid output"


def score(rows, expected, page_count):
    if isinstance(rows, str):
        return dict(error=rows, passed=False)
    if not isinstance(rows,list) or not all(
            isinstance(r,list) and len(r)==3 and type(r[0]) is int and
            all(isinstance(s,str) for s in r[1:]) for r in rows):
        return dict(error='invalid tuple format',passed=False)
    targets = {(i,w):d for i,w,d in expected}
    keys = {(i,w) for i,w,d in rows}
    matched = keys & targets.keys()
    occurrences = (Counter((i,w) for i,w,_ in rows) & Counter((i,w) for i,w,_ in expected)).total()
    return dict(expected=len(expected), returned=len(rows),
                nonempty=sum(bool(w.strip() and d.strip()) for i,w,d in rows),
                distinct_headwords=len({r[1] for r in rows}),
                matching_headwords=len({r[1] for r in rows} & {r[1] for r in expected}),
                metric_version='occurrence-v2', correct_page_and_word=len(matched),
                matched_occurrences=occurrences, distinct_expected_keys=len(targets),
                distinct_key_recall=len(matched)/max(1,len(targets)),
                distinct_key_precision=len(matched)/max(1,len(keys)),
                exact_entries=sum((Counter(map(tuple,rows)) & Counter(expected)).values()),
                invalid_page=sum(not 0 <= i < page_count for i,w,d in rows),
                passed=list(map(tuple,rows))==expected)


def request(prompt, seed=42, temperature=0.2, *, model=MODEL, limit=900, think=None, logprobs=False, continuation=False, schema=None):
    body = dict(model=model, prompt=prompt, stream=False, keep_alive='15m',
                options=dict(temperature=temperature,seed=seed,num_ctx=4096,num_predict=limit))
    if schema is not None:
        body['format'] = schema
    if continuation:
        body['raw'] = True
        body['options']['stop'] = ['\ndef ', '\nclass ', '```', '\n# ']
    if logprobs:
        body.update(logprobs=True,top_logprobs=10)
    if think is not None:
        body["think"] = think
    req = Request('http://127.0.0.1:11434/api/generate', json.dumps(body).encode(),
                  {'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(req,timeout=600) as response:
        data = json.load(response)
    metrics = {k:data.get(k) for k in
                              ('prompt_eval_count','eval_count','total_duration','done_reason','load_duration')}
    if logprobs:
        metrics['logprobs'] = data.get('logprobs') or []
    return data['response'],metrics


ARMS = 4
BUDGET = 16


def reward(result):
    """Weighted F1 scores, reserving the final 5% for exact order."""
    if result['passed']:
        return 1.0
    if 'error' in result:
        return 0.0
    matches = (0.15 * result['matching_headwords'] +
               0.25 * result['correct_page_and_word'] +
               0.55 * result['exact_entries'])
    return 2 * matches / (result['expected'] + result['returned'])


def choose(arms):
    for arm in arms:
        if not arm:
            return arm
    exploration = 2 * math.log(sum(map(len, arms)))
    return max(arms, key=lambda arm: sum(r['reward'] for r in arm) / len(arm)
               + math.sqrt(exploration / len(arm)))


def propose(base, arms, attempt):
    arm = choose(arms)
    number = next(i for i, a in enumerate(arms, 1) if a is arm)
    prompt = base + '\nStart your code with a one-line # comment describing your strategy.'
    if not arm:
        prompt += '\nInvent a different parsing strategy from all previous strategies. Think independently.'
        for other in arms:
            if other:
                prompt += '\nPrevious strategy: ' + other[0]['strategy']
        temperature = 0.85
        parent = None
    else:
        best = max(reversed(arm), key=lambda r: r['reward'])
        parent = best['attempt']
        prompt += '\nBest submission in this strategy:\n' + best['code']
        prompt += '\nAutomated results for this strategy (higher reward is better):'
        for r in arm:
            prompt += '\n' + json.dumps(dict(attempt=r['attempt'], strategy=r['strategy'],
                                             reward=r['reward'], **r['result']))
        prompt += (f'\nImprove attempt {parent}. Try a different approach if stuck. '
                   'Avoid repeating previous code. Return full Python only.')
        temperature = 0.45 if best['reward'] else 0.9
    return arm, prompt, dict(arm=number, parent=parent, seed=41+attempt, temperature=temperature)


def run(pages, expected, folder, bandit=False):
    base = TASK + diagnostics(pages)
    html = ['<body>'+body.decode_contents()+'</body>' for body in pages]
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    (folder/'initial.txt').write_text(base)
    history, last = [], ''
    arms = [[] for _ in range(ARMS)]
    seen = set()
    for attempt in range(1, (BUDGET if bandit else LIMIT)+1):
        prompt = base
        metadata = {}
        if bandit:
            arm, prompt, metadata = propose(base, arms, attempt)
            (folder/f'prompt-{attempt}.txt').write_text(prompt)
        elif history:
            prompt += '\nPrevious submission:\n'+last+'\nAutomated test history:\n'
            prompt += json.dumps(history)+'\nRevise your solution to pass. Return full Python only.'
        started = monotonic()
        answer, usage = (request(prompt, metadata['seed'], metadata['temperature'])
                         if bandit else request(prompt))
        match = re.search(r'```(?:python|py)?\s*\n(.*?)```',answer,re.S|re.I)
        last = (match[1] if match else answer).strip()
        (folder/f'attempt-{attempt}.txt').write_text(last)
        result = score(execute(last,html),expected,len(pages))
        if bandit:
            strategy = last.partition('\n')[0][:160] if last.startswith('#') else 'unspecified'
            source = '\n'.join(line for line in last.splitlines()
                               if line.strip() and not line.lstrip().startswith('#'))
            fingerprint = hashlib.sha256(source.encode()).hexdigest()
            metadata.update(reward=reward(result), duplicate=fingerprint in seen, sha256=fingerprint)
            seen.add(fingerprint)
            arm.append(dict(attempt=attempt, code=last, strategy=strategy,
                            result=result, reward=metadata['reward']))
            metadata.update(pulls=len(arm), mean_reward=sum(r['reward'] for r in arm)/len(arm))
        history.append(result)
        report = dict(attempt=attempt, seconds=round(monotonic()-started,2), **usage, **metadata, **result)
        with (folder/'scores.jsonl').open('a') as log:
            print(json.dumps(report),file=log)
        print(json.dumps(report),flush=True)
        if result['passed']:
            break


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--book',type=int,required=True)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--bandit', action='store_true', help='Explore Qwen strategies with UCB1')
    args = cli.parse_args()
    pages, expected = load_trial(args.book)
    run(pages,expected,args.output,bandit=args.bandit)


def load_trial(number):
    test = execute("def extract(pages): return [(0, 'a', pages[0].get_text())]",['<body>b</body>'])
    if test != [[0,'a','b']]:
        raise ValueError('Isolated runner self-test failed')
    books = sorted((DATA/'ingest').glob('*.[eE][pP][uU][bB]'))
    if not 1 <= number <= len(books):
        raise ValueError('Invalid source number')
    path = books[number-1]
    reference = DATA/'wiki'/digest(path)/'entries.parquet'
    if reference.is_symlink() or reference.parent.is_symlink():
        raise ValueError('Invalid reference')
    with ZipFile(path) as book:
        docs = list(chapters(book,keep_links=True))
    indices = {name:i for i,(name,_) in enumerate(docs)}
    table = pq.ParquetFile(reference).read(columns=['member','headword','definition'])
    expected = [(indices[r['member']],r['headword'],r['definition']) for r in table.to_pylist()]
    if not expected:
        raise ValueError('Empty reference')
    return [b for _,b in docs], expected


if __name__ == '__main__':
    os.umask(0o077)
    main()
