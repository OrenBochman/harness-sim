from typing import Any

class HypothesisSplitPlugin:
    """Split a single hypothesis into two separate hypotheses."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.options = options

    def run(self, value):
        # Split the hypothesis into two separate hypotheses.
        if isinstance(value, str):
            parts = value.split(".")
            if len(parts) >= 2:
                return f"{parts[0]}. {parts[1]}"
            return value
        return value

def hypothesis_split_plugin(context: Any, options: dict[str, Any]):
    return HypothesisSplitPlugin(context, options)
