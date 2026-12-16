"""Read-only loopback monitor. Never serve files from the runs directory."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent/'experiments'/'runs'
HTML = Path(__file__).with_name('dashboard.html')


def read(path):
    if path.is_symlink() or not path.is_file():
        return ''
    return path.read_text(errors='replace')


def tail(path, limit):
    if path.is_symlink() or not path.is_file():
        return []
    with path.open('rb') as stream:
        stream.seek(0,2)
        pos = stream.tell()
        chunk = b''
        while pos and chunk.count(b'\n') <= limit:
            start = max(0,pos-65536)
            stream.seek(start)
            chunk = stream.read(pos-start) + chunk
            pos = start
    return chunk.decode(errors='replace').splitlines()[-limit:]


def snapshot(name='', number=''):
    folders = sorted((d for d in ROOT.glob('*') if not d.is_symlink() and d.is_dir()
                      and ((d/'run.json').is_file() or (d/'initial.txt').is_file() and (d/'scores.jsonl').is_file())),
                     key=lambda d:d.stat().st_mtime, reverse=True)
    if not folders:
        return {'runs':[]}
    latest = (ROOT/'latest').resolve()
    folder = next((d for d in folders if d.name == name), latest if latest in folders else folders[0])
    meta = json.loads(read(folder/'run.json') or '{}')
    rows = []
    for line in tail(folder/'scores.jsonl',500) if meta.get('meta') else read(folder/'scores.jsonl').splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        row.setdefault('id', len(rows)+1)
        row.setdefault('model', 'qwen2.5-coder:7b')
        rows.append(row)
    total = meta.get('total', len(rows))
    progress = {}
    if meta.get('meta'):
        meta = {k:v for k,v in meta.items() if k!='sources'}
        progress = json.loads(read(folder/'progress.json') or '{}')
        total = rows[-1]['id'] if rows else 0
    status = 'Complete'
    if meta and not read(folder/'complete'):
        status = 'Stopped' if read(folder/'stopped') else 'Running'
        if status == 'Running':
            try:
                os.kill(meta['pid'], 0)
            except ProcessLookupError:
                status = 'Interrupted'
    current = min(total, len(rows)+int(status=='Running'))
    if meta.get('meta') and status=='Running':
        current = total+1
    if number.isdecimal() and len(number)<9 and 0 < int(number) <= current:
        current = int(number)
    prompt = read(folder/f'{current}.prompt.txt')
    notes = prompt.partition('long programs cost points.\n')[2]
    for prefix in ('Invent a new strategy.', 'Improve the best candidate', 'Diagnose the latest',
                   'Find a simpler, more accurate', 'This candidate already passes'):
        notes = notes.split('\n'+prefix)[0]
    if meta.get('meta'):
        notes = read(folder/f'{current}.notes.txt')
    return dict(progress=progress,runs=[d.name for d in folders], name=folder.name, status=status, total=total,
                meta=meta, rows=rows, current=current, notes=notes,
                log=tail(folder/'run.log',8))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get('Host') not in {f'{host}:{self.server.server_port}'
                                            for host in ('127.0.0.1', 'localhost')}:
            return self.send_error(403)
        url = urlsplit(self.path)
        if url.path == '/':
            data, mime = HTML.read_bytes(), 'text/html'
        elif url.path == '/state':
            query = parse_qs(url.query)
            data = json.dumps(snapshot(query.get('run',[''])[0], query.get('at',[''])[0])).encode()
            mime = 'application/json'
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', mime+'; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def listen(port):
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)
