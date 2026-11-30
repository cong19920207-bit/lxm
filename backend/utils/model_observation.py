"""Correlate provider metadata for a business execution without retaining model text."""
from contextvars import ContextVar
import logging
from backend.utils.ark_reply_options import search_count

execution = ContextVar('reply_model_execution', default=None)
log = logging.getLogger(__name__)


def observe(stage, model, thinking, response, *, effort=None, search=None):
    identity = execution.get()
    if identity is None:
        return
    usage = response.get('usage')
    details = usage.get('completion_tokens_details') if isinstance(usage, dict) else None
    reasoning = details.get('reasoning_tokens') if isinstance(details, dict) else None
    log.info('model_call execution=%s version=%s stage=%s request_model=%s thinking=%s provider_model=%s '
             'reasoning_tokens=%s effort=%s web_search_enabled=%s web_search_count=%s',
             *identity, stage, model, thinking, response.get('model'), reasoning, effort, search, search_count(response))
