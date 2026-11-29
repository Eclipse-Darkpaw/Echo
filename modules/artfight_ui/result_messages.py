"""
Result messages: the daily standings, the final scores and the hall of
fame, built from per server templates with {{placeholders}}.

Pure python (no discord.py) so the cog and the web panel share one
renderer: the cog turns the rendered parts into messages and embeds, the
panel previews exactly the same text. The defaults reproduce the
messages Echo posted before templates existed.

Template rules: {{name}} is replaced by its value, unknown names are
refused when saving. Lists (the standings, member podiums) come from
their own line templates, so any number of teams and members works.
An empty hall of fame section is left out.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import datetime
import re

from collections import Counter
from dataclasses import dataclass

from . import limits

PLACEHOLDER_RE = re.compile(r'\{\{\s*([a-z0-9_]+)\s*\}\}')
LOOSE_PLACEHOLDER_RE = re.compile(r'\{\{\s*([^{}]*?)\s*\}\}')
TEAM_SLOT_RE = re.compile(r'^team([1-9])_(name|mention|score)$')

MESSAGE_LIMIT = 2000

def discord_length(text: str) -> int:
    """A text's length as Discord's limits count it, the strict way (see limits.py)."""
    return limits.length(text)

def fit(text: str, limit: int) -> str:
    """Cut a text to a Discord limit (strictly measured), never inside a character, no marker."""
    return limits.fit(text, limit, marker='')
EMBED_TITLE_LIMIT = 256
EMBED_DESCRIPTION_LIMIT = 4096
MEDALS = ('🥇', '🥈', '🥉')

VARIABLES = {
    'points_name': 'What points are called',
    'role_mention': 'The artfight role as a mention, empty when no role is set',
    'team_count': 'How many teams there are',
    'total_points': 'All teams\' points added up',
    'year': 'The year the artfight ends',
    'standings': 'The ranked team list, one line per team, written with the team line template',
    'rank': 'The team\'s place: 1, 2, 3 and so on',
    'medal': '🥇, 🥈 and 🥉 for the top three, then 4., 5. and so on',
    'team_name': 'The team\'s name',
    'team_mention': 'The team role as a mention',
    'score': 'The team\'s points',
    'behind': 'Points behind the leading team, 0 for the leader',
    'members': 'How many members the team has',
    'leader_name': 'The leading team\'s name',
    'leader_mention': 'The leading team\'s role as a mention',
    'leader_score': 'The leading team\'s points',
    'lead': 'Points between the first and the second team',
    'winner_name': 'The winning team\'s name',
    'winner_mention': 'The winning team\'s role as a mention',
    'winner_score': 'The winning team\'s points',
    'runner_up_name': 'The second team\'s name',
    'runner_up_mention': 'The second team\'s role as a mention',
    'runner_up_score': 'The second team\'s points',
    'margin': 'Points between the winner and the runner-up',
    'result': 'The winner text, or the tie text when the top two are tied',
    'tie_score': 'The points the tied teams share',
    'tied_teams': 'The tied teams as mentions, for example @Sun and @Moon',
    'team1_name': 'team1_name, team1_mention, team1_score: the team in 1st place. team2_... is 2nd, up to team9_...',
    'mention': 'The member as a mention (this pings them)',
    'name': 'The member\'s display name',
    'id': 'The member\'s Discord id',
    'most_active_teams': 'The team(s) that made the most pieces, as mentions; ties are all named',
    'most_active_teams_pieces': 'How many pieces {{most_active_teams}} made (a collab counts once)',
    'solo_attacks': 'The highest scoring attack(s) made alone, one line each: the title as a link to the image, the artist and the points',
    'solo_points': 'How many points the best solo attack scored',
    'biggest_collab_title': 'The title of the collab made by the most artists',
    'biggest_collab_url': 'The link to that collab\'s image',
    'biggest_collab_artist_count': 'How many artists made {{biggest_collab_title}}',
    'popular_prompt_day': 'The prompt day that got the most pieces',
    'popular_prompt': 'The prompt of that day',
    'popular_prompt_pieces': 'How many pieces were made for that prompt (a collab counts once)',
    'total_submissions': 'All pieces submitted, a collab counts once',
    'collab_count': 'How many of those pieces were collabs',
    'total_points_earned': 'All points earned with submissions',
    'members_first_day': 'Members on day 1 (counted when the day 2 prompt dropped)',
    'members_last_day': 'Members at the end',
    'members_joined_later': 'Members who joined after day 1',
}

COMMON = ('points_name', 'role_mention', 'team_count', 'total_points', 'year')
TEAM_LINE = ('rank', 'medal', 'team_name', 'team_mention', 'score', 'behind', 'members', 'points_name')
WINNER = ('winner_name', 'winner_mention', 'winner_score', 'runner_up_name', 'runner_up_mention', 'runner_up_score', 'margin')
# The hall of fame rankings. Every ranking has a placeholder for who (written
# with the member template, ties are all named) and one for the number,
# named after it with the unit: {{top_scorers}} - {{top_scorers_points}}.
# Per team the place comes first: {{top_scorers_2}} - {{top_scorers_2_points}}.
#   stat key (collect_hall_of_fame): (who, unit, over all teams, per team place, the number)
RANKINGS = {
    'most_submissions': ('top_submitters', 'pieces',
                         'Who made the most pieces, over all teams',
                         'on the team for making the most pieces',
                         'How many pieces {who} made (a collab counts for each of its artists)'),
    'most_points': ('top_scorers', 'points',
                    'Who earned the most points, over all teams',
                    'on the team for earning the most points',
                    'How many points {who} earned (the artists of a collab split its points)'),
    'most_attacked': ('most_attacked', 'attacks',
                      'The victim attacked the most, over all teams: their characters are in the most pieces of other teams',
                      'on the team for being attacked the most',
                      'How many times {who} was attacked (a collab counts once)'),
    'most_points_received': ('most_scored_on', 'points',
                             'The victim worth the most points to their attackers, over all teams',
                             'on the team for being worth the most points to their attackers',
                             'How many points the attacks on {who} scored together'),
}
PLACES = {1: '1st', 2: '2nd', 3: '3rd'}

def ranking_names(stats: tuple[str, ...], places: bool = False) -> tuple[str, ...]:
    """The placeholders of rankings, over all teams or per team (places 1 to 3)."""
    names = []
    for stat in stats:
        who, unit = RANKINGS[stat][:2]
        for slot in ([f'{who}_{place}' for place in PLACES] if places else [who]):
            names += [slot, f'{slot}_{unit}']
    return tuple(names)

for _stat, (_who, _unit, _overall, _per_team, _number) in RANKINGS.items():
    VARIABLES[_who] = f'{_overall}. Written with the member template, ties are all named'
    VARIABLES[f'{_who}_{_unit}'] = _number.format(who='{{' + _who + '}}')
    for _place, _word in PLACES.items():
        VARIABLES[f'{_who}_{_place}'] = f'{_word} place {_per_team}, written with the member template'
        VARIABLES[f'{_who}_{_place}_{_unit}'] = _number.format(who='{{' + f'{_who}_{_place}' + '}}')

HARD_WORKING = ranking_names(('most_submissions', 'most_points'))
VICTIMS = ranking_names(('most_attacked', 'most_points_received'))
HARD_WORKING_PODIUM = ranking_names(('most_submissions', 'most_points'), places=True)
VICTIM_PODIUM = ranking_names(('most_attacked', 'most_points_received'), places=True)

@dataclass(frozen=True)
class TemplateSpec:
    """
    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    key: str
    part: str                       # 'standings', 'final' or 'hall'
    label: str
    help: str
    default: str
    variables: tuple[str, ...]
    team_slots: bool = False        # team1_name ... team9_score are allowed
    required: bool = False
    rows: int = 3

