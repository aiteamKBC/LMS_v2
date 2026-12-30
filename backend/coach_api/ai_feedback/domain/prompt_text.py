"""Render the training team's n8n prompt with this system's values, never leaving raw template syntax."""
import re

from coach_api.ai_feedback.domain.draft_values import _s


#: n8n expression syntax in the prompt file: {{ $('Webhook').item.json... }}
N8N_PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")


def _render_prompt(document, values):
    """Fill the prompt's n8n placeholders from this system's own values.

    The file was authored for an n8n workflow, so it refers to nodes that do
    not exist here. Each placeholder is replaced with the matching value where
    we have one, and with a plain statement of absence where we do not -- the
    prompt itself instructs the model not to invent details beyond the fields
    provided, so saying "not provided" is the honest substitution and leaves
    that instruction able to do its job. Leaving the raw {{ ... }} in place
    would instead read to the model as content.
    """
    def substitute(match):
        expression = match.group(0)
        for key, value in values.items():
            if key in expression:
                return _s(value) or "not provided"
        return "not provided"

    return N8N_PLACEHOLDER.sub(substitute, document)
