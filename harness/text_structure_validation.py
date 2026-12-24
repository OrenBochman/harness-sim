from typing import Any
import re

class TextStructureValidationPlugin:
    """Validates text structure by counting structural elements and checking consistency."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.options = options

    def validate(self, text: str) -> dict[str, Any]:
        """Validate text structure and return counts and issues."""
        result = {
            'text_length': len(text),
            'word_count': len(text.split()),
            'sentence_count': max(1, len(re.findall(r'[.!?]+', text))),
            'paragraph_count': max(1, len(text.split('\n\n'))),
            'issues': []
        }

        # Check for very short sentences
        sentences = re.split(r'[.!?]+', text)
        for s in sentences:
            s = s.strip()
            if len(s) < 5 and s:
                result['issues'].append(f'short sentence: "{s}"')

        # Check for excessive paragraph count
        if result['paragraph_count'] > 20:
            result['issues'].append('excessive paragraph count')

        return result


def text_structure_validation_plugin(context: Any, options: dict[str, Any]) -> TextStructureValidationPlugin:
    return TextStructureValidationPlugin(context, options)
