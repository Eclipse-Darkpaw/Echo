"""
Discord's limits in one place. Every artfight message, embed and
component goes through these guards before it is sent, so a long list
of names or a long prompt is shortened instead of making Discord refuse
the whole message (HTTP 400).

Lengths are measured the strict way (UTF-16 units, an emoji counts
twice), which is never shorter than Discord's own count.

Message and embed limits are different:
    message content         2000
    embeds per message      10, all embeds together 6000
    embed title             256      description   4096
    fields                  25       field name 256, field value 1024
    footer text             2048     author name   256
components:
    button label 80, custom id 100, select placeholder 150,
    25 options per select, option label / value / description 100,
    25 components per view (5 rows of 5 buttons, a select takes a row)

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import re

MESSAGE = 2000
EMBED_TOTAL = 6000
EMBED_TITLE = 256
EMBED_DESCRIPTION = 4096
EMBED_FIELDS = 25
FIELD_NAME = 256
FIELD_VALUE = 1024
FOOTER = 2048
AUTHOR = 256
BUTTON_LABEL = 80
CUSTOM_ID = 100
PLACEHOLDER = 150
SELECT_OPTIONS = 25
OPTION_TEXT = 100
VIEW_ITEMS = 25
EMPTY = '\u200b'          # Discord refuses empty field names and values

def length(text) -> int:
    """A text's length the strict way (UTF-16 units)."""
    return len(str(text or '').encode('utf-16-le')) // 2

def fit(text, limit: int, marker: str = '…') -> str:
    """
    A text cut to a limit, never inside a character, with a marker when
    something was cut.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param text: The text
    :param limit: The limit (strict length)
    :param marker: Appended when the text was cut
    :return: The text, at most limit long
    """
    text = str(text or '')
    if length(text) <= limit:
        return text
    budget = max(0, limit - length(marker))
    out, used = [], 0
    for char in text:
        size = 2 if ord(char) > 0xFFFF else 1
        if used + size > budget:
            break
        out.append(char)
        used += size
    return ''.join(out).rstrip() + marker

def join(parts, limit: int = FIELD_VALUE, separator: str = ', ') -> str:
    """
    Join parts (names, mentions) without passing a limit; what does not
    fit becomes "and N more".

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param parts: The pieces
    :param limit: The limit
    :param separator: Between the pieces
    :return: The joined text
    """
    parts = [str(part) for part in parts]
    out = ''
    for index, part in enumerate(parts):
        candidate = part if not out else out + separator + part
        rest = len(parts) - index - 1
        reserve = length(f' and {rest} more') if rest else 0
        if length(candidate) + reserve > limit:
            more = f' and {len(parts) - index} more'
            return out + more if out else fit(part, limit - length(more)) + more
        out = candidate
    return out

_MENTION_RE = re.compile(r'<a?:(\w+):\d+>|<(?:@[!&]?|#)\d+>')
_MARK_RE = re.compile(r'\*\*|__|~~|\|\||`+|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)')
_LINE_MARK_RE = re.compile(r'^\s*(?:-#|#{1,3}|>{1,3})\s+')

def plain_excerpt(text, limit: int = 60) -> str:
    """
    The first line of a markdown text as plain text, for places Discord
    shows without markdown (embed footers): markers and mentions go, a
    custom emoji keeps its name, cut at a word.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param text: Markdown text, for example a prompt
    :param limit: The longest excerpt (strict length)
    :return: The excerpt, empty when there is no text
    """
    line = next((line for line in str(text or '').splitlines() if line.strip()), '')
    line = _LINE_MARK_RE.sub('', line)
    line = _MENTION_RE.sub(lambda match: f':{match.group(1)}:' if match.group(1) else '', line)
    line = re.sub(r'\s+', ' ', _MARK_RE.sub('', line)).strip()
    if length(line) <= limit:
        return line
    head = fit(line, limit - 1, marker='')
    cut = head.rfind(' ')
    return (head[:cut] if cut > limit // 2 else head).rstrip(' ,;:') + '…'

def content(text) -> str | None:
    """Message content inside the limit; None for no content (Discord refuses an empty string with nothing else)."""
    text = str(text or '').strip()
    return fit(text, MESSAGE) if text else None

def embed(value):
    """
    Make an embed fit every embed limit, in place: each part on its own,
    at most 25 fields, empty field names and values filled, then the
    6000 total by shortening the last fields first, the description last.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param value: A discord.Embed
    :return: The same embed
    """
    if value is None:
        return None
    if value.title:
        value.title = fit(value.title, EMBED_TITLE)
    if value.description:
        value.description = fit(value.description, EMBED_DESCRIPTION)
    if value.footer and value.footer.text:
        value.set_footer(text=fit(value.footer.text, FOOTER), icon_url=value.footer.icon_url)
    if value.author and value.author.name:
        value.set_author(name=fit(value.author.name, AUTHOR), url=value.author.url, icon_url=value.author.icon_url)

    fields = [(field.name, field.value, field.inline) for field in value.fields]
    if len(fields) > EMBED_FIELDS:
        dropped = len(fields) - (EMBED_FIELDS - 1)
        fields = fields[:EMBED_FIELDS - 1] + [('…', f'and {dropped} more', False)]
    value.clear_fields()
    for name, text, inline in fields:
        value.add_field(name=fit(name or EMPTY, FIELD_NAME) or EMPTY,
                        value=fit(text or EMPTY, FIELD_VALUE) or EMPTY, inline=bool(inline))

    def total() -> int:
        return (length(value.title) + length(value.description)
                + sum(length(f.name) + length(f.value) for f in value.fields)
                + length(value.footer.text if value.footer else '') + length(value.author.name if value.author else ''))

    # over the total: the last fields give way first, then the description
    index = len(value.fields) - 1
    while total() > EMBED_TOTAL and index >= 0:
        field = value.fields[index]
        over = total() - EMBED_TOTAL
        value.set_field_at(index, name=field.name, value=fit(field.value, max(1, length(field.value) - over)) or EMPTY, inline=field.inline)
        index -= 1
    if total() > EMBED_TOTAL and value.description:
        value.description = fit(value.description, max(1, length(value.description) - (total() - EMBED_TOTAL)))
    return value

def embeds(values: list) -> list:
    """Several embeds for one message: at most 10, together inside the 6000 total."""
    values = [embed(v) for v in (values or [])[:10]]
    budget = EMBED_TOTAL
    out = []
    for value in values:
        size = len(value)
        if size > budget:
            break
        out.append(value)
        budget -= size
    return out

def label(text, limit: int = BUTTON_LABEL) -> str:
    """A button label."""
    return fit(text, limit) or EMPTY

def option_text(text) -> str:
    """A select option label, value or description."""
    return fit(text, OPTION_TEXT)

def message(content_text=None, embed_value=None, embed_values=None) -> dict:
    """
    The guarded keyword arguments for send() or edit(): content and embeds
    checked, None where there is nothing.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param content_text: The message text
    :param embed_value: One embed
    :param embed_values: Several embeds
    :return: kwargs with 'content' and 'embed' or 'embeds'
    """
    kwargs = {'content': content(content_text)}
    if embed_values is not None:
        kwargs['embeds'] = embeds(embed_values)
    elif embed_value is not None:
        kwargs['embed'] = embed(embed_value)
    return kwargs
