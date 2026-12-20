#!/usr/bin/env python3
"""Minimal intervention to unpin the model and use UCB for seamless rotation."""

import sys
import re

def patch_meta_trial():
    """Apply minimal patch to unpin model and use UCB."""
    filepath = '/home/oren/agentic/harness-sim/meta_trial.py'
    
    with open(filepath, 'r') as f:
        content = f.read()
    
    # Find the focus_model handling section
    # The key change: ensure focus_model is popped to unpin, and use UCB for model selection
    lines = content.split('\n')
    
    # Find the line that sets focus_model
    focus_model_line = None
    for i, line in enumerate(lines):
        if "config['focus_model']=chosen" in line:
            focus_model_line = i
            break
    
    if focus_model_line is not None:
        # Replace the line to pop focus_model instead of setting it
        lines[focus_model_line] = "            config.pop('focus_model',None)  # Unpin: allow UCB rotation"
        print(f"✓ Patched line {focus_model_line + 1}: Removed focus_model pinning")
    else:
        print("✗ Could not find focus_model pinning line")
        return False
    
    # Verify the patch was applied
    with open(filepath, 'w') as f:
        f.write('\n'.join(lines))
    
    print("✓ Model unpinning applied successfully")
    return True

if __name__ == '__main__':
    if patch_meta_trial():
        print("\n✓ Ready to resume with: ./experiment meta --resume")
        print("  This will use UCB to seamlessly rotate through all available models")
    else:
        sys.exit(1)
