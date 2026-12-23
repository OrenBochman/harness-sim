"""Deterministic circuit breaker for repeated agent actions and ASTs."""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib


class CircuitBreaker:
    def __init__(self, repeat_limit: int = 2, window: int = 5):
        self.repeat_limit = max(1, int(repeat_limit))
        self.window = max(2, int(window))
        self.recent = defaultdict(lambda: deque(maxlen=self.window))
        self.counts = defaultdict(int)

    def observe(self, branch, action, *, duplicate=False):
        key = hashlib.sha256(str(action).encode()).hexdigest()[:16]
        history = self.recent[branch]
        repeated = key in history
        history.append(key)
        if duplicate or repeated:
            self.counts[(branch, key)] += 1
        else:
            self.counts[(branch, key)] = 0
        blocked = self.counts[(branch, key)] >= self.repeat_limit
        return {'key': key, 'repeated': repeated, 'count': self.counts[(branch, key)],
                'blocked': blocked, 'instruction': self.hint(branch) if blocked else ''}

    def hint(self, branch):
        return ('State-change required: this branch already produced the same AST/action. '
                'Do not repeat it. Choose a different fishbone hypothesis, probe, or local edit.')
