"""Bounded, plain-text diagnostics from the local CLI (never read credential files)."""

import re

_SECRET = re.compile(
    r'(?i)(\b(?:authorization|x-api-key|token|api_key|[\w-]*(?:api[_-]?key|auth[_-]?token|access[_-]?token|refresh[_-]?token|secret|password))'
    r'["\']?\s*[:=]\s*["\']?\s*(?:(?:Bearer|Basic)\s+)?)' r'[^\s"\',;}&]+|'
    r'(\b(?:Bearer|Basic)\s+)[^\s"\',;}&]+|'
    r'\b(?:sk-(?:ant-)?[\w-]{8,}|gh[pousr]_[\w-]{8,}|github_pat_[\w-]{8,}|(?:AKIA|ASIA)[A-Z0-9]{16}|'
    r'eyJ[\w-]+\.[\w-]+\.[\w-]+)\b',
)
_URL_AUTH = re.compile(r'(?i)(https?://)[^\s/@]+:[^\s/@]+@')
_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


def clean(value, limit=640):
    if not isinstance(value, str):
        return ''
    value = _ANSI.sub('', value)
    value = _URL_AUTH.sub(r'\1[已过滤]@', value)
    value = _SECRET.sub(lambda m: (m[1] or m[2] or '') + '[已过滤]', value)
    value = ''.join(c for c in value if c in '\n\t' or ord(c) >= 32).strip()
    return (value[:limit] + '…') if len(value) > limit else value


def rate_limited(value):
    return bool(re.search(r'\b429\b|rate[_ -]limit', value, re.I))
