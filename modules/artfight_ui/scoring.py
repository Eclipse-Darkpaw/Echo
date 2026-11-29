"""
Artfight scoring: the per server rules (submission types, bonuses,
multipliers, the character cap, collab splitting, rounding) and the
score formula, an arithmetic expression over named variables.

Pure python (no discord.py): the submission flow scores with it, the
web panel edits, explains and previews it. The defaults reproduce the
scoring Echo always used:

    ((base + shaded + background) * enemies * day_multiplier
      + friendlies * friendly_fire) * prompt_multiplier

rounded with Python's round() (halves go to the even number) and split
evenly between collab artists, the submitter keeping the remainder.

The formula only allows numbers, the variables below, + - * / and
parentheses, and min(), max(), floor(), ceil(). It is parsed into a
tree once and evaluated without eval(), so a saved formula can never
run code.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import ast
import datetime
import math
import re

from copy import deepcopy

DEFAULT_FORMULA = '((base + shaded + background) * enemies * day_multiplier + friendlies * friendly_fire) * prompt_multiplier'

DEFAULT_RULES = {
    'types': [
        {'key': 'bw_sketch', 'label': 'Black & White (Rough) Sketch', 'points': 5},
        {'key': 'color_sketch', 'label': 'Colour (Rough) Sketch', 'points': 10},
        {'key': 'bw_lineart', 'label': 'Black & White Lineart', 'points': 20},
        {'key': 'full_color', 'label': 'Full Colored', 'points': 30},
    ],
    'shaded': 10,
    'background': 20,
    'friendly_fire': 1,
    'bonus_every': 4,
    'bonus_multiplier': 2,
    'grace_minutes': 15,
    'grace_multiplier': 0.75,
    'late_multiplier': 0,
    'unrelated_multiplier': 0,
    'character_cap': 5,
    'character_cap_days': 9,
    'collab_mode': 'split',
    'rounding': 'half_even',
    'formula': DEFAULT_FORMULA,
}

VARIABLES = {
    'base': 'Points for the submission type',
    'shaded': 'The shading bonus when the piece is shaded, otherwise 0',
    'background': 'The background bonus when the piece has a background, otherwise 0',
    'enemies': 'Characters owned by members of other teams',
    'friendlies': 'Characters owned by your own team, yourself included',
    'characters': 'All characters in the piece, enemies plus friendlies',
    'friendly_fire': 'Points per friendly character',
    'day_multiplier': 'The bonus day multiplier on bonus days, otherwise 1',
    'prompt_multiplier': '1 for the current prompt, the grace, late or unrelated multiplier otherwise',
    'artists': 'Everyone who made the piece: the submitter plus collaborators',
}

FUNCTIONS = {'min': min, 'max': max, 'floor': math.floor, 'ceil': math.ceil}

ROUNDING = {
    'half_even': 'To the nearest whole number, halves to the even one (22.5 becomes 22, 23.5 becomes 24)',
    'half_up': 'To the nearest whole number, halves up (22.5 becomes 23)',
    'down': 'Always down (22.9 becomes 22)',
    'up': 'Always up (22.1 becomes 23)',
}

COLLAB_MODES = {
    'split': 'Split the score between the artists, the submitter keeps what does not divide evenly',
    'each': 'Every artist earns the full score',
}

# (key, label, kind, minimum, maximum)
NUMBERS = (
    ('shaded', 'Shading bonus', int, 0, 1000),
    ('background', 'Background bonus', int, 0, 1000),
    ('friendly_fire', 'Points per friendly character', int, 0, 1000),
    ('bonus_every', 'Bonus day interval', int, 0, 365),
    ('bonus_multiplier', 'Bonus day multiplier', float, 0, 10),
    ('grace_minutes', 'Grace period', int, 0, 120),
    ('grace_multiplier', 'Grace period multiplier', float, 0, 1),
    ('late_multiplier', 'Late submission multiplier', float, 0, 1),
    ('unrelated_multiplier', 'Unrelated art multiplier', float, 0, 1),
    ('character_cap', 'Character cap', int, 1, 50),
    ('character_cap_days', 'Days the cap applies', int, 0, 365),
)

MAX_TYPES = 25           # a Discord select holds 25 options
MAX_POINTS_PER_PIECE = 100000
FORMULA_MAX_LENGTH = 300
TOKEN_RE = re.compile(r'\s*(\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|\*\*|[()+\-*/,%]|\S)')

class FormulaError(ValueError):
    """A formula that cannot be used, with the reason in words."""

# --- the formula ---

def parse_formula(text: str) -> ast.Expression:
    """
    Parse and check a score formula.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param text: The formula
    :return: The checked expression tree
    :raise FormulaError: With the reason the formula cannot be used
    """
    text = (text or '').strip()
    if not text:
        raise FormulaError('The formula is empty')
    if len(text) > FORMULA_MAX_LENGTH:
        raise FormulaError(f'The formula is longer than {FORMULA_MAX_LENGTH} characters')
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError:
        raise FormulaError('The formula is not a valid calculation, check the brackets and operators')

    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.UAdd, ast.USub)):
            continue
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise FormulaError('Only + - * / are allowed between values')
            continue
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub)):
                raise FormulaError('Only + and - are allowed in front of a value')
            continue
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise FormulaError('Only numbers are allowed as constants')
            if abs(node.value) > 100000:
                raise FormulaError('Numbers in the formula can be at most 100000')
            continue
        if isinstance(node, ast.Name):
            if node.id not in VARIABLES and node.id not in FUNCTIONS:
                raise FormulaError(f'"{node.id}" is not a variable')
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                raise FormulaError('Only min(), max(), floor() and ceil() can be called')
            if node.keywords or not node.args:
                raise FormulaError(f'{node.func.id}() needs values between its brackets')
            if node.func.id in ('floor', 'ceil') and len(node.args) != 1:
                raise FormulaError(f'{node.func.id}() takes exactly one value')
            continue
        raise FormulaError('The formula uses something that is not allowed')

    # a function name on its own (not called) is no value
    called = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in FUNCTIONS and id(node) not in called:
            raise FormulaError(f'{node.id} must be called with brackets, like {node.id}(...)')
        if isinstance(node, ast.Name) and node.id in VARIABLES and id(node) in called:
            raise FormulaError(f'{node.id} is a variable, not something to call')
    return tree

def _evaluate(node, values: dict) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, values)
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return float(values[node.id])
    if isinstance(node, ast.UnaryOp):
        value = _evaluate(node.operand, values)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left, values), _evaluate(node.right, values)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if right == 0:
            raise FormulaError('The formula divides by zero for some submissions')
        return left / right
    if isinstance(node, ast.Call):
        args = [_evaluate(arg, values) for arg in node.args]
        return float(FUNCTIONS[node.func.id](*args) if len(args) > 1 or node.func.id in ('floor', 'ceil') else args[0])
    raise FormulaError('The formula uses something that is not allowed')

def evaluate(tree: ast.Expression, values: dict) -> float:
    """Evaluate a parsed formula with the given variable values."""
    result = _evaluate(tree, values)
    if math.isnan(result) or math.isinf(result):
        raise FormulaError('The formula gives no number for some submissions')
    return result

def tokens(text: str) -> list[dict]:
    """
    The formula as display tokens (variables, numbers, operators,
    brackets, functions), for the visual formula.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param text: The formula
    :return: [{'kind': 'var'|'num'|'op'|'open'|'close'|'func'|'comma'|'bad', 'text'}]
    """
    out = []
    for match in TOKEN_RE.finditer(text or ''):
        token = match.group(1)
        if re.fullmatch(r'\d+(?:\.\d+)?', token):
            kind = 'num'
        elif token in VARIABLES:
            kind = 'var'
        elif token in FUNCTIONS:
            kind = 'func'
        elif token in '+-*/':
            kind = 'op'
        elif token == '(':
            kind = 'open'
        elif token == ')':
            kind = 'close'
        elif token == ',':
            kind = 'comma'
        else:
            kind = 'bad'
        out.append({'kind': kind, 'text': token})
    return out

# --- the rules ---

def _slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', str(text).lower()).strip('_') or 'type'

def normalise_rules(raw: dict | None) -> dict:
    """
    Stored rules merged over the defaults, with the right types. Values
    that do not fit are replaced by the default, so a damaged file never
    stops submissions.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param raw: Stored rules (only what differs from the defaults), or None
    :return: Complete rules
    """
    rules = deepcopy(DEFAULT_RULES)
    raw = raw if isinstance(raw, dict) else {}

    types = raw.get('types')
    if isinstance(types, list) and types:
        cleaned, keys = [], set()
        for entry in types[:MAX_TYPES]:
            if not isinstance(entry, dict) or not str(entry.get('label', '')).strip():
                continue
            key = _slug(entry.get('key') or entry['label'])
            while key in keys:
                key += '_2'
            keys.add(key)
            try:
                points = max(0, min(1000, int(entry.get('points', 0))))
            except (TypeError, ValueError):
                points = 0
            cleaned.append({'key': key, 'label': str(entry['label']).strip()[:80], 'points': points})
        if cleaned:
            rules['types'] = cleaned

    for key, _label, kind, low, high in NUMBERS:
        if key in raw:
            try:
                value = kind(raw[key])
                if low <= value <= high:
                    rules[key] = value
            except (TypeError, ValueError):
                pass

    if raw.get('collab_mode') in COLLAB_MODES:
        rules['collab_mode'] = raw['collab_mode']
    if raw.get('rounding') in ROUNDING:
        rules['rounding'] = raw['rounding']
    if isinstance(raw.get('formula'), str):
        try:
            parse_formula(raw['formula'])
            rules['formula'] = raw['formula'].strip()
        except FormulaError:
            pass
    return rules

def differences(rules: dict) -> dict:
    """Only what differs from the defaults, for storing."""
    return {key: value for key, value in rules.items() if value != DEFAULT_RULES[key]}

def rules_for(repo, guild_id: int) -> dict:
    """The server's scoring rules."""
    getter = getattr(repo, 'get_scoring_rules', None)
    return normalise_rules(getter(guild_id) if getter else None)

