"""Bounded per-model harness state and cost-aware block scheduling."""
from dataclasses import dataclass
from math import ceil
from statistics import median

import parser_trial as trial

Q4, Q9 = 'qwen3.5:4b', 'qwen3.5:9b'


def failure(row):
    if row['passed']:
        return 'pass'
    if row.get('done_reason') == 'length':
        return 'output cap'
    if 'error' in row:
        return row['error']
    if not row['returned']:
        return 'empty'
    if row['duplicate']:
        return 'repeat'
    if row['precision'] < row['recall']:
        return 'extra rows'
    if row['recall'] < 1:
        return 'missing keys'
    return 'definitions or order'


@dataclass
class Block:
    model: str
    number: int
    start: int
    size: int
    used: int = 0


def blocks(models, attempts, schedule, history):
    """Round robin with a fixed per-model budget, even after early yields."""
    done = dict.fromkeys(models, 0)
    number = 0
    while min(done.values()) < attempts:
        for model in models:
            remaining = attempts - done[model]
            if not remaining:
                continue
            size = attempts if schedule == 'sequential' else ceil(attempts/3)
            if schedule == 'adaptive':
                samples = [r for r in history if r['model'] == model]
                costs = [r['load_seconds'] for r in samples if r['switched']
                         and r['load_seconds'] is not None]
                if costs:
                    warm = median(max(.001, r['seconds'] - (r['load_seconds'] or 0))
                                  for r in samples)
                    # Aim for <=10% loading time. Dampen changes to the prior.
                    target = max(1, ceil(9 * median(costs) / warm))
                    size = min(2*size, max(ceil(size/2), ceil((size + target)/2)))
            number += 1
            block = Block(model, number, done[model]+1, min(size, remaining))
            yield block
            if not 1 <= block.used <= block.size:
                raise ValueError('Invalid completed block size')
            done[model] += block.used


class Controller:
    def __init__(self, policies, mode, budget, fixed_limit, adaptive):
        self.policies = policies
        self.arms = [[] for _ in policies]
        self.mode = mode
        self.budget = budget
        self.fixed_limit = fixed_limit
        self.adaptive = adaptive
        self.last = None
        self.streak = 0
        self.override = None
        self.instruction = ''
        self.pending = None

    def plan(self, history):
        arm = trial.choose(self.arms)
        index = next(i for i, a in enumerate(self.arms) if arm is a)
        # Bootstrap a new model from a working candidate in shared SIM.
        if (self.adaptive and self.mode != 'none' and not any(self.arms)
                and any('error' not in r and r['returned'] for r in history)):
            index = 1
        if self.override is not None:
            index = self.override
            self.override = None
        return self.policies[index], self.arms[index]

    def review(self, row):
        problem = failure(row)
        outcome = None
        if self.pending:
            old, score = self.pending
            outcome = dict(previous=old, changed=old != problem,
                           reward_delta=round(row['reward'] - score, 6))
            self.pending = None
        self.streak = self.streak+1 if self.last == problem else 1
        self.last = problem
        action = 'keep'
        rotate = False
        if self.adaptive and problem != 'pass' and self.streak % 3 == 0:
            if self.mode == 'full':
                self.mode = 'one'
            if problem == 'output cap':
                if not self.fixed_limit:
                    self.budget = min(1536, self.budget+256)
                self.override = 3
                self.instruction = 'Minimize output. Use a single short function, no prose.'
            elif 'error' in row:
                self.override = 2
                self.instruction = f'Check for {problem} and verify the function contract.'
            else:
                self.override = 0
                self.instruction = f'Prior attempts had this issue: {problem}. Change the algorithm.'
            rotate = self.streak >= 6
            action = f"try {self.policies[self.override][0]}, memory={self.mode}, limit={self.budget}"
            self.pending = (problem, row['reward'])
        elif self.streak == 1:
            self.instruction = ''
        return dict(problem=problem, streak=self.streak, action=action, outcome=outcome,
                    rotate=rotate)