SPECS = (
    # daily standings, posted 5 minutes before the prompt
    TemplateSpec(
        'standings.message', 'standings', 'The message',
        'The whole standings message. {{standings}} is the team list.',
        '**Team Scores:**\n\n{{standings}}',
        COMMON + ('standings', 'leader_name', 'leader_mention', 'leader_score', 'lead'),
        team_slots=True, required=True, rows=4),
    TemplateSpec(
        'standings.line', 'standings', 'Each team',
        'One line per team, best team first.',
        '{{rank}}. {{team_mention}} — **{{score}}** {{points_name}}',
        TEAM_LINE, required=True, rows=1),

    # the final scores on the last day
    TemplateSpec(
        'final.content', 'final', 'Message text',
        'The text above the embed, usually the ping. Empty sends the embed alone.',
        '{{role_mention}}',
        COMMON + ('winner_name', 'winner_mention'), rows=1),
    TemplateSpec(
        'final.title', 'final', 'Embed title',
        'Up to 256 characters.',
        '🏁 ARTFIGHT HAS ENDED!',
        COMMON + ('winner_name',), rows=1),
    TemplateSpec(
        'final.description', 'final', 'Embed text',
        'Up to 4096 characters. {{standings}} is the team list, {{result}} the winner or tie text.',
        'Submissions are now closed. Thank you all for participating!\n\n**FINAL SCORES:**\n\n{{standings}}\n\n{{result}}',
        COMMON + ('standings', 'result') + WINNER, team_slots=True, rows=6),
    TemplateSpec(
        'final.line', 'final', 'Each team',
        'One line per team in {{standings}}, best team first.',
        '{{medal}} {{team_mention}} — **{{score}}** {{points_name}}',
        TEAM_LINE, required=True, rows=1),
    TemplateSpec(
        'final.winner', 'final', 'When a team wins',
        'Becomes {{result}} when the first team has more points than the second.',
        '**Congratulations to {{winner_mention}}!** 🎉\n-# skill issue {{runner_up_mention}}',
        COMMON + WINNER, team_slots=True, rows=2),
    TemplateSpec(
        'final.tie', 'final', 'When it is a tie',
        'Becomes {{result}} when the top two teams have the same points.',
        "**It's a tie! smh**\n-# no sigma today",
        COMMON + ('tie_score', 'tied_teams'), team_slots=True, rows=2),

    # the hall of fame, posted right after the final scores
    TemplateSpec(
        'hall.title', 'hall', 'Title',
        'The first line of the hall of fame.',
        '# 🏆 Artfight {{year}} - Hall of Fame 🏆',
        ('year', 'points_name'), rows=1),
    TemplateSpec(
        'hall.numbers', 'hall', 'By the numbers',
        'The artfight in numbers: pieces, collabs and members on day 1 and at the end.',
        '## 📊 Fancy Numbers 📊\n🖼️ Pieces: {{total_submissions}} (collabs: {{collab_count}})\nArtists: {{members_first_day}} on day 1, {{members_last_day}} at the end',
        ('total_submissions', 'collab_count', 'total_points_earned', 'members_first_day', 'members_last_day', 'members_joined_later', 'points_name', 'year'), rows=3),
    TemplateSpec(
        'hall.member', 'hall', 'How a member is written',
        'Used wherever the hall of fame names members. Leave out {{mention}} to name them without a ping.',
        '{{mention}} ({{name}})',
        ('mention', 'name', 'id'), required=True, rows=1),
    TemplateSpec(
        'hall.hard_working', 'hall', 'The hard-working',
        'Who made the most pieces and who earned the most points, over all teams.',
        '## 👑 The Hard-Working 👑\n🏅 By submission: {{top_submitters}} - {{top_submitters_pieces}}\n🏅 By score: {{top_scorers}} - {{top_scorers_points}}',
        HARD_WORKING + ('points_name',), rows=3),
    TemplateSpec(
        'hall.hard_working_team', 'hall', 'The hard-working, per team',
        'Repeated for every team, right after the section above. {{top_submitters_1}} is who made the most pieces on the team and '
        '{{top_submitters_1_pieces}} how many; _2 and _3 are 2nd and 3rd place. Members who tie share a place, a place nobody reaches stays empty.',
        'On team {{team_mention}} ({{team_name}})\nBy submissions:\n🥇 {{top_submitters_1}} - {{top_submitters_1_pieces}}\n🥈 {{top_submitters_2}} - {{top_submitters_2_pieces}}\n🥉 {{top_submitters_3}} - {{top_submitters_3_pieces}}\n\nBy score:\n🥇 {{top_scorers_1}} - {{top_scorers_1_points}}\n🥈 {{top_scorers_2}} - {{top_scorers_2_points}}\n🥉 {{top_scorers_3}} - {{top_scorers_3_points}}',
        ('team_name', 'team_mention', 'points_name') + HARD_WORKING_PODIUM, rows=9),
    TemplateSpec(
        'hall.victims', 'hall', 'The victims',
        'Who was attacked the most and whose characters earned their attackers the most points, over all teams.',
        '## ☠️ The Victims ☠️\n⚰️ By attacks: {{most_attacked}} - {{most_attacked_attacks}}\n⚰️ By score: {{most_scored_on}} - {{most_scored_on_points}}',
        VICTIMS + ('points_name',), rows=3),
    TemplateSpec(
        'hall.victims_team', 'hall', 'The victims, per team',
        'Repeated for every team, right after the section above. {{most_attacked_1}} is the team\'s most attacked member and '
        '{{most_attacked_1_attacks}} how often; {{most_scored_on_1}} is whose characters earned attackers the most points and '
        '{{most_scored_on_1_points}} how many. _2 and _3 are 2nd and 3rd place. Members who tie share a place, a place nobody reaches stays empty.',
        'On team {{team_mention}} ({{team_name}})\nBy attacks:\n🥀 {{most_attacked_1}} - {{most_attacked_1_attacks}}\n🥀 {{most_attacked_2}} - {{most_attacked_2_attacks}}\n🥀 {{most_attacked_3}} - {{most_attacked_3_attacks}}\n\nBy points received:\n🥀 {{most_scored_on_1}} - {{most_scored_on_1_points}}\n🥀 {{most_scored_on_2}} - {{most_scored_on_2_points}}\n🥀 {{most_scored_on_3}} - {{most_scored_on_3_points}}',
        ('team_name', 'team_mention', 'points_name') + VICTIM_PODIUM, rows=9),
    TemplateSpec(
        'hall.most_active', 'hall', 'Most active team',
        'The team that made the most pieces.',
        '## 💥 Most Active Team 💥\n{{most_active_teams}} - {{most_active_teams_pieces}} submissions',
        ('most_active_teams', 'most_active_teams_pieces'), rows=2),
    TemplateSpec(
        'hall.solo', 'hall', 'Highest scoring solo attack',
        'The best attack made alone.',
        '## ✍️ Highest Scoring Solo Attack ✍️\n{{solo_attacks}}',
        ('solo_attacks', 'solo_points', 'points_name'), rows=2),
    TemplateSpec(
        'hall.collab', 'hall', 'Biggest collab',
        'The attack with the most artists.',
        '## 🤝 Biggest Collab 🤝\n[{{biggest_collab_title}}]({{biggest_collab_url}}) - {{biggest_collab_artist_count}} members',
        ('biggest_collab_title', 'biggest_collab_url', 'biggest_collab_artist_count'), rows=2),
    TemplateSpec(
        'hall.popular', 'hall', 'Most popular prompt',
        'The prompt day with the most pieces.',
        '## 🌸 Most Popular Prompt 🌸\nDay {{popular_prompt_day}}: {{popular_prompt}} - {{popular_prompt_pieces}} submissions',
        ('popular_prompt_day', 'popular_prompt', 'popular_prompt_pieces'), rows=2),
    TemplateSpec(
        'hall.closing', 'hall', 'Closing words',
        'Anything you like, posted last.',
        "## 😎 The Skibidiest 😎\nRiko Sakari\n\n-# sigma sigma on the wall, who's the skibidiest of them all? - me heh",
        ('year', 'points_name'), rows=4),
)