def type_label(rules: dict, key: str | None) -> str:
    entry = next((t for t in rules['types'] if t['key'] == key), None)
    return entry['label'] if entry else 'Unknown'

def type_points(rules: dict, key: str | None) -> int:
    entry = next((t for t in rules['types'] if t['key'] == key), None)
    return entry['points'] if entry else 0

def percent(multiplier: float) -> str:
    """0.75 as '75%'."""
    value = multiplier * 100
    return f'{value:g}%'

def day_multiplier(rules: dict, prompt_day: int | None) -> float:
    """The bonus day multiplier for a prompt day (every Nth prompt), 1 otherwise."""
    every = rules['bonus_every']
    return float(rules['bonus_multiplier']) if every and prompt_day and prompt_day % every == 0 else 1.0

def prompt_kind(prompt_day: int | None, current_day: int, within_grace: bool) -> str:
    """'current', 'grace', 'late' or 'unrelated' for a submission's prompt day."""
    if prompt_day == 0:
        return 'unrelated'
    if prompt_day == current_day:
        return 'current'
    if prompt_day == current_day - 1 and within_grace:
        return 'grace'
    return 'late'

def prompt_multiplier(rules: dict, kind: str) -> float:
    return {
        'current': 1.0,
        'grace': float(rules['grace_multiplier']),
        'late': float(rules['late_multiplier']),
        'unrelated': float(rules['unrelated_multiplier']),
    }[kind]

