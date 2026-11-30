"""Ark Chat Completions options and receipts used by the reply generators."""


def reply_options(thinking, effort='default', search=False):
    options = {}
    if thinking is not None:
        options['thinking'] = {'type': 'enabled' if thinking else 'disabled'}
    if thinking and effort != 'default':
        options['reasoning_effort'] = effort
    if search:
        options['web_search_options'] = {}
    return options


def search_count(response):
    usage = response.get('usage')
    tools = usage.get('tool_usage') if isinstance(usage, dict) else None
    count = tools.get('web_search') if isinstance(tools, dict) else None
    return count if type(count) is int and count >= 0 else None


def search_sources(message):
    sources = {}
    for annotation in message.get('annotations') or []:
        if not isinstance(annotation, dict) or annotation.get('type') != 'url_citation':
            continue
        citation = annotation.get('url_citation')
        if isinstance(citation, dict):
            url = citation.get('url')
            if isinstance(url, str) and url.startswith(('https://', 'http://')):
                title = citation.get('title')
                sources[url] = {'url': url, 'title': title if isinstance(title, str) and title else url}
    return list(sources.values())
