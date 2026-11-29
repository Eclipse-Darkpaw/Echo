"""
Minimal Discord flavour markdown for previews.

Escapes everything first, then wraps the common patterns in markup, so
previewed user content can never inject HTML. discord_markdown renders
inline text (mentions are handled separately by the chat segment
builder), discord_message renders whole messages: headings, subtext,
quotes, masked links and mentions as well. The results are markupsafe
Markup, safe to drop into templates with autoescaping on.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import re

from markupsafe import escape, Markup

_BOLD_ITALIC = re.compile(r'\*\*\*(.+?)\*\*\*', re.S)
_BOLD = re.compile(r'\*\*(.+?)\*\*', re.S)
_UNDERLINE = re.compile(r'__(.+?)__', re.S)
_ITALIC = re.compile(r'(?<!\*)\*([^*\n]+?)\*(?!\*)')
_STRIKE = re.compile(r'~~(.+?)~~', re.S)
_CODE = re.compile(r'`([^`\n]+?)`')
_SPOILER = re.compile(r'\|\|(.+?)\|\|', re.S)
_QUOTE = re.compile(r'^&gt; (.*)$', re.M)

def discord_markdown(value: str) -> Markup:
    """
    Render the common inline markdown into safe HTML: bold, italics,
    underline, strikethrough, inline code, spoilers and quote lines.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param value: The raw text as Discord would receive it
    :return: Safe markup for the preview stage
    """
    text = str(escape(value or ''))

    text = _BOLD_ITALIC.sub(r'<strong><em>\1</em></strong>', text)
    text = _BOLD.sub(r'<strong>\1</strong>', text)
    text = _UNDERLINE.sub(r'<u>\1</u>', text)
    text = _STRIKE.sub(r'<s>\1</s>', text)
    text = _ITALIC.sub(r'<em>\1</em>', text)
    text = _CODE.sub(r'<code>\1</code>', text)
    text = _SPOILER.sub(r'<span class="discord-spoiler">\1</span>', text)
    text = _QUOTE.sub(r'<span class="discord-quote">\1</span>', text)

    return Markup(text)

# whole messages: line level markup and mentions inside formatted lines
_LINK = re.compile(r'\[([^\]\n]+)\]\((https?://[^)\s]+|)\)')
_ROLE = re.compile(r'&lt;@&amp;(\d+)&gt;')
_USER = re.compile(r'&lt;@!?(\d+)&gt;')
_CHANNEL = re.compile(r'&lt;#(\d+)&gt;')
_TIMESTAMP = re.compile(r'&lt;t:(\d+)(?::[tTdDfFR])?&gt;')
_BLOCKS = (('# ', 'dmd-h1'), ('## ', 'dmd-h2'), ('### ', 'dmd-h3'), ('-# ', 'dmd-sub'), ('&gt; ', 'dmd-quote'))

def _inline(text: str) -> str:
    text = _LINK.sub(r'<span class="dmd-link">\1</span>', text)
    text = _CODE.sub(r'<code>\1</code>', text)
    text = _BOLD_ITALIC.sub(r'<strong><em>\1</em></strong>', text)
    text = _BOLD.sub(r'<strong>\1</strong>', text)
    text = _UNDERLINE.sub(r'<u>\1</u>', text)
    text = _STRIKE.sub(r'<s>\1</s>', text)
    text = _ITALIC.sub(r'<em>\1</em>', text)
    text = _SPOILER.sub(r'<span class="discord-spoiler">\1</span>', text)
    return text

def discord_message(value: str, mention_label=None) -> Markup:
    """
    Render a whole Discord message for previews: headings (#, ##, ###),
    subtext (-#), quotes, inline markdown, masked links and mentions, one
    block per line. Everything is escaped first, so user content can
    never inject HTML; mention labels are escaped too.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param value: The raw message text
    :param mention_label: (kind, id) -> label without the @ or #, kind is 'role', 'user' or 'channel'
    :return: Safe markup
    """
    def label(kind: str, raw_id: str) -> str:
        name = mention_label(kind, int(raw_id)) if mention_label else None
        return str(escape(name or (f'{kind}-{raw_id}')))

    lines = []
    for line in str(escape(value or '')).split('\n'):
        css = 'dmd-line'
        for prefix, block in _BLOCKS:
            if line.startswith(prefix):
                css += ' ' + block
                line = line[len(prefix):]
                break
        line = _inline(line)
        line = _ROLE.sub(lambda m: f'<span class="discord-mention">@{label("role", m.group(1))}</span>', line)
        line = _USER.sub(lambda m: f'<span class="discord-mention">@{label("user", m.group(1))}</span>', line)
        line = _CHANNEL.sub(lambda m: f'<span class="discord-mention">#{label("channel", m.group(1))}</span>', line)
        line = _TIMESTAMP.sub('<span class="dmd-time">in 30 minutes</span>', line)
        lines.append(f'<div class="{css}">{line}</div>' if line else f'<div class="{css} dmd-empty"></div>')
    return Markup(''.join(lines))