def within_grace(rules: dict, prompt_time: datetime.time | None, now_utc: datetime.datetime | None = None) -> bool:
    """
    Whether the grace period after the latest prompt drop is still
    running. Measured from the last drop, so a prompt at 23:55 keeps its
    grace period past midnight.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: The scoring rules
    :param prompt_time: The daily prompt time (UTC), None when unset
    :param now_utc: The moment to check, now by default
    :return: True inside the grace period
    """
    if prompt_time is None or not rules['grace_minutes']:
        return False
    now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
    drop = datetime.datetime.combine(now_utc.date(), prompt_time, tzinfo=datetime.timezone.utc)
    if drop > now_utc:
        drop -= datetime.timedelta(days=1)
    return (now_utc - drop).total_seconds() / 60 <= rules['grace_minutes']

def character_cap(rules: dict, current_day: int) -> int | None:
    """The most characters allowed per piece on this day, None for no limit."""
    days = rules['character_cap_days']
    return rules['character_cap'] if days and current_day <= days else None

def round_score(value: float, mode: str) -> int:
    if mode == 'half_up':
        return int(math.floor(value + 0.5))
    if mode == 'down':
        return int(math.floor(value + 1e-9))
    if mode == 'up':
        return int(math.ceil(value - 1e-9))
    return int(round(value))

