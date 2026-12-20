"""Graceful per-substep model hopping.

The hopper treats a useful completed turn as a Bernoulli win and prices that
chance by expected wall time (including a switch estimate). It only chooses
the next local model; the parser remains the source of truth.
"""
import random
from collections import Counter


class GracefulHopper:
    def __init__(self, models, seed=0):
        self.models = tuple(models)
        self.rng = random.Random(seed)
        self.tries = Counter()
        self.wins = Counter()
        self.seconds = Counter()
        self.switches = Counter()

    def observe(self, model, win, seconds, switched=False):
        if not model:
            return
        self.tries[model] += 1
        self.wins[model] += int(bool(win))
        self.seconds[model] += max(0.01, float(seconds or 0))
        if switched:
            self.switches[model] += 1

    def choose(self, candidates, forecast=None, current=None):
        candidates = [m for m in candidates if m]
        if not candidates:
            return current
        scored = []
        for model in candidates:
            prior = forecast(model) if forecast else {}
            prior_tries = 8.0
            prior_wins = prior_tries * float(prior.get('probability', .25) if prior else .25)
            tries = prior_tries + self.tries[model]
            wins = prior_wins + self.wins[model]
            chance = self.rng.betavariate(1 + wins, 1 + max(0, tries - wins))
            typical = (self.seconds[model] / self.tries[model]
                       if self.tries[model] else (prior.get('seconds') or 60 if prior else 60))
            switch = ((prior.get('switch') or 0) if prior and model != current else 0)
            scored.append((chance / max(1.0, typical + switch), self.rng.random(), model))
        return max(scored)[2]

