"""Run locally from the project root or browse previous experiments."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
import sys
from threading import Thread
import webbrowser

import dashboard
import sim_trial as sim


@contextmanager
def monitor(port, browser):
    if port is None:
        yield
        return
    try:
        server = dashboard.listen(port)
    except OSError:
        server = dashboard.listen(0)
    url = f'http://127.0.0.1:{server.server_port}/'
    print(f'Dashboard  {url}')
    with server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            if browser:
                webbrowser.open(url)
            yield
        finally:
            server.shutdown()
            worker.join()


def start(args):
    name = datetime.now().strftime('%Y%m%d-%H%M%S-%f') + f'-book{args.book}'
    root = dashboard.ROOT
    folder = root/name
    folder.mkdir(mode=0o700, parents=True)
    models = sim.MODEL_SETS[args.model]
    meta = dict(models=models, book=args.book, total=len(models)*args.attempts,
                schedule=args.schedule, adaptive=not args.fixed_harness,
                mode=args.memory, attempts=args.attempts, limit=args.limit, pid=os.getpid())
    (folder/'run.json').write_text(json.dumps(meta))
    with (folder/'run.log').open('x', buffering=1) as log:
        def report(message):
            line = f'{datetime.now():%H:%M:%S}  {message}'
            print(line, file=log)
            print(line, flush=True)

        link = root/('.'+name)
        link.symlink_to(name)
        link.replace(root/'latest')
        print(f'Run folder  {folder}\nFollow  tail -F {folder}/run.log')
        report(f"Book {args.book} · {meta['total']} attempts · loading reference")
        try:
            with monitor(None if args.no_web else args.port, args.open):
                sim.run(*sim.trial.load_trial(args.book), folder, args.attempts,
                        models=models, mode=args.memory, limit=args.limit, report=report,
                        schedule=args.schedule, adaptive=not args.fixed_harness)
                report('Complete. Browse results with ./experiment watch')
        except (Exception, KeyboardInterrupt) as exc:
            reason = type(exc).__name__
            if isinstance(exc, ValueError) and str(exc) in (
                    'Invalid source number', 'Empty reference', 'Invalid reference',
                    'Isolated runner self-test failed'):
                reason = str(exc)
            report(f'Stopped ({reason}). Check book number, saved reference, Bubblewrap and Ollama.')
            (folder/'stopped').write_text(reason)
            return 1
    return 0


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    run = sub.add_parser('run', help='Launch a trial and live dashboard')
    mutation = sub.add_parser('mutate', help='Probe saved winning parsers without model calls')
    mutation.add_argument('--books',default='10,14',help='Comma-separated solved book IDs')
    mutation.add_argument('--limit',type=int,default=0,help='Maximum mutations per book, 0 for all')
    mutation.add_argument('--resume',action='store_true',help='Continue the pinned mutation plan')
    lab = sub.add_parser('ddpp', help='Run an isolated token-level synthetic filter benchmark')
    lab.add_argument('--budget',type=int,default=12,help='Candidate masks per synthetic book')
    lab.add_argument('--seeds',type=int,default=10)
    lab.add_argument('--model',help='Optional Ollama model for cached next-token probabilities')
    watch = sub.add_parser('watch', help='Browse local results until Ctrl-C')
    meta = sub.add_parser('meta', help='Continuous multi-book harness experiment')
    meta.add_argument('--books', default='all', help='all or comma-separated book numbers')
    meta.add_argument('--model', choices=sim.MODEL_SETS, default='all')
    meta.add_argument('--block-seconds', type=int, default=90)
    meta.add_argument('--attempts', type=int, default=0, help='Total new attempts, 0 until stopped')
    meta.add_argument('--portfolio', action='store_true',
                      help='New study only: add a diverse SIM retrieval arm')
    meta.add_argument('--rewind',type=int,choices=range(4),
                      help='Extra helper generations for duplicate or near ASTs (0 disables)')
    meta.add_argument('--parser-tokens', choices=('trial','off'),
                      help='Compare Ollama draft, spin, multi-spin and fuzz on parser helpers')
    meta.add_argument('--collaboration', choices=('trial','off'),
                      help='Compare targeted cross-model SIM requests with independent edits')
    meta.add_argument('--learn',action='store_true',help='Enable incumbent-based adaptive function search')
    meta.add_argument('--restart-ollama',action='store_true',help='Try systemd recovery after repeated outages')
    meta.add_argument('--embed-model',help='Optional local Ollama model for batched SIM embeddings')
    meta.add_argument('--functions', action='store_true',help='Generate one helper per attempt')
    meta.add_argument('--handoff', action='store_true',help='Ask the active study to pause, then resume')
    meta.add_argument('--resume', action='store_true')
    meta.add_argument('--no-web', action='store_true')
    for cmd in (run, watch, meta):
        cmd.add_argument('--port', type=int, default=8765)
        cmd.add_argument('--open', action='store_true', help='Open in your default browser')
    run.add_argument('--book', required=True, type=int)
    run.add_argument('--model', choices=sim.MODEL_SETS, default='both')
    run.add_argument('--schedule', choices=('adaptive','blocked','sequential'), default='adaptive')
    run.add_argument('--fixed-harness', action='store_true', help='Disable failure-triggered repairs')
    run.add_argument('--memory', choices=('one','full','none'), default='one')
    run.add_argument('--limit', type=int, help='Override maximum output tokens (1–1536)')
    run.add_argument('--attempts', type=int, default=8, help='Attempts per model (default 8)')
    run.add_argument('--no-web', action='store_true')
    args = cli.parse_args()
    if args.action=='mutate':
        import mutation_trial
        if args.limit<0 or not all(n.isdecimal() for n in args.books.split(',')):
            cli.error('Use numeric book IDs and a nonnegative limit')
        try:
            return mutation_trial.run(args)
        except BlockingIOError:
            cli.error('A mutation experiment is already running')
        except Exception as exc:
            detail = str(exc) if isinstance(exc,ValueError) and str(exc).startswith(
                ('Book ', 'No saved ', 'Isolated runner')) else type(exc).__name__
            cli.error(f'Mutation experiment stopped · {detail}')
    if args.action=='ddpp':
        import ddpp
        try:
            return ddpp.benchmark(args,dashboard.ROOT/'ddpp'/datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        except (ValueError,OSError) as exc:
            cli.error(str(exc))
    if not 0 <= args.port <= 65535:
        cli.error('Invalid port')
    if args.action == 'meta':
        import meta_trial
        if args.rewind and args.parser_tokens=='off':
            cli.error('Positive --rewind requires the parser token trial')
        if args.handoff and not args.resume:
            cli.error('--handoff requires --resume')
        if args.resume and args.portfolio:
            cli.error('Resume preserves the original arms. Use --portfolio for a new study.')
        if args.attempts < 0 or args.block_seconds <= 0:
            cli.error('Invalid meta budget')
        try:
            return meta_trial.run(args, monitor)
        except BlockingIOError:
            cli.error('A meta run is already active')
        except Exception as exc:
            print(f'Meta stopped ({type(exc).__name__}). Check book numbers, references, Ollama and free disk.',file=sys.stderr)
            return 1
    if args.action == 'run':
        if args.attempts < 1 or (args.limit is not None and not 1 <= args.limit <= 1536):
            cli.error('Invalid budget')
        return start(args)
    try:
        with monitor(args.port, args.open):
            from threading import Event
            Event().wait()
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main())