SPEC_BY_KEY = {spec.key: spec for spec in SPECS}
DEFAULTS = {spec.key: spec.default for spec in SPECS}

# --- rendering and validation ---

def render(template: str, context: dict) -> str:
    """
    Fill a template's {{placeholders}}. Names without a value become
    empty (team slots beyond the number of teams, for example).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param template: The template text
    :param context: Placeholder values
    :return: The filled text
    """
    return PLACEHOLDER_RE.sub(lambda match: str(context.get(match.group(1), '')), template or '')

def allowed_names(spec: TemplateSpec) -> set[str]:
    return set(spec.variables)

def validate(key: str, text: str) -> list[str]:
    """
    Problems with a template, in words: unknown placeholders and empty
    required templates.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param key: The template key, for example 'final.winner'
    :param text: The template text
    :return: Human readable problems, empty when the template is fine
    """
    spec = SPEC_BY_KEY[key]
    problems = []
    if spec.required and not (text or '').strip():
        problems.append(f'{spec.label} cannot be empty')
    allowed = allowed_names(spec)
    unknown = []
    for raw in LOOSE_PLACEHOLDER_RE.findall(text or ''):
        name = raw.strip()
        if name in allowed or (spec.team_slots and TEAM_SLOT_RE.match(name)):
            continue
        if name not in unknown:
            unknown.append(name)
    if unknown:
        listed = ', '.join('{{' + name + '}}' for name in unknown)
        problems.append(f'{listed} {"is" if len(unknown) == 1 else "are"} not available in {spec.label.lower()}')
    return problems

