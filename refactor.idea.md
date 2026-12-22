Intially, i waletnted to just use https://github.com/andnp/coursera-rl-glue rl-glue interface for my experiments.
However some other suggestions led me to consider using PettingZoo AECEnv for a more structured multi-agent environment.
and an agent 

Here is a minimal, self-contained PettingZoo AECEnv + swappable BaseAgent boilerplate that gives you the exact RL-Glue experience—separating your environment, your local Ollama LLM workers, and your swappable RL harness algorithm.

```{python}
import subprocess, requests
import numpy as np
from gymnasium import spaces
from pettingzoo import AECEnv

# 1. RL-GLUE STYLE AGENT INTERFACE (Swap any RL algo or LLM here)
class BaseAgent:
    def act(self, obs): raise NotImplementedError
    def update(self, obs, action, reward, next_obs, done): pass

class OllamaWorker(BaseAgent):
    def __init__(self, model: str, 
    role: str):
        self.model, self.role = model, role

    def act(self, obs: dict) -> str:
        prompt = f"Role: {self.role}\nTask: {obs['task']}\nCode:\n{obs['code']}\nErrors:\n{obs['error']}"
        res = requests.post("http://localhost:11434/api/generate",
                            json={"model": self.model, "prompt": prompt, "stream": False})
        return res.json()["response"]

class RLHarnessAgent(BaseAgent):
    """Wrap AgileRL (e.g., DQN/PPO) or your own custom PyTorch policy here."""
    def __init__(self, algo):
        self.algo = algo  # e.g., agilerl.algorithms.DQN(...) or custom policy

    def act(self, obs: np.ndarray) -> int:
        # Action 0: small coder, 1: big coder, 2: small tester, 3: big reviewer
        return int(self.algo.get_action(obs)[0]) if hasattr(self.algo, "get_action") else np.random.randint(4)

    def update(self, obs, action, reward, next_obs, done):
        if hasattr(self.algo, "learn"):
            self.algo.learn((obs, action, reward, next_obs, done))

# 2. PETTINGZOO TURN-BASED ENVIRONMENT
class CodeHarnessEnv(AECEnv):
    def __init__(self, task: str):
        super().__init__()
        self.possible_agents = ["harness", "small_coder", "big_coder", "tester"]
        self.task = task

    def reset(self, seed=None, options=None):
        self.agents = self.possible_agents[:]
        self.code, self.error, self.steps = "", "Not run yet", 0
        self.rewards = {a: 0.0 for a in self.agents}
        self.terminations = {a: False for a in self.agents}
        self.truncations = {a: False for a in self.agents}
        self.infos = {a: {} for a in self.agents}
        self.agent_selection = "harness"

    def observe(self, agent):
        if agent == "harness":
            # Numeric state for RL: [code_len, has_error, step_count]
            return np.array([len(self.code), float(bool(self.error)), self.steps], dtype=np.float32)
        return {"task": self.task, "code": self.code, "error": self.error}

    def step(self, action):
        agent = self.agent_selection
        self.steps += 1
        if agent == "harness":
            routes = ["small_coder", "big_coder", "tester", "small_coder"]
            self.agent_selection = routes[action]
        else:
            if "coder" in agent:
                self.code = action
                cost = -0.2 if "big" in agent else -0.05
                self.rewards["harness"] += cost
            elif agent == "tester":
                proc = subprocess.run(["python3", "-c", self.code], capture_output=True, text=True, timeout=5)
                self.error = proc.stderr
                if proc.returncode == 0:
                    self.rewards["harness"] += 1.0
                    self.terminations = {a: True for a in self.agents}
            self.agent_selection = "harness"

        if self.steps >= 12:
            self.truncations = {a: True for a in self.agents}

# 3. RL-GLUE EXPERIMENT LOOP (Swap `algo=...` without touching env or workers)
env = CodeHarnessEnv(task="Write a Python function `fib(n)` and assert fib(6) == 8.")
agents = {
    "harness": RLHarnessAgent(algo=None),  # Plug in AgileRL DQN/PPO or custom RL class here
    "small_coder": OllamaWorker("qwen2.5-coder:7b", "Write concise Python code only"),
    "big_coder": OllamaWorker("qwen2.5-coder:14b", "Fix bugs in the Python code"),
    "tester": OllamaWorker("qwen2.5-coder:7b", "Write assertions to test the code"),
}

env.reset()
prev_obs, prev_act = None, None
for agent_name in env.agent_iter():
    obs, reward, term, trunc, _ = env.last()
    if agent_name == "harness" and prev_obs is not None:
        agents["harness"].update(prev_obs, prev_act, reward, obs, term or trunc)
    if term or trunc:
        env.step(None)
        continue
    action = agents[agent_name].act(obs)
    if agent_name == "harness":
        prev_obs, prev_act = obs, action
    env.step(action)
```

