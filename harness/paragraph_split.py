from typing import Any

class ParagraphSplitPlugin:
    """Split the hypothesis into two parts: one for nonempty paragraphs and another for empty paragraphs."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.options = options

    def run(self, value):
        if not isinstance(value, str):
            raise TypeError("value must be a string")
        lines = value.split('\n')
        nonempty_parts = []
        empty_parts = []
        for line in lines:
            if line.strip():
                nonempty_parts.append(line)
            else:
                empty_parts.append(line)
        return {
            'nonempty_paragraphs': '\n'.join(nonempty_parts),
            'empty_paragraphs': '\n'.join(empty_parts)
        }

def paragraph_split_plugin(context: Any, options: dict[str, Any]):
    return ParagraphSplitPlugin(context, options)