def merged_templates(overrides: dict | None) -> dict[str, str]:
    """The defaults with a server's saved templates on top."""
    templates = dict(DEFAULTS)
    for key, value in (overrides or {}).items():
        if key in templates and isinstance(value, str):
            templates[key] = value
    return templates

# --- team standings ---

def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0

def ranked_teams(repo, guild_id: int) -> list[dict]:
    """
    The teams, best score first (ties keep their configured order, like
    the bot always did).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: [{'name', 'role_id', 'score', 'members'}]
    """
    teams = []
    for name, role_id in (repo.get_teams(guild_id) or {}).items():
        members = repo.get_team_members(guild_id, name) or {}
        teams.append({
            'name': name,
            'role_id': role_id,
            'score': _int(repo.get_team_score(guild_id, name)),
            'members': len(members),
        })
    teams.sort(key=lambda team: team['score'], reverse=True)
    return teams

def _mention(team: dict) -> str:
    return f"<@&{team['role_id']}>" if team.get('role_id') else team['name']

def _common(teams: list[dict], points_name: str, role_id, year) -> dict:
    context = {
        'points_name': points_name,
        'role_mention': f'<@&{role_id}>' if role_id else '',
        'team_count': len(teams),
        'total_points': f"{sum(team['score'] for team in teams):,}",
        'year': year,
    }
    for index, team in enumerate(teams[:9], start=1):
        context[f'team{index}_name'] = team['name']
        context[f'team{index}_mention'] = _mention(team)
        context[f'team{index}_score'] = f"{team['score']:,}"
    return context

