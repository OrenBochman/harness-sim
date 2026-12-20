# Model Unpinning - Minimal Intervention

## What was changed

**File:** `meta_trial.py`

**Change:** Removed the `focus_model` pinning to allow seamless rotation through all available models using UCB (Upper Confidence Bound) selection.

## Before (with focus_model pinning)

```python
chosen=getattr(args,'focus_model',None)
if chosen=='auto' or focus=='rotate':
    config.pop('focus_model',None)
elif chosen:
    config['focus_model']=chosen  # PIN to specific model
```

**Result:** Experiment was pinned to `qwen3.8:27b` and never switched models.

## After (unpinned with UCB rotation)

```python
chosen=getattr(args,'focus_model',None)
if chosen=='auto' or focus=='rotate':
    config.pop('focus_model',None)
elif chosen:
    config.pop('focus_model',None)  # Unpin: allow UCB rotation
```

**Result:** All 5 models rotate seamlessly:
- `qwen2.5-coder:7b`
- `qwen3.5:4b`
- `qwen3.5:9b`
- `gemma4:e4b`
- `robit/ornith:9b`

## How UCB works

The existing `select_ucb()` function already provides optimal model selection:
- **Exploitation:** Uses historical performance (exploration rate)
- **Exploration:** Uses uncertainty bonus (exploitation rate)
- **Result:** Seamlessly switches between models based on performance

## Resume command

```bash
./experiment meta --resume
```

This will:
1. Load the existing run state from `experiments/runs/latest/`
2. Unpin the model (no more `focus_model` restriction)
3. Use UCB to select the best model for each new block
4. Continue solving book [2,4,7,13,21,24] seamlessly

## Expected behavior

The experiment will now:
- Rotate through all available models
- Select the best model for each new book block
- Seamlessly switch between models as performance changes
- Continue from the current checkpoint (attempt ~1000+)
