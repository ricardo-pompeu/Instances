"""Markdown limitado e seguro: texto nunca é interpretado como HTML ou código."""

from html import escape
import re
from urllib.parse import urlsplit

INLINE = re.compile(r'`([^`\n]+)`|\[([^\]\n]+)\]\((https?://[^\s)]+)\)|\*\*([^*\n]+)\*\*|__([^_\n]+)__|\*([^*\n]+)\*')


def inline(text):
    text = ''.join(c for c in text if ord(c) >= 32 or c in '\n\t')
    result, position = [], 0
    for match in INLINE.finditer(text):
        result.append(escape(text[position:match.start()]))
        code, label, url, bold, underline_bold, italic = match.groups()
        if code is not None:
            result.append('<tt>' + escape(code) + '</tt>')
        elif url is not None:
            try:
                parsed = urlsplit(url)
                valid = parsed.hostname and parsed.username is None and parsed.password is None
            except ValueError:
                valid = False
            if valid:
                result.append('<a href="' + escape(url, quote=True) + '">' + escape(label) + '</a>')
            else:
                result.append(escape(match.group()))
        elif bold is not None or underline_bold is not None:
            result.append('<b>' + escape(bold or underline_bold) + '</b>')
        else:
            result.append('<i>' + escape(italic) + '</i>')
        position = match.end()
    result.append(escape(text[position:]))
    return ''.join(result)


def blocks(text):
    """Blocos nativos, com limite de widgets para respostas muito extensas."""
    lines = text.splitlines()
    result, paragraph, code, fence, language = [], [], [], None, ''
    def flush():
        if paragraph:
            result.append(('text', '\n'.join(paragraph), ''))
            paragraph.clear()
    for number, line in enumerate(lines):
        if len(result) >= 300 and fence is None:
            flush()
            result.append(('plain', '\n'.join(lines[number:]), ''))
            break
        marker = re.match(r'^\s{0,3}(`{3,}|~{3,})(.*)$', line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                result.append(('code', '\n'.join(code), language))
                code, fence = [], None
            else:
                code.append(line)
        elif marker:
            flush()
            fence, language = marker[1], marker[2].strip()[:60]
        elif not line.strip():
            flush()
        elif re.match(r'^#{1,6}\s+', line):
            flush()
            result.append(('heading', re.sub(r'^#{1,6}\s+', '', line).rstrip('#').strip(), ''))
        elif re.match(r'^\s*[-*+]\s+', line):
            paragraph.append('• ' + re.sub(r'^\s*[-*+]\s+', '', line))
        elif line.startswith('> '):
            flush()
            result.append(('quote', line[2:], ''))
        else:
            paragraph.append(line)
    if fence is not None:
        result.append(('code', '\n'.join(code), language))
    flush()
    return result