def shares(rules: dict, total: int, artists: int) -> list[int]:
    """
    What every artist of a piece earns, submitter first.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: The scoring rules
    :param total: The piece's score
    :param artists: Submitter plus collaborators
    :return: One share per artist
    """
    if artists <= 1:
        return [total]
    if rules['collab_mode'] == 'each':
        return [total] * artists
    base, remainder = divmod(total, artists)
    result = [base] * artists
    result[0] += remainder
    return result

def variables_for(rules: dict, type_key: str, shaded: bool, background: bool, enemies: int,
                  friendlies: int, kind: str, prompt_day: int | None, artists: int = 1) -> dict:
    return {
        'base': type_points(rules, type_key),
        'shaded': rules['shaded'] if shaded else 0,
        'background': rules['background'] if background else 0,
        'enemies': enemies,
        'friendlies': friendlies,
        'characters': enemies + friendlies,
        'friendly_fire': rules['friendly_fire'],
        'day_multiplier': day_multiplier(rules, prompt_day),
        'prompt_multiplier': prompt_multiplier(rules, kind),
        'artists': max(1, artists),
    }

def score(rules: dict, type_key: str, shaded: bool, background: bool, enemies: int, friendlies: int,
          kind: str, prompt_day: int | None, artists: int = 1, tree: ast.Expression | None = None) -> dict:
    """
    Score one piece and keep every step, for the bot and the explanations.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: The scoring rules
    :param type_key: The submission type
    :param shaded: Whether it is shaded
    :param background: Whether it has a background
    :param enemies: Characters from other teams
    :param friendlies: Characters from the own team
    :param kind: prompt_kind() of the submission
    :param prompt_day: The prompt day it was made for (0 for unrelated art)
    :param artists: Submitter plus collaborators
    :param tree: An already parsed formula (else rules['formula'] is parsed)
    :return: {'values', 'raw', 'rounded', 'final', 'clamped', 'shares'}
    """
    values = variables_for(rules, type_key, shaded, background, enemies, friendlies, kind, prompt_day, artists)
    raw = evaluate(tree or parse_formula(rules['formula']), values)
    rounded = round_score(raw, rules['rounding'])
    final = max(0, min(MAX_POINTS_PER_PIECE, rounded))
    return {
        'values': values, 'raw': raw, 'rounded': rounded, 'final': final,
        'clamped': final != rounded, 'shares': shares(rules, final, values['artists']),
    }

def validate(rules: dict) -> list[str]:
    """
    Problems with a set of rules, in words: the formula, the numbers and
    a trial run over every kind of submission (all types, with and
    without extras, none to six characters, every prompt situation, bonus and
    normal days, solo and collab).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: Complete rules, as normalise_rules would build them from the form
    :return: Problems, empty when the rules can be used
    """
    problems = []
    if not rules['types']:
        problems.append('There must be at least one submission type')
    if len(rules['types']) > MAX_TYPES:
        problems.append(f'At most {MAX_TYPES} submission types fit in the Discord picker')
    labels = [t['label'].strip().lower() for t in rules['types']]
    if any(not label for label in labels):
        problems.append('Every submission type needs a name')
    if len(set(labels)) != len(labels):
        problems.append('Two submission types have the same name')
    try:
        tree = parse_formula(rules['formula'])
    except FormulaError as error:
        return problems + [str(error)]

    negative = False
    for type_entry in rules['types']:
        for shaded in (False, True):
            for background in (False, True):
                for enemies in (0, 1, 2, 6):
                    for friendlies in (0, 1, 3):
                        for kind in ('current', 'grace', 'late', 'unrelated'):
                            for prompt_day in (1, rules['bonus_every'] or 1):
                                for artists in (1, 3):
                                    try:
                                        values = variables_for(rules, type_entry['key'], shaded, background, enemies,
                                                               friendlies, kind, prompt_day, artists)
                                        result = evaluate(tree, values)
                                    except FormulaError as error:
                                        return problems + [str(error)]
                                    if result > MAX_POINTS_PER_PIECE:
                                        return problems + [f'The formula can give more than {MAX_POINTS_PER_PIECE:,} points for one piece']
                                    negative = negative or result < 0
    if negative:
        problems.append('The formula gives negative points for some submissions; those would count as 0, change it so it never goes below 0')
    return problems