def _standings(teams: list[dict], line_template: str, points_name: str) -> str:
    leader = teams[0]['score'] if teams else 0
    lines = []
    for index, team in enumerate(teams):
        lines.append(render(line_template, {
            'rank': index + 1,
            'medal': MEDALS[index] if index < len(MEDALS) else f'{index + 1}.',
            'team_name': team['name'],
            'team_mention': _mention(team),
            'score': f"{team['score']:,}",
            'behind': f"{leader - team['score']:,}",
            'members': team.get('members', 0),
            'points_name': points_name,
        }))
    return '\n'.join(lines)

def render_standings(teams: list[dict], points_name: str, role_id, templates: dict, year=None) -> str:
    """
    The daily standings message, posted 5 minutes before the prompt.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param teams: ranked_teams() output
    :param points_name: What points are called
    :param role_id: The artfight role id or None
    :param templates: merged_templates() output
    :param year: The artfight's year
    :return: The message text
    """
    if not teams:
        ping = f'<@&{role_id}>' if role_id else '**Artfight**'
        return f'{ping} No teams configured!'
    context = _common(teams, points_name, role_id, year)
    context['standings'] = _standings(teams, templates['standings.line'], points_name)
    context.update({
        'leader_name': teams[0]['name'],
        'leader_mention': _mention(teams[0]),
        'leader_score': f"{teams[0]['score']:,}",
        'lead': f"{teams[0]['score'] - teams[1]['score']:,}" if len(teams) > 1 else '0',
    })
    return render(templates['standings.message'], context).strip()

def render_final(teams: list[dict], points_name: str, role_id, templates: dict, year=None) -> dict:
    """
    The final scores on the last day: message text plus one embed.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param teams: ranked_teams() output
    :param points_name: What points are called
    :param role_id: The artfight role id or None
    :param templates: merged_templates() output
    :param year: The artfight's year
    :return: {'content', 'title', 'description'}; content may be empty
    """
    context = _common(teams, points_name, role_id, year)
    if teams:
        context.update({'winner_name': teams[0]['name'], 'winner_mention': _mention(teams[0]),
                        'winner_score': f"{teams[0]['score']:,}"})
    if len(teams) > 1:
        context.update({
            'runner_up_name': teams[1]['name'], 'runner_up_mention': _mention(teams[1]),
            'runner_up_score': f"{teams[1]['score']:,}",
            'margin': f"{teams[0]['score'] - teams[1]['score']:,}",
        })

    content = render(templates['final.content'], context).strip()
    title = render(templates['final.title'], context).strip()

    if not teams:
        return {'content': content, 'title': title, 'description': 'Submissions are now closed!'}

    context['standings'] = _standings(teams, templates['final.line'], points_name)
    context['result'] = ''
    if len(teams) > 1:
        if teams[0]['score'] > teams[1]['score']:
            context['result'] = render(templates['final.winner'], context).strip()
        elif teams[0]['score'] == teams[1]['score']:
            tied = [_mention(team) for team in teams if team['score'] == teams[0]['score']]
            context['tie_score'] = f"{teams[0]['score']:,}"
            context['tied_teams'] = ', '.join(tied[:-1]) + ' and ' + tied[-1]
            context['result'] = render(templates['final.tie'], context).strip()

    return {'content': content, 'title': title, 'description': render(templates['final.description'], context).strip()}

# --- hall of fame ---