## How to Use & Extend This

- Swapping RL Algorithms: Replace algo=None in RLHarnessAgent with any AgileRL agent (like DQN or PPO) or your own PyTorch class implementing get_action(obs) and learn(transition). Neither CodeHarnessEnv nor OllamaWorker needs to change.
- Adding observation_space / action_space: If you plug in a standard library like AgileRL or CleanRL, add @functools.lru_cache methods observation_space(self, agent) and action_space(self, agent) returning spaces.Box(0, 1000, shape=(3,)) and spaces.Discrete(4) for "harness".
- Safe Sandboxing: Before running untrusted LLM-generated code beyond toy functions, swap subprocess.run(["python3", ...]) for a Docker execution call or restricted sandbox.


---

Good signals are a priority in RL.

## Signal Amplification 

We can write different reward functions for an isomorphic reward process. But we get a better utility from an fn that provides the strongest signals. 

A breakdown of signal amplification 

1. Capture more factors, including penalties for the cost of opportunity and passage of time
2. Maximize the frequency to update values. Cf. TD learning vs. Monte Carlo.
3. Support reward signals from simultaneous processes with
different feedback rates lambda. Each temporally weaker signal may need a stronger boosting factor so it can compound over time as evidence accrues. Think a temporal Taylor series expansion of a Bellman function. 

Some strategies for doing this:

1. **How to solve it** skill for hierarchical self-supervised signals, feedback, and their fusion. (This document)
2. **Thinking in bets with a Bayesian counting MDP**: before committing to an action, we can bet (aka predict its success) and/or estimate expected rewards. This is initially just a Bayesian conjugate counter. 
3.  GVF generalized value functions. Temporarily extended rewards we build as features for long-horizon tasks. Think of three processes with different feedback horizons. We use eligibility traces to extract each process's credit assignment separately ( possibly deducting credit from the faster process) in an alternating series.
4. Deep learning learns its own representation but needs more samples to converge to an effective representation. We may learn this in the background using PPO or some off-policy RL


However, it also suggests that if we have a long-horizon task with infrequent rewards, then we must look for self-supervisory factors from subtasks. If these are not available, raise a flag, look for any and all such opportunities, and create them.



## The problem of bad tests. 

Writing good tests is problematic. 

- Untested code is legacy code, but tested code facilitates refactoring. (Improvement that is invariant to passing the tests)
- Maintenance costs of tests grow with lines of code.
- A bad test can invalidate code innovation before testing it. More so if we need an intervention that changes multiple files one at a time. Correlated improvements sequence.  Cf. error correction analogy.
- - Test code should be simpler than the code it tests.
- The hardest part of testing isn’t unit tests but tests that are akin to raising deep hypotheses about our code.
- Some types of tests are almost natural language specs and may be more LLM-friendly.


There are three realities we need to be aware of 
1. LLMs that make mistakes tend to code bad tests for such code.  (Let’s fix a bug and add code to catch future regressions) but in reality it is too narrow or too wide. Eg test code that fails on the current baseline code and then excludes improvements…
2. Naively giving the coder agent Test results is not a good signal. ( I don’t care about tests when they pass, only when they fail). 

Useful tests
 - can compactly indicate api expectations from a request fn
 - can test protocols via mocks. 
-  Can compactly document library usage that an LLM keeps failing.

So if we have a predictor of fn generation that is conditional on a fishbone distribution of past failures in recent calls, it can essentially recommend
The best context injections to test for 
the LLM.

** Better yet, if the LLM is provided a tester sandbox, it can use the tests to get things right. **

