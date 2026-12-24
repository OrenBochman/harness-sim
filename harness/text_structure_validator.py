from typing import Any
import re

class TextStructureValidator:
    """Validates text structure by checking for required elements and formatting."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.options = options
        self.errors = []
        self.warnings = []

    def validate(self, text: str) -> dict[str, Any]:
        """Validate the text structure and return results."""
        self.errors = []
        self.warnings = []

        # Check for empty text
        if not text or not text.strip():
            self.errors.append("Text is empty or contains only whitespace")
            return {"valid": False, "errors": self.errors, "warnings": self.warnings}

        # Check for basic structure
        lines = text.split('\n')
        if len(lines) < 2:
            self.warnings.append("Text contains only one line")

        # Check for balanced parentheses
        paren_count = text.count('(') - text.count(')')
        if paren_count != 0:
            self.errors.append(f"Unbalanced parentheses: {paren_count} more opening than closing")

        # Check for balanced brackets
        bracket_count = text.count('[') - text.count(']')
        if bracket_count != 0:
            self.errors.append(f"Unbalanced brackets: {bracket_count} more opening than closing")

        # Check for balanced braces
        brace_count = text.count('{') - text.count('}')
        if brace_count != 0:
            self.errors.append(f"Unbalanced braces: {brace_count} more opening than closing")

        # Check for common structural issues
        if text.startswith(' ') or text.endswith(' '):
            self.warnings.append("Text has leading or trailing whitespace")

        return {"valid": len(self.errors) == 0, "errors": self.errors, "warnings": self.warnings}


def text_structure_validator(context: Any, options: dict[str, Any]):
    """Factory function for TextStructureValidator plugin."""
    return TextStructureValidator(context, options)
