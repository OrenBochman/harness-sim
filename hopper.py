"""Graceful per-substep model hopping.

The hopper treats a useful completed turn as a Bernoulli win and prices that
chance by expected wall time (including a switch estimate). It only chooses
the next local model; the parser remains the source of truth.
"""
import random
from collections import Counter
from math import log


class DiscountedBeta:
    """A recency-weighted Beta posterior with O(1) updates.

    ``decay`` is the retained mass per observation.  A half-life of 30 uses is
    therefore ``2 ** (-1 / 30)``.  Aging is lazy: only the arm being read or
    updated is touched, so the policy never scans an unbounded ledger.
    """

    def __init__(self, decay=2 ** (-1 / 30), alpha=1.0, beta=1.0, seed=0,
                 half_life=None):
        if half_life is not None:
            if float(half_life) <= 0:
                raise ValueError("half_life must be positive")
            decay = 2 ** (-1 / float(half_life))
        if not 0 < decay <= 1:
            raise ValueError("decay must be in (0, 1]")
        self.decay = float(decay)
        self.alpha = float(alpha)
        self.beta = float(beta)
        self.rng = random.Random(seed)
        self.success = Counter()
        self.failure = Counter()
        self._clock = 0
        self._seen = Counter()

    def _age(self, arm):
        elapsed = self._clock - self._seen[arm]
        if elapsed:
            factor = self.decay ** elapsed
            self.success[arm] *= factor
            self.failure[arm] *= factor
            self._seen[arm] = self._clock

    def observe(self, arm, success):
        if not arm:
            return
        self._clock += 1
        self._age(arm)
        if success:
            self.success[arm] += 1.0
        else:
            self.failure[arm] += 1.0

    def sample(self, arm):
        self._age(arm)
        return self.rng.betavariate(self.alpha + self.success[arm],
                                    self.beta + self.failure[arm])

    def mean(self, arm):
        self._age(arm)
        total = self.alpha + self.beta + self.success[arm] + self.failure[arm]
        return (self.alpha + self.success[arm]) / total

    def state(self):
        return {
            "decay": self.decay,
            "alpha": self.alpha,
            "beta": self.beta,
            "clock": self._clock,
            "success": dict(self.success),
            "failure": dict(self.failure),
            "seen": dict(self._seen),
        }

    def load_state(self, state):
        self._clock = int(state.get("clock", 0))
        self.success.update({k: float(v) for k, v in state.get("success", {}).items()})
        self.failure.update({k: float(v) for k, v in state.get("failure", {}).items()})
        self._seen.update({k: int(v) for k, v in state.get("seen", {}).items()})


class GracefulHopper:
    def __init__(self, models, seed=0):
        self.models = tuple(models)
        self.rng = random.Random(seed)
        self.tries = Counter()
        self.wins = Counter()
        self.seconds = Counter()
        self.switches = Counter()
        self.posterior = DiscountedBeta(seed=seed)

    def observe(self, model, win, seconds, switched=False):
        if not model:
            return
        self.tries[model] += 1
        self.wins[model] += int(bool(win))
        self.posterior.observe(model, bool(win))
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


class StickyHopper(GracefulHopper):
    """Sequential model hopper that makes switching an explicit decision.

    The current model gets a minimum dwell.  Afterwards a sampled
    success-per-second score must beat the incumbent by ``switch_margin``
    after charging ``switch_cost`` seconds.  Only one model is selected, so a
    caller never loads multiple large models concurrently.
    """

    def __init__(self, models, seed=0, min_dwell=3, switch_margin=0.01,
                 switch_cost=15.0, decay=2 ** (-1 / 30), half_life=None):
        super().__init__(models, seed=seed)
        self.posterior = DiscountedBeta(decay=decay, seed=seed, half_life=half_life)
        self.min_dwell = max(0, int(min_dwell))
        self.switch_margin = max(0.0, float(switch_margin))
        self.switch_cost = max(0.0, float(switch_cost))
        self.current = None
        self.dwell = 0

    def observe(self, model, win, seconds, switched=False, switch_seconds=None):
        super().observe(model, win, seconds, switched=switched)
        if switched:
            self.dwell = 1
        elif model == self.current:
            self.dwell += 1

    def _score(self, model, forecast=None):
        prior = forecast(model) if forecast else {}
        typical = (self.seconds[model] / self.tries[model]
                   if self.tries[model] else (prior.get('seconds') or 60 if prior else 60))
        return self.posterior.sample(model) / max(1.0, typical)

    def choose(self, candidates, forecast=None, current=None):
        candidates = [m for m in candidates if m]
        if not candidates:
            return current or self.current
        incumbent = current or self.current
        if incumbent not in candidates:
            incumbent = None
        if incumbent and self.dwell < self.min_dwell:
            self.current = incumbent
            return incumbent
        scored = {model: self._score(model, forecast) for model in candidates}
        if incumbent is None:
            chosen = max(scored, key=lambda model: (scored[model], self.rng.random()))
        else:
            incumbent_score = scored[incumbent]
            alternatives = {
                model: score - self.switch_cost / max(1.0, self.seconds[model] or 60)
                for model, score in scored.items() if model != incumbent
            }
            chosen = max(alternatives, key=alternatives.get) if alternatives else incumbent
            if (not alternatives or alternatives[chosen] <= incumbent_score + self.switch_margin):
                chosen = incumbent
        self.current = chosen
        return chosen

    def state(self):
        return {
            "current": self.current,
            "dwell": self.dwell,
            "tries": dict(self.tries),
            "wins": dict(self.wins),
            "seconds": dict(self.seconds),
            "switches": dict(self.switches),
            "min_dwell": self.min_dwell,
            "switch_margin": self.switch_margin,
            "switch_cost": self.switch_cost,
            "posterior": self.posterior.state(),
        }

    def load_state(self, state):
        self.current = state.get("current")
        self.dwell = int(state.get("dwell", 0))
        for name in ("tries", "wins", "seconds", "switches"):
            getattr(self, name).update(state.get(name, {}))
        posterior = state.get("posterior")
        if posterior:
            self.posterior.load_state(posterior)