def _podium_insert(slots: dict, prefix: str, member_id: int, value: int) -> None:
    """The bot's top three bookkeeping: ties share a place, better values push the others down."""
    first, second, third = (f'{prefix}_{place}' for place in (1, 2, 3))
    if value > slots[first][1]:
        slots[third] = slots[second]
        slots[second] = slots[first]
        slots[first] = ([member_id], value)
    elif value == slots[first][1] and value > 0:
        slots[first][0].append(member_id)
    elif value > slots[second][1]:
        slots[third] = slots[second]
        slots[second] = ([member_id], value)
    elif value == slots[second][1] and value > 0:
        slots[second][0].append(member_id)
    elif value > slots[third][1]:
        slots[third] = ([member_id], value)
    elif value == slots[third][1] and value > 0:
        slots[third][0].append(member_id)

def _best(current: tuple, member_id, value: int) -> tuple:
    if value > current[1]:
        return ([member_id], value)
    if value == current[1] and value > 0:
        current[0].append(member_id)
    return current

def collect_hall_of_fame(repo, guild_id: int) -> dict:
    """
    Every statistic the hall of fame shows. Ties share a place and zero
    values never tie, like the bot always did. A collab is stored once
    per artist (same image, each with their share), so attacks, prompt
    popularity and team activity count pieces, not entries: a collab of
    three is one attack on its victims, not three. Points received add up
    the shares, which is the piece's score.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: A stats dict for render_hall_of_fame
    """
    end_date = repo.get_end_date(guild_id)
    teams = repo.get_teams(guild_id) or {}
    stats = {
        'year': end_date.year if end_date else datetime.datetime.now().year,
        'teams': list(teams.items()),
        'most_submissions': ([], 0), 'most_points': ([], 0),
        'most_attacked': ([], 0), 'most_points_received': ([], 0),
        'team_rankings': {}, 'most_active': ([], 0), 'solo': ([], 0),
        'collab': {}, 'popular': {},
    }
    if not teams:
        return stats

    rankings = stats['team_rankings']
    prompt_days = Counter()
    seen_collabs = set()
    seen_pieces = set()        # images already counted for attacks and prompt days
    victims: dict[int, dict] = {}

    # how many entries every image has: more than one means several artists
    entries_per_piece = Counter()
    collab_pieces = set()
    total_points = 0
    member_total = 0
    for team_name in teams:
        for member_id_str, member_data in (repo.get_team_members(guild_id=guild_id, team_name=team_name) or {}).items():
            if not (str(member_id_str).isdigit() and isinstance(member_data, dict)):
                continue
            member_total += 1
            for submission_url, submission in (member_data.get('submissions') or {}).items():
                if isinstance(submission, dict):
                    entries_per_piece[submission_url] += 1
                    total_points += _int(submission.get('points'))
                    if submission.get('collaborators'):
                        collab_pieces.add(submission_url)
    collab_pieces.update(url for url, count in entries_per_piece.items() if count > 1)
    counts = getattr(repo, 'get_member_counts', lambda _guild: {})(guild_id)
    stats.update({
        'total_submissions': len(entries_per_piece),
        'collab_count': len(collab_pieces),
        'total_points': total_points,
        'members_last_day': member_total,
        'members_first_day': counts.get('first_day', _members_by_day_one(repo, guild_id, teams, member_total)),
    })

    for team_name, team_role_id in teams.items():
        members = repo.get_team_members(guild_id=guild_id, team_name=team_name) or {}
        slots = {f'{prefix}_{place}': ([], 0) for prefix in ('most_points', 'most_submissions') for place in (1, 2, 3)}
        rankings[team_name] = slots
        team_pieces = set()

        for member_id_str, member_data in filter(lambda kv: kv[0].isdigit() and isinstance(kv[1], dict), members.items()):
            member_id = int(member_id_str)
            points = _int(member_data.get('points'))
            submissions = member_data.get('submissions')
            submissions = submissions if isinstance(submissions, dict) else {}
            stats['most_points'] = _best(stats['most_points'], member_id, points)
            _podium_insert(slots, 'most_points', member_id, points)

            # every artist of a collab is credited with the piece
            submission_count = len(submissions)
            team_pieces.update(submissions)
            stats['most_submissions'] = _best(stats['most_submissions'], member_id, submission_count)
            _podium_insert(slots, 'most_submissions', member_id, submission_count)

            for submission_url, submission in submissions.items():
                if not isinstance(submission, dict):
                    continue
                sub_points = _int(submission.get('points'))
                collaborators = submission.get('collaborators') or []
                prompt_day = submission.get('prompt_day')
                first_entry = submission_url not in seen_pieces
                seen_pieces.add(submission_url)
                if prompt_day and first_entry:
                    prompt_days[prompt_day] += 1

                # a solo attack has exactly one artist: no collaborators and no other entry for the image
                if not collaborators and submission_url not in collab_pieces:
                    attack = {'member_id': member_id, 'attack_name': submission.get('title', ''), 'image_url': submission_url}
                    if sub_points > stats['solo'][1]:
                        stats['solo'] = ([attack], sub_points)
                    elif sub_points == stats['solo'][1] and sub_points > 0:
                        stats['solo'][0].append(attack)

                if collaborators and submission_url not in seen_collabs:
                    seen_collabs.add(submission_url)
                    member_count = 1 + len(collaborators)
                    if not stats['collab'] or member_count > stats['collab']['member_count']:
                        stats['collab'] = {'attack_name': submission.get('title', ''), 'image_url': submission_url, 'member_count': member_count}

                for victim_id in submission.get('victims') or []:
                    if isinstance(victim_id, str) and victim_id.isdigit():
                        victim_id = int(victim_id)
                    if isinstance(victim_id, int):
                        entry = victims.setdefault(victim_id, {'attack_count': 0, 'points_received': 0, 'team_name': None})
                        if first_entry:
                            entry['attack_count'] += 1
                        entry['points_received'] += sub_points

        stats['most_active'] = _best(stats['most_active'], team_role_id, len(team_pieces))

    if prompt_days:
        prompts = repo.get_prompts(guild_id) or {}
        # max() keeps the first day reaching the top count, like the bot did
        best_day = max(prompt_days, key=prompt_days.get)
        stats['popular'] = {'prompt_day': best_day, 'prompt_name': prompts.get(str(best_day), 'Unknown'),
                            'submission_count': prompt_days[best_day]}

    for victim_id, entry in victims.items():
        for team_name in teams:
            if repo.get_team_member(guild_id, team_name, victim_id):
                entry['team_name'] = team_name
                break
        stats['most_attacked'] = _best(stats['most_attacked'], victim_id, entry['attack_count'])
        stats['most_points_received'] = _best(stats['most_points_received'], victim_id, entry['points_received'])

    for team_name in teams:
        for prefix in ('most_attacked', 'most_points_received'):
            for place in (1, 2, 3):
                rankings[team_name][f'{prefix}_{place}'] = ([], 0)

    for victim_id, entry in victims.items():
        if entry['team_name']:
            _podium_insert(rankings[entry['team_name']], 'most_attacked', victim_id, entry['attack_count'])
            _podium_insert(rankings[entry['team_name']], 'most_points_received', victim_id, entry['points_received'])

    return stats

