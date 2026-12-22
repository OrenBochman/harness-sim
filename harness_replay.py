"""Offline replay of historical harness requests.

Extraction reads only an experiment scores ledger. Replay uses a synthetic or
current source checkout in a temporary copy and never promotes a patch. This
lets us measure whether a harness model can produce valid, test-passing diffs
before enabling it in the long-running experiment.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic
from typing import Callable

from harness_agent import HarnessImprovementLoop, HarnessPatchAgent, HarnessRequest, PatchProposal, collect_requests


def extract(scores: str | Path, output: str | Path, *, minimum: int = 1,
            limit: int = 0) -> int:
    requests = [r for r in collect_requests(scores) if r.count >= minimum]
    requests.sort(key=lambda r: (-r.count, str(r.source_attempt)))
    if limit:
        requests = requests[:limit]
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for request in requests:
            stream.write(json.dumps(asdict(request), sort_keys=True) + "\n")
    return len(requests)


def _read_requests(path: str | Path) -> list[HarnessRequest]:
    result = []
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.strip():
            result.append(HarnessRequest(**json.loads(line)))
    return result


def replay(requests_path: str | Path, repo: str | Path, output: str | Path,
           *, model: str = "qwen2.5-coder:7b", limit: int = 0,
           generator: Callable[[HarnessRequest], str] | None = None,
           test_command: tuple[str, ...] | None = None) -> int:
    """Replay requests without modifying ``repo``."""
    requests = _read_requests(requests_path)
    if limit:
        requests = requests[:limit]
    loop = HarnessImprovementLoop(repo, model=model)
    if test_command:
        loop.agent.test_command = test_command
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as stream:
        for request in requests:
            started = monotonic()
            record = dict(request_id=request.request_id, request=request.text,
                          source_attempt=request.source_attempt, count=request.count,
                          model=model)
            try:
                patch = generator(request) if generator else loop._generate(request, model)
                if not patch:
                    record.update(status="no_patch")
                else:
                    proposal = PatchProposal(request.request_id, patch)
                    ok, detail = loop.agent.check(proposal)
                    record.update(status="patch_passed" if ok else "patch_failed",
                                  detail=detail[-2000:], patch_id=proposal.patch_id)
            except Exception as exc:  # replay records failures instead of aborting the suite
                record.update(status="model_error", detail=f"{type(exc).__name__}: {exc}")
            record["seconds"] = round(monotonic() - started, 3)
            stream.write(json.dumps(record, sort_keys=True) + "\n")
            count += 1
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    ex = sub.add_parser("extract", help="Extract historical requests from scores.jsonl")
    ex.add_argument("--scores", default="experiments/runs/meta-latest/scores.jsonl")
    ex.add_argument("--output", default=".harness/historical_requests.jsonl")
    ex.add_argument("--minimum", type=int, default=1)
    ex.add_argument("--limit", type=int, default=0)
    rp = sub.add_parser("replay", help="Generate and test patches without promotion")
    rp.add_argument("--requests", default=".harness/historical_requests.jsonl")
    rp.add_argument("--repo", default=".")
    rp.add_argument("--output", default=".harness/harness_replay.jsonl")
    rp.add_argument("--model", default="qwen2.5-coder:7b")
    rp.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.command == "extract":
        print(f"extracted {extract(args.scores, args.output, minimum=args.minimum, limit=args.limit)} requests")
    else:
        print(f"replayed {replay(args.requests, args.repo, args.output, model=args.model, limit=args.limit)} requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