3. The last statement is a form of wishful thinking. A possibly flaky test shouldn’t exclude a new working candidate from being run and scored.

The last suggests a testing art of war 

There are documentation tests (don't run in our code), expectation tests (will run on our code), and contractual tests (show how two fn collaborate) 


Passing expectation tests and collaboration tests likely gives us  weak supervision-type signals we can use to learn the value fn of sub-units….

However, documentation tests are more subtle; they steer the LLM to success and don’t feature in the reward.

We might get a signal from the doc tests in this fashion … 

Give a fixture and ask for code to make the code pass.

If it succeeds, reset the context
If it fails, inject the test to the document test into the context.

Finally, the big picture on flaky tests.

Tests are disposable code that gain trust as invariants in the codebase rather than objective truth. We should consider them as soft evidence for predictions rather than binary variables.

I have pointed out that agents can easily generate unbounded datasets quickly, overwhelming the token budget. 
If we fold such data into a BNP model, then the data becomes a distribution and can be processed as distributions within the functional programming paradigm, e.g., (sample, filter, rank, summarize)

If we also treat test results as a form of BNP model, like the SIM distribution, we can use sensor fusion to combine probe distributions and other probes into more solid evidence, even when bits and pieces are flaky.

## Competing models and innovation

Harness use repetition for trial and error primarily to overcome the stochasticity inherent in an LLM. 

We have proposed to remedy this stochasticity by treating the model as sampling from a distribution within an RL agent. 

I have suggested using a very simple RL bandit and keeping it improving with incoming evidence. In fact, we could have multiple models learning in parallel. The active model is on-policy, and the rest are off-policy whenever they don’t match the winner's action. We can even take a vote and sample from majority vs. minority opinion. C.f. Bayesian treatment of multiple neural models.

However, the goal here is to learn better models and to transition to them as they gain maturity.

One idea I want to explore is to learn what fn of a code in a coding MDP is best suited to further exploration by a coding agent… when coders stop innovating, we replace beam search with DDPP deep detrimental point process to generate diverse off-policy code sequences. This solves the duplicate AST issue; however, it doesn’t converge to better code. The DDPP is not learning to generate more useful code…. Just more random. 

Later we can work on two other ideas
1. Fuzz testing in working code. 
2. Randomizing in the pattern search.
This suggests that the DPP should better serve us if it learns to randomize Boundary conditions and retrieval patterns and, better yet, if it had some attention on the query, esp. the part where the agent is told to try to fix lookup of xxx. Rather than having a simple value fn, it should learn a factored GVF and use it to place probabilistic masking for the DDPP to intervene with a factor-linked intervention. This seems like a big project, but agents retry 200+ times on one fn and, after, say, 17 tries, keep giving the same code regardless of the prompt.

Another trick here is that we can randomize patterns systematically and test them much faster than the LLM generates the code. 
Once the LLM agent stagnates, we can try a constrained DDPP and a Bayesian random search; both are much faster at innovation.

When we have such innovation, it is very likely that we have a number of competing models to try. I wanted a random search that is aware of the 4 working parsers as attractors and past failures as repulsers (a spin glass DDPP)
It is often folly to test them on the original problem, which has stagnated and will suffer from asymmetric multilevel selection bias. However, we almost certainly have already collected a forensic dataset that facilitates benchmarking in a controlled trial in under a second. 

This pattern can arise organically through trial and error, but it should be in the playbook and introduced proactively.

---

## Super Glue

Extend model RL-glue alternative to agentic LLMs with MARL

RL-glue with some extras
  - bandits & other distributional rl-algs 
  - functional programming BNP
  - llm + baml + duplicate detection + DDPP (deep detrimental point processes)
  - context engineering  
     - base-rewards for rl-llm agents token, speed
     - add remove tests into context
    - summarize BNP wrapped datasets 
  - agent optimization. 
     - configure context window, generation, cost, etc.
     - predict Expected task success * payoffs
     -   - fishbone distribution + 
  - Bayesian experiments +
  - code AST linear fn approximation + credit assignment 
  - hierarchical hurdle credit assignments (for code)
  - multi-alg race design.
  - test injection credit assignment
   - sensor fusion
   - using local decision models
  - sim messages and their credit assignment....