def _members_by_day_one(repo, guild_id: int, teams: dict, fallback: int) -> int:
    """
    Members who had joined by the end of day 1, from their join moments,
    for artfights from before the bot recorded the day 1 count. Members
    without a join moment (older data) count as early.
    """
    start = getattr(repo, 'get_start_date', lambda _guild: None)(guild_id)
    if start is None:
        return fallback
    prompt_time = getattr(repo, 'get_next_prompt_hour', lambda _guild: None)(guild_id) or datetime.time(0, 0)
    end_of_day_one = datetime.datetime.combine(start + datetime.timedelta(days=1), prompt_time, tzinfo=datetime.timezone.utc)
    count = 0
    for team_name in teams:
        for member_id_str, member_data in (repo.get_team_members(guild_id=guild_id, team_name=team_name) or {}).items():
            if not (str(member_id_str).isdigit() and isinstance(member_data, dict)):
                continue
            try:
                joined = datetime.datetime.fromisoformat(member_data['joined'])
            except (KeyError, TypeError, ValueError):
                count += 1
                continue
            if joined.tzinfo is None:
                joined = joined.replace(tzinfo=datetime.timezone.utc)
            count += joined <= end_of_day_one
    return count

def _split_long(section: str, limit: int) -> list[str]:
    """A section longer than one message, cut on line breaks; a single overlong line breaks at a space."""
    chunks, current = [], ''
    for line in section.split('\n'):
        while discord_length(line) > limit:
            if current:
                chunks.append(current)
                current = ''
            # break at the last space that fits, so mentions and links stay whole
            head = fit(line, limit)
            cut = head.rfind(' ')
            if cut < len(head) // 2:
                chunks.append(head)
                line = line[len(head):]
            else:
                chunks.append(head[:cut])
                line = line[cut + 1:]
        if current and discord_length(current) + 1 + discord_length(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = f'{current}\n{line}' if current else line
    if current:
        chunks.append(current)
    return chunks

def pack_messages(sections: list[str], limit: int = MESSAGE_LIMIT) -> list[str]:
    """
    Sections into as few messages as fit Discord's limit, a blank line
    between sections. Packs exactly like the bot always did, except that
    a section too long for one message is now split by lines instead of
    being sent (and refused by Discord) in one piece.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param sections: Rendered sections
    :param limit: Characters per message
    :return: The messages
    """
    pieces = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        pieces.extend(_split_long(section, limit) if discord_length(section) > limit else [section])

    messages, current = [], ''
    for piece in pieces:
        # the bot measured with each section's trailing newline: same limit
        if current and discord_length(current) + discord_length(piece) + 3 > limit:
            messages.append(current)
            current = piece
        else:
            current = f'{current}\n\n{piece}' if current else piece
    if current:
        messages.append(current)
    return messages

def render_hall_of_fame(stats: dict, templates: dict, display_name, points_name: str = 'points') -> list[str]:
    """
    The hall of fame messages.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param stats: collect_hall_of_fame() output (or sample data of that shape)
    :param templates: merged_templates() output
    :param display_name: (member_id) -> the member's display name
    :param points_name: What points are called
    :return: Messages of at most 2000 characters
    """
    base = {'year': stats['year'], 'points_name': points_name}
    title = render(templates['hall.title'], base).strip()
    if not stats['teams']:
        return [f'{title}\nI got hungry and ate the data, sorry guys'.strip()]

    def members(ids) -> str:
        return ', '.join(render(templates['hall.member'], {'mention': f'<@{member_id}>', 'name': display_name(member_id), 'id': member_id})
                         for member_id in ids)

    def slot(pair, stat: str, context: dict, place: int | None = None) -> None:
        who, unit = RANKINGS[stat][:2]
        name = f'{who}_{place}' if place else who
        context[name] = members(pair[0])
        context[f'{name}_{unit}'] = pair[1]

    overall = dict(base)
    for stat in RANKINGS:
        slot(stats[stat], stat, overall)
    overall['most_active_teams'] = ', '.join(f'<@&{role_id}>' for role_id in stats['most_active'][0])
    overall['most_active_teams_pieces'] = stats['most_active'][1]
    overall['solo_attacks'] = '\n'.join(
        f"[{attack['attack_name']}]({attack['image_url']}) by {members([attack['member_id']])} - {stats['solo'][1]}"
        for attack in stats['solo'][0])
    overall['solo_points'] = stats['solo'][1]
    collab, popular = stats['collab'], stats['popular']
    overall.update({
        'biggest_collab_title': collab.get('attack_name', 'N/A'), 'biggest_collab_url': collab.get('image_url', ''),
        'biggest_collab_artist_count': collab.get('member_count', 0),
        'popular_prompt_day': popular.get('prompt_day', 'N/A'), 'popular_prompt': popular.get('prompt_name', 'N/A'),
        'popular_prompt_pieces': popular.get('submission_count', 0),
    })

    def team_parts(template_key: str, ranked: tuple[str, ...]) -> list[str]:
        parts = []
        for team_name, role_id in stats['teams']:
            ranking = stats['team_rankings'].get(team_name, {})
            context = dict(base, team_name=team_name, team_mention=f'<@&{role_id}>')
            for stat in ranked:
                for place in PLACES:
                    slot(ranking.get(f'{stat}_{place}', ([], 0)), stat, context, place)
            parts.append(render(templates[template_key], context))
        return parts

    first_day = stats.get('members_first_day', 0)
    last_day = stats.get('members_last_day', 0)
    overall.update({
        'total_submissions': stats.get('total_submissions', 0),
        'collab_count': stats.get('collab_count', 0),
        'total_points_earned': f"{stats.get('total_points', 0):,}",
        'members_first_day': first_day,
        'members_last_day': last_day,
        'members_joined_later': max(0, last_day - first_day),
    })
    sections = [title, render(templates.get('hall.numbers', ''), overall), render(templates['hall.hard_working'], overall)]
    sections += team_parts('hall.hard_working_team', ('most_submissions', 'most_points'))
    sections.append(render(templates['hall.victims'], overall))
    sections += team_parts('hall.victims_team', ('most_attacked', 'most_points_received'))
    for key in ('hall.most_active', 'hall.solo', 'hall.collab', 'hall.popular', 'hall.closing'):
        sections.append(render(templates[key], overall))
    return pack_messages(sections)

def year_of(repo, guild_id: int):
    end_date = repo.get_end_date(guild_id)
    return end_date.year if end_date else datetime.datetime.now().year
