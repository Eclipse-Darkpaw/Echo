"""
Artfight admin pages for the Echo web panel.

Read pages plus the mutation forms: first time setup, configuration
(dates, prompt hour, channels, role, points name, submissions thread,
join message) with readiness and bot permission checks, a calendar
driven prompt & yap editor with a Discord faithful preview, the result
message templates, the scoring rules, team & member management and the
submissions gallery (the one page artfight members may open too).
Every write goes through the same ArtfightRepo the bot commands use and
lands in the audit log; configuration saves fire the cog's scheduler
wake hook, and Discord side effects (join message, roles, submission
posts) are handed to the bot through its WebActions.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import asyncio
import calendar as _calendar
import datetime
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pathlib import Path
from typing import Callable

from markupsafe import Markup

from repositories import ArtfightRepo
from util import get_current_artfight_day

from modules.artfight_ui import result_messages as results
from modules.artfight_ui import samples, scoring
from modules.artfight_ui.join_button import DEFAULT_JOIN_TEXTS, join_phase, phase_moments
from modules.artfight_ui.submission import SubmissionFlowView

from modules.web_admin.auth import flash, get_session_user, require_csrf
from modules.web_admin.audit import audit_log
from modules.web_admin.markdown import discord_message
from modules.web_admin.plugins import WebPlugin
from modules.web_admin.server import current_guild

_TEMPLATES_DIR = str(Path(__file__).parent / 'templates')
_STATIC_DIR = str(Path(__file__).parent / 'static')

NAV_ITEMS = [
    {'label': 'Overview', 'path': ''},
    {'label': 'Configuration', 'path': '/config'},
    {'label': 'Prompts', 'path': '/prompts'},
    {'label': 'Yaps', 'path': '/yaps'},
    {'label': 'Teams', 'path': '/teams'},
    {'label': 'Submissions', 'path': '/submissions'},
    {'label': 'Scoring', 'path': '/scoring'},
    {'label': 'Results', 'path': '/results'},
    {'label': 'Archive', 'path': '/archive', 'danger': True},
]

MEMBER_NAV_ITEMS = [
    {'label': 'Submissions', 'path': '/submissions'},
]

GALLERY_PAGE = 24
IMAGE_LINK_HOURS = 20                  # Discord's signed image links last about a day

MENTION_RE = re.compile(r'<@(&?)(\d+)>')
DISCORD_PURPLE = '#9b59b6'

# Prompt time map callouts, in the 1000x500 units of the equirectangular
# map: the pin comes from the real coordinates, the anchor is where the
# label box attaches (placed in nearby ocean), side says which way the
# box extends from its anchor.
WORLD_CITIES = (
    ('Los Angeles', 'America/Los_Angeles', -118.24, 34.05, 165, 200, 'b'),
    ('New York', 'America/New_York', -74.01, 40.71, 330, 172, 'r'),
    ('London', 'Europe/London', -0.13, 51.51, 470, 70, 'l'),
    ('Berlin', 'Europe/Berlin', 13.40, 52.52, 565, 70, 'r'),
    ('Dubai', 'Asia/Dubai', 55.27, 25.20, 660, 222, 'b'),
    ('Tokyo', 'Asia/Tokyo', 139.69, 35.69, 900, 190, 'b'),
    ('Sydney', 'Australia/Sydney', 151.21, -33.87, 885, 368, 'l'),
)

def _world_pins() -> list[dict]:
    """
    Map callouts: equirectangular pin position from each city's real
    longitude/latitude plus the anchor its label box attaches to.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :return: One dict per city with pin, anchor and percent positions
    """
    pins = []
    for name, zone, lon, lat, anchor_x, anchor_y, side in WORLD_CITIES:
        pins.append({
            'name': name,
            'zone': zone,
            'x': round((lon + 180) / 360 * 1000, 1),
            'y': round((90 - lat) / 180 * 500, 1),
            'ax': anchor_x,
            'ay': anchor_y,
            'left': anchor_x / 10,
            'top': anchor_y / 5,
            'side': side,
        })
    return pins

def artfight_summary(repo: ArtfightRepo, guild_id: int, guild=None) -> dict:
    """
    Status summary for the page headers and the server home. With the
    guild object it also counts the readiness checks that need
    attention.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild to summarise
    :param guild: Optional real guild object, enables the attention count
    :return: {'status', 'tone', 'detail', 'headline'} plus 'alerts', 'alerts_level', 'alerts_href' with a guild
    """
    summary = _schedule_summary(repo, guild_id)
    if guild is not None:
        open_checks = [check for check in _readiness(repo, guild, guild_id) if check['level'] != 'ok']
        summary['alerts'] = len(open_checks)
        summary['alerts_level'] = 'bad' if any(check['level'] == 'bad' for check in open_checks) else 'warn'
        summary['alerts_href'] = f'/guild/{guild_id}/artfight/config'
    return summary

def _schedule_summary(repo: ArtfightRepo, guild_id: int) -> dict:
    """The schedule part of the summary: status, tone, detail and headline."""
    start = repo.get_start_date(guild_id)
    end = repo.get_end_date(guild_id)

    if start is None or end is None:
        return {'status': 'Not scheduled', 'tone': 'neutral', 'detail': 'No dates set', 'headline': 'Not scheduled yet'}

    today = datetime.datetime.now(datetime.timezone.utc).date()

    if today < start:
        return {'status': 'Upcoming', 'tone': 'info', 'detail': f'Starts {start.isoformat()}',
                'headline': f'Upcoming, starts {start.isoformat()}'}
    if today > end:
        return {'status': 'Ended', 'tone': 'neutral', 'detail': f'Ended {end.isoformat()}',
                'headline': f'Ended on {end.isoformat()}'}

    duration = (end - start).days + 1
    prompt_time = repo.get_next_prompt_hour(guild_id)
    day = get_current_artfight_day(start, prompt_time)
    return {'status': f'Day {day} of {duration}', 'tone': 'good', 'detail': f'Ends {end.isoformat()}',
            'headline': f'Day {day} of {duration}, ends {end.isoformat()}'}

def _guild_data(repo: ArtfightRepo, guild_id: int) -> dict:
    """Snapshot of all configuration fields for the config/overview pages."""
    start = repo.get_start_date(guild_id)
    end = repo.get_end_date(guild_id)
    prompt_time = repo.get_next_prompt_hour(guild_id)
    teams = repo.get_teams(guild_id)
    prompts = repo.get_prompts(guild_id) or {}
    yaps = repo.get_yap_messages(guild_id) or {}
    duration = repo.get_duration_in_days(guild_id)

    return {
        'start_date': start.isoformat() if start else None,
        'end_date': end.isoformat() if end else None,
        'prompt_time': prompt_time.strftime('%H:%M') if prompt_time else None,
        'artfight_role': repo.get_artfight_role(guild_id),
        'points_name': repo.get_points_name(guild_id),
        'submissions_channel': repo.get_submissions_channel(guild_id),
        'prompts_channel': repo.get_prompts_channel(guild_id),
        'join_message': repo.get_join_message(guild_id),
        'teams': teams,
        'prompts': prompts,
        'yaps': yaps,
        'duration': duration,
        'prompts_set': len(prompts),
        'yaps_set': len(yaps),
    }

def _discord_channel_order(guild) -> list:
    """
    Text channels in Discord's sidebar order: uncategorised channels
    first, then each category by its position, channels by position.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The guild (duck typed)
    :return: The ordered channel objects
    """
    def sort_key(channel):
        category = getattr(channel, 'category', None)
        return (
            0 if category is None else 1,
            getattr(category, 'position', 0) or 0,
            getattr(channel, 'position', 0) or 0,
            getattr(channel, 'name', ''),
        )
    return sorted(getattr(guild, 'text_channels', None) or [], key=sort_key)

def _guild_channels(guild) -> list[dict]:
    """Text channels of the guild, in Discord's sidebar order."""
    return [{'id': c.id, 'name': getattr(c, 'name', str(c.id))} for c in _discord_channel_order(guild)]

def _channel_groups(guild) -> list[dict]:
    """
    Channels grouped under their category, the way Discord's channel
    picker shows them; uncategorised channels form a nameless group.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The guild (duck typed)
    :return: [{'name', 'channels': [{'id', 'name', 'missing'}]}] in display order;
             missing lists the posting permissions the bot lacks (None when unknown)
    """
    groups = []
    for channel in _discord_channel_order(guild):
        category = getattr(channel, 'category', None)
        name = getattr(category, 'name', '') if category is not None else ''
        if not groups or groups[-1]['name'] != name:
            groups.append({'name': name, 'channels': []})
        groups[-1]['channels'].append({
            'id': channel.id,
            'name': getattr(channel, 'name', str(channel.id)),
            'missing': _channel_missing(guild, channel),
        })
    return groups

def _bot_identity(bot) -> dict:
    """
    The posting bot's name and avatar, for Discord message previews.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param bot: The hosting bot (duck typed)
    :return: {'name', 'avatar_url'}
    """
    user = getattr(bot, 'user', None)
    name = getattr(user, 'display_name', None) or getattr(user, 'name', None) or getattr(bot, 'name', 'Echo')
    avatar = getattr(user, 'display_avatar', None) or getattr(user, 'avatar', None)
    return {'name': name, 'avatar_url': getattr(avatar, 'url', None) if avatar is not None else None}

def _post_time(repo: ArtfightRepo, guild_id: int, minutes_before: int = 0) -> str | None:
    """
    When a daily message gets posted, as HH:MM UTC: the prompt time,
    or a number of minutes before it (the status embed goes out 5
    minutes early).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :param minutes_before: Offset before the prompt time
    :return: 'HH:MM' or None when no prompt time is configured
    """
    prompt_time = repo.get_next_prompt_hour(guild_id)
    if prompt_time is None:
        return None
    moment = datetime.datetime.combine(datetime.date(2000, 1, 2), prompt_time) - datetime.timedelta(minutes=minutes_before)
    return moment.strftime('%H:%M')

PROMPT_LIMIT = 4096
MESSAGE_LIMIT = 2000
MAX_DAYS = 62                          # the calendars show three months
EARLIEST_PROMPT = datetime.time(0, 30) # the heads-up goes out 30 minutes earlier, on the same UTC day
MAX_TEAMS = 24                         # the join message holds 25 buttons: the teams plus Surprise me!
JOIN_TEXT_LIMIT = 4000                 # the join message is an embed description (4096)
JOIN_PHASES = ('before', 'started', 'closed', 'ended')
JOIN_PHASE_LABELS = {'before': 'Before the start', 'started': 'After the start', 'closed': 'Joining closed', 'ended': 'After the end'}

def _yap_limit(repo: ArtfightRepo, guild_id: int) -> int:
    """
    Characters left for a yap: Discord's 2000 per message minus the
    role ping and newline the bot puts in front of it.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: The usable yap length
    """
    role_id = repo.get_artfight_role(guild_id)
    return MESSAGE_LIMIT - (len(f'<@&{role_id}>\n') if role_id else 1)

def _form_text(form, name: str) -> str:
    """A form value with browser CRLF newlines normalised and ends trimmed."""
    return str(form.get(name, '')).replace('\r\n', '\n').strip()

# --- what the bot is allowed to do (duck typed against discord.py) ---

POST_PERMISSIONS = (
    ('view_channel', 'View Channel'),
    ('send_messages', 'Send Messages'),
    ('embed_links', 'Embed Links'),
)

def _bot_member(guild):
    """The bot's own member object in the guild, or None when unknown."""
    return getattr(guild, 'me', None)

THREAD_PERMISSIONS = (
    ('create_public_threads', 'Create Public Threads'),
    ('send_messages_in_threads', 'Send Messages in Threads'),
)

THREAD_LOCK_PERMISSIONS = (
    ('manage_threads', 'Manage Threads'),  # locks the submissions thread, so it stays read only
)

def _channel_missing(guild, channel, wanted=None) -> list[str] | None:
    """
    The posting permissions the bot lacks in a channel. Everything the
    artfight posts there (prompts, standings, yaps, submissions) needs
    to see the channel, send and embed.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The guild (duck typed)
    :param channel: The text channel (duck typed)
    :param wanted: The (flag, label) pairs to check, POST_PERMISSIONS by default
    :return: Missing permission names, [] when all is fine, None when unknown
    """
    me = _bot_member(guild)
    if me is None or channel is None or not hasattr(channel, 'permissions_for'):
        return None
    try:
        permissions = channel.permissions_for(me)
    except Exception:
        return None
    return [label for flag, label in (wanted or POST_PERMISSIONS) if not getattr(permissions, flag, False)]

def _channel_by_id(guild, channel_id):
    """The guild's text channel with that id, or None."""
    if not channel_id:
        return None
    return next((c for c in getattr(guild, 'text_channels', None) or [] if c.id == channel_id), None)

def _role_access(guild, role_id: int | None, ping_channel=None) -> dict:
    """
    Whether the bot can hand out a role and whether pinging it reaches
    anyone: Manage Roles plus a top role above it, and a mentionable role
    or the Mention Everyone permission (checked in the ping channel when
    known). Unknown facts stay None so stubs and partial caches never
    produce false alarms.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The guild (duck typed)
    :param role_id: The role to check
    :param ping_channel: Optional channel the role gets pinged in
    :return: {'exists', 'name', 'members', 'assignable', 'assign_problem', 'pingable'}
    """
    role = guild.get_role(role_id) if role_id and hasattr(guild, 'get_role') else None
    info = {'exists': role is not None, 'name': getattr(role, 'name', None), 'members': None,
            'assignable': None, 'assign_problem': '', 'pingable': None}
    if role is None:
        return info

    members = getattr(role, 'members', None)
    info['members'] = len(members) if members is not None else None

    me = _bot_member(guild)
    permissions = getattr(me, 'guild_permissions', None) if me is not None else None
    if permissions is None:
        return info

    administrator = bool(getattr(permissions, 'administrator', False))
    top_position = getattr(getattr(me, 'top_role', None), 'position', None)
    position = getattr(role, 'position', None)

    if getattr(role, 'managed', False):
        info['assignable'], info['assign_problem'] = False, 'it is managed by an integration'
    elif not (administrator or getattr(permissions, 'manage_roles', False)):
        info['assignable'], info['assign_problem'] = False, 'Bot is missing the Manage Roles permission'
    elif top_position is not None and position is not None and position >= top_position:
        info['assignable'], info['assign_problem'] = False, "it sits above bot's highest role"
    else:
        info['assignable'] = True

    mention_everyone = administrator or getattr(permissions, 'mention_everyone', False)
    if ping_channel is not None and hasattr(ping_channel, 'permissions_for'):
        try:
            mention_everyone = mention_everyone or getattr(ping_channel.permissions_for(me), 'mention_everyone', False)
        except Exception:
            pass
    info['pingable'] = bool(getattr(role, 'mentionable', False) or mention_everyone)
    return info

def _readiness(repo: ArtfightRepo, guild, guild_id: int) -> list[dict]:
    """
    The Action Center list for the configuration page (also behind the
    overview's attention list and the server home summary): every
    condition the daily run depends on, judged like the cog will, with
    a pointer to where it gets fixed.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The real guild object (duck typed)
    :param guild_id: The guild
    :return: [{'level': 'ok'|'warn'|'bad', 'title', 'detail', 'href', 'action'}], problems first
    """
    checks = []
    base = f'/guild/{guild_id}/artfight'

    def add(level, title, detail='', href=None, action=None):
        checks.append({'level': level, 'title': title, 'detail': detail, 'href': href, 'action': action})

    prompts_channel = _channel_by_id(guild, repo.get_prompts_channel(guild_id))

    # schedule
    start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if start is None or end is None:
        add('bad', 'No dates set', 'Pick a start and an end date, nothing is posted without them.', '#section-schedule', 'Set dates')
    elif end < today:
        add('warn', 'This artfight has ended', f'It ended on {end.isoformat()}. Pick new dates to run another one.', '#section-schedule', 'Set dates')
    else:
        add('ok', 'Dates set', f'{start.isoformat()} to {end.isoformat()}')

    prompt_time = repo.get_next_prompt_hour(guild_id)
    if prompt_time is None:
        add('bad', 'No prompt time', 'Without a prompt time the bot posts nothing at all.', '#section-schedule', 'Set the time')
    elif prompt_time < EARLIEST_PROMPT:
        add('bad', 'The prompt time is too early', f'At {prompt_time.strftime("%H:%M")} UTC the heads-up would fall on the previous UTC day and is never sent. Pick 00:30 or later.',
            '#section-schedule', 'Change the time')
    else:
        add('ok', 'Prompt time set')
    if start and end and (end - start).days + 1 > MAX_DAYS:
        add('warn', f'Longer than {MAX_DAYS} days', 'The calendars on these pages only show three months.', '#section-schedule', 'Check the dates')

    # role
    role_id = repo.get_artfight_role(guild_id)
    if not role_id:
        add('bad', 'No artfight role', 'Pick the role every participant gets. It is pinged daily and colors the embeds.', '#section-general', 'Pick a role')
    else:
        access = _role_access(guild, role_id, prompts_channel)
        if not access['exists']:
            add('bad', 'The artfight role was deleted', 'Pick a new artfight role.', '#section-general', 'Pick a role')
        else:
            label = f"@{access['name']}"
            if access['assignable'] is False:
                add('bad', f'Bot cannot give out {label}', f"Joining fails because {access['assign_problem']}.", '#section-general', 'Check the role')
            if access['pingable'] is False:
                add('warn', 'The daily ping reaches nobody',
                    f'{label} is not mentionable and bot may not mention all roles. Make the role mentionable in the server settings.',
                    '#section-general', 'Check the role')
            if access['assignable'] is not False and access['pingable'] is not False:
                add('ok', f'Artfight role {label}')

    # channels
    for key, label, getter in (
        ('prompts', 'prompts channel', repo.get_prompts_channel),
        ('submissions', 'submissions channel', repo.get_submissions_channel),
    ):
        channel_id = getter(guild_id)
        channel = _channel_by_id(guild, channel_id)
        if not channel_id:
            add('bad', f'No {label}', f'Pick where the {key} go.', '#section-channels', 'Pick a channel')
        elif channel is None:
            add('bad', f'The {label} was deleted', 'Pick another channel.', '#section-channels', 'Pick a channel')
        else:
            missing = _channel_missing(guild, channel)
            if key == 'submissions' and repo.get_submission_thread(guild_id)['enabled']:
                thread_missing = _channel_missing(guild, channel, THREAD_PERMISSIONS)
                missing = (missing or []) + [name for name in (thread_missing or []) if name not in (missing or [])]
            if missing:
                add('bad', f'Bot cannot post in #{channel.name}', 'Missing: ' + ', '.join(missing) + '.', '#section-channels', 'Check the channel')
            else:
                add('ok', f'Posts {key} in #{channel.name}')
            if key == 'submissions' and repo.get_submission_thread(guild_id)['enabled'] \
                    and _channel_missing(guild, channel, THREAD_LOCK_PERMISSIONS):
                add('warn', 'The submissions thread is open for chat',
                    f'Bot locks the thread so only it posts there, that needs Manage Threads in #{channel.name}.',
                    '#section-channels', 'Check the channel')

    # join message
    join = repo.get_join_message(guild_id)
    if join is None:
        add('warn', 'No join message', 'Members can still join with /artfight join, a join message gives them a button.', '#section-join', 'Post it')
    elif _channel_by_id(guild, join[0]) is None:
        add('warn', 'The join message channel is gone', 'Post the join message again.', '#section-join', 'Post it')
    else:
        add('ok', 'Join message posted')

    # teams
    teams = repo.get_teams(guild_id) or {}
    if len(teams) < 2:
        add('warn', 'Fewer than two teams' if teams else 'No teams yet', 'An artfight needs at least two teams.', base + '/teams', 'Add teams')
    blocked = [name for name, team_role in teams.items() if _role_access(guild, team_role)['assignable'] is False]
    if blocked:
        add('bad', 'Bot cannot give out team roles', 'Members cannot join ' + ', '.join(blocked) + '. The roles must sit below bot\'s highest role.', base + '/teams', 'View teams')
    elif len(teams) >= 2:
        add('ok', f'{len(teams)} teams')

    # content
    coverage = _coverage(repo, guild_id)
    if coverage['scheduled']:
        if coverage['prompts_days']:
            add('warn', f"Prompts missing for {_days_label(coverage['prompts_days'])}",
                'Those days post "No prompt set for today".', base + '/prompts', 'Write prompts')
        else:
            add('ok', 'Every prompt written')
        if coverage['yaps_days']:
            add('warn', f"Default yap on {_days_label(coverage['yaps_days'])}",
                'Those days fall back to the built-in placeholder message.', base + '/yaps', 'Write yaps')
        else:
            add('ok', 'Every yap written')

    order = {'bad': 0, 'warn': 1, 'ok': 2}
    checks.sort(key=lambda check: order[check['level']])
    return checks

def _days_label(days: list[int]) -> str:
    """'day 4', 'days 2 and 5', 'days 1, 2 and 6' or '9 days'."""
    if len(days) == 1:
        return f'day {days[0]}'
    if len(days) > 4:
        return f'{len(days)} days'
    return 'days ' + ', '.join(str(day) for day in days[:-1]) + f' and {days[-1]}'

def _shift(time_value: datetime.time, minutes_before: int) -> str:
    """A time some minutes earlier, as HH:MM (wrapping past midnight)."""
    moment = datetime.datetime.combine(datetime.date(2000, 1, 2), time_value) - datetime.timedelta(minutes=minutes_before)
    return moment.strftime('%H:%M')

def _daily_timeline(repo: ArtfightRepo, guild_id: int) -> list[dict]:
    """
    What the bot posts around prompt time each day, as the cog runs it:
    a heads-up 30 minutes before (not on day 1), the standings 5 minutes
    before (not on day 1 or the last day), then the yap and the prompt
    (the last day posts the final results instead).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: [{'key', 'offset', 'time', 'label', 'detail'}], times as HH:MM UTC ('' when unset)
    """
    prompt_time = repo.get_next_prompt_hour(guild_id)
    steps = (
        ('warning', 30, 'Heads-up ping', 'every day except day 1'),
        ('status', 5, 'Standings', 'not on day 1 or the last day'),
        ('prompt', 0, 'Yap and prompt', 'the last day posts the final results instead'),
    )
    return [
        {'key': key, 'offset': offset, 'label': label, 'detail': detail,
         'time': _shift(prompt_time, offset) if prompt_time else ''}
        for key, offset, label, detail in steps
    ]

def _excerpt(text: str, length: int = 70) -> str:
    """The first line of a text, cut at a word boundary."""
    first = (text or '').strip().split('\n', 1)[0].strip()
    if len(first) <= length:
        return first
    cut = first[:length].rsplit(' ', 1)[0]
    return (cut or first[:length]) + '...'

def _day_calendar(repo: ArtfightRepo, guild_id: int, kind: str) -> dict:
    """
    The prompt/yap day calendar: one cell per artfight day with its date,
    content state and run state, laid out in Sunday first weeks like the
    overview calendar. Unscheduled artfights get plain day cells so
    content can still be prepared.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :param kind: 'prompts' or 'yaps'
    :return: {'scheduled', 'cells', 'weeks'}; weeks hold cells or None for blanks
    """
    entries = (repo.get_prompts(guild_id) if kind == 'prompts' else repo.get_yap_messages(guild_id)) or {}
    sent_kind = 'prompt' if kind == 'prompts' else 'yap'
    start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
    scheduled = start is not None and end is not None and end >= start

    if scheduled:
        duration = (end - start).days + 1
    else:
        configured = (int(day) for day in entries if str(day).isdigit())
        duration = max(configured, default=0) or 7

    today = datetime.datetime.now(datetime.timezone.utc).date()
    live_day = _current_day(repo, guild_id) if scheduled and start <= today <= end else None

    cells = []
    for day in range(1, duration + 1):
        value = entries.get(str(day)) or ''
        cell = {
            'day': day, 'value': value, 'excerpt': _excerpt(value),
            'date': None, 'weekday': '', 'short_date': '', 'long_date': '',
            'final': False, 'live': day == live_day,
            'posted': repo.has_sent_message(guild_id, day, sent_kind),
        }
        if scheduled:
            date = start + datetime.timedelta(days=day - 1)
            cell.update({
                'date': date.isoformat(),
                'weekday': date.strftime('%a'),
                'short_date': f"{date.day} {date.strftime('%b')}",
                'long_date': f"{date.strftime('%A')} {date.day} {date.strftime('%B')}",
                'final': date == end,
            })
        cells.append(cell)

    weeks = []
    if scheduled:
        lead = (start.weekday() + 1) % 7          # Sunday first, like the overview
        slots = [None] * lead + cells
        slots += [None] * (-len(slots) % 7)
        weeks = [slots[i:i + 7] for i in range(0, len(slots), 7)]

    return {'scheduled': scheduled, 'cells': cells, 'weeks': weeks}

def _monogram_hue(text: str) -> int:
    """A stable 0..11 hue bucket for monogram orbs."""
    return sum(ord(char) for char in str(text)) % 12

def _day_query(form) -> str:
    """'?day=N' for the day the editor had open, so a save returns to it."""
    raw = str(form.get('active_day', '')).strip()
    return f'?day={int(raw)}' if raw.isdecimal() and 0 < int(raw) < 10000 else ''

def _guild_roles(guild) -> list[dict]:
    """Selectable roles of the guild, excluding @everyone, with colors."""
    roles = list(getattr(guild, 'roles', None) or [])
    entries = []
    for role in roles:
        name = getattr(role, 'name', str(role.id))
        if name == '@everyone':
            continue
        color = _role_hex(role)
        entries.append({
            'id': role.id,
            'name': name,
            'color': color,
            'text_color': _readable_text_color(color),
            # integration and bot roles cannot be given to members
            'pickable': not getattr(role, 'managed', False),
        })
    entries.sort(key=lambda r: r['name'].lower())
    return entries

def _role_hex(role) -> str | None:
    """A role object's color as a css hex string, or None (Discord's 0 means no color)."""
    color = getattr(role, 'color', None)
    try:
        value = int(color) if color is not None else 0
    except (TypeError, ValueError):
        return None
    return f'#{value:06x}' if value else None

def _relative_luminance(red: int, green: int, blue: int) -> float:
    """WCAG relative luminance of an sRGB color."""
    def channel(value: int) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)

def _readable_text_color(hex_color: str | None) -> str | None:
    """
    The role color, darkened in its own hue until it reaches 4.5:1
    against the light panel glass (luminance ~0.62). Keeps every role
    recognisable by hue while guaranteeing legibility, whatever color
    the server picked.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param hex_color: A css hex color like '#aabbcc'
    :return: A legible hex color, or None for missing/invalid input
    """
    if not hex_color:
        return None

    try:
        red, green, blue = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    except (ValueError, IndexError):
        return None

    if (red, green, blue) == (0, 0, 0):
        return None

    max_luminance = (0.62 + 0.05) / 4.5 - 0.05
    factor = 1.0
    while factor > 0.05 and _relative_luminance(int(red * factor), int(green * factor), int(blue * factor)) > max_luminance:
        factor -= 0.04

    return f'#{int(red * factor):02x}{int(green * factor):02x}{int(blue * factor):02x}'

def _role_color_hex(guild, role_id: int | None) -> str | None:
    """The role's color as a css hex string, or None when unresolvable."""
    if not role_id or not hasattr(guild, 'get_role'):
        return None

    role = guild.get_role(role_id)
    color = getattr(role, 'color', None) if role is not None else None
    try:
        return f'#{int(color):06x}' if color is not None else None
    except (TypeError, ValueError):
        return None

def _mention_label(guild, is_role: bool, mention_id: int) -> str:
    """How Discord renders a mention: the resolved name with an @ prefix."""
    if is_role:
        role = guild.get_role(mention_id) if hasattr(guild, 'get_role') else None
        return f"@{getattr(role, 'name', f'role-{mention_id}')}" if role is not None else f'@role-{mention_id}'

    member = guild.get_member(mention_id) if hasattr(guild, 'get_member') else None
    if member is not None:
        return f"@{getattr(member, 'display_name', None) or getattr(member, 'name', f'member-{mention_id}')}"
    return f'@member-{mention_id}'

def _chat_segments(text: str, guild) -> list[dict]:
    """
    Split message text into plain text and mention segments, resolved
    against the guild like Discord would render them.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param text: The raw message text
    :param guild: The real guild object (duck typed)
    :return: A list of {'type': 'text'|'mention', ...} segments
    """
    segments = []
    position = 0

    for match in MENTION_RE.finditer(text):
        if match.start() > position:
            segments.append({'type': 'text', 'text': text[position:match.start()]})
        segments.append({
            'type': 'mention',
            'label': _mention_label(guild, match.group(1) == '&', int(match.group(2)))
        })
        position = match.end()

    if position < len(text):
        segments.append({'type': 'text', 'text': text[position:]})

    return segments or [{'type': 'text', 'text': ''}]

def _current_day(repo: ArtfightRepo, guild_id: int) -> int:
    """The current artfight day, or day 1 when unscheduled."""
    start = repo.get_start_date(guild_id)
    if start is None:
        return 1
    return get_current_artfight_day(start, repo.get_next_prompt_hour(guild_id))

def _preview_day(repo: ArtfightRepo, guild_id: int, raw: str | None) -> int:
    """The requested preview day when valid, else the current day."""
    if raw and str(raw).isdecimal():
        duration = repo.get_duration_in_days(guild_id)
        day = int(raw)
        if duration is None or 1 <= day <= max(duration, day):
            return day
    return _current_day(repo, guild_id)

def _safe_int(raw, default: int = 0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default

def _team_anchor(name: str) -> str:
    """A page anchor for a team panel, from its name."""
    slug = re.sub(r'[^a-z0-9]+', '-', str(name).lower()).strip('-')
    return 'team-' + (slug or 'unnamed')

def _bar_class(value: int, top: int) -> str:
    """A p-NN width class (5% steps) for a value relative to the top value."""
    if top <= 0 or value <= 0:
        return 'p-0'
    return f'p-{max(5, min(100, round(value / top * 20) * 5))}'

def _team_tables(repo: ArtfightRepo, guild, guild_id: int) -> list[dict]:
    """
    Team/member rows for the teams page and the standings, ranked by
    score, tolerant of corrupt entries. Each team and member carries a
    bar width relative to the leader for the scoreboard.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The real guild object (duck typed)
    :param guild_id: The guild
    :return: Ranked team dicts with their members
    """
    teams = repo.get_teams(guild_id)
    tables = []
    for team_name, role_id in teams.items():
        members = repo.get_team_members(guild_id, team_name) or {}
        rows = []
        for user_id, data in members.items():
            try:
                points = int(data.get('points', 0))
            except (TypeError, ValueError):
                points = 0
            member = guild.get_member(int(user_id)) if str(user_id).isdigit() and hasattr(guild, 'get_member') else None
            name = getattr(member, 'display_name', None) or f'member {user_id}'
            rows.append({
                'user_id': user_id,
                'display_name': name,
                'monogram': name[:1].upper(),
                'hue': _monogram_hue(user_id),
                'points': points,
                'submissions': len(data.get('submissions', {})),
            })
        rows.sort(key=lambda row: row['points'], reverse=True)
        top_points = rows[0]['points'] if rows else 0
        for row in rows:
            row['bar'] = _bar_class(row['points'], top_points)
        try:
            score = int(repo.get_team_score(guild_id, team_name) or 0)
        except (TypeError, ValueError):
            score = 0
        tables.append({
            'name': team_name,
            'role_id': role_id,
            'score': score,
            'member_count': len(rows),
            'members': rows,
        })
    tables.sort(key=lambda team: team['score'], reverse=True)

    top_score = tables[0]['score'] if tables else 0
    used = set()
    for index, team in enumerate(tables):
        anchor = _team_anchor(team['name'])
        while anchor in used:
            anchor += '-x'
        used.add(anchor)
        team['anchor'] = anchor
        team['rank'] = index + 1
        team['bar'] = _bar_class(team['score'], top_score)
        team['lead'] = team['score'] - tables[index + 1]['score'] if index + 1 < len(tables) else None
        team['behind'] = top_score - team['score'] if index else None
    return tables

def _schedule_calendar(repo: ArtfightRepo, guild_id: int) -> list[dict] | None:
    """
    Month grids covering the artfight period, each cell knowing whether
    it is inside the range, which artfight day it is, and whether it is
    today.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild to build the calendar for
    :return: [{'label', 'weeks'}] month grids, or None when unscheduled
    """
    start = repo.get_start_date(guild_id)
    end = repo.get_end_date(guild_id)

    if start is None or end is None:
        return None

    today = datetime.datetime.now(datetime.timezone.utc).date()
    months = []
    cursor = start.replace(day=1)
    last_month = end.replace(day=1)

    # Sunday first, matching the S M T W T F S header (monthcalendar is Monday first)
    sunday_first = _calendar.Calendar(firstweekday=6)

    while cursor <= last_month and len(months) < 3:
        weeks = []
        for week in sunday_first.monthdayscalendar(cursor.year, cursor.month):
            row = []
            for day_number in week:
                cell = {'day': None, 'in': False, 'today': False, 'af_day': None, 'final': False}
                if day_number:
                    date = datetime.date(cursor.year, cursor.month, day_number)
                    cell['day'] = day_number
                    cell['today'] = date == today
                    if start <= date <= end:
                        cell['in'] = True
                        cell['af_day'] = (date - start).days + 1
                        cell['final'] = date == end
                row.append(cell)
            weeks.append(row)

        months.append({'label': cursor.strftime('%B %Y'), 'weeks': weeks})
        cursor = (cursor + datetime.timedelta(days=32)).replace(day=1)

    return months

def _mention_resolver(guild, names: dict | None = None):
    """
    Mention labels for previews: roles, members and channels resolved
    against the guild, sample members from the names map.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The real guild object (duck typed)
    :param names: Optional {member id: name} for sample data
    :return: (kind, id) -> label or None
    """
    def resolve(kind: str, mention_id: int):
        if kind == 'role':
            role = guild.get_role(mention_id) if hasattr(guild, 'get_role') else None
            return getattr(role, 'name', None)
        if kind == 'user':
            if names and mention_id in names:
                return names[mention_id]
            member = guild.get_member(mention_id) if hasattr(guild, 'get_member') else None
            return getattr(member, 'display_name', None) or getattr(member, 'name', None)
        channel = _channel_by_id(guild, mention_id)
        return getattr(channel, 'name', None)
    return resolve

def _preview_messages(guild, parts: list[dict], names: dict | None = None) -> list[dict]:
    """
    Rendered previews for a run of bot messages.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The real guild object (duck typed)
    :param parts: [{'content': str, 'title': str|None, 'description': str|None}]
    :param names: Optional sample member names
    :return: [{'html', 'embed', 'counts'}] for _messages_fragment.html
    """
    resolve = _mention_resolver(guild, names)
    out = []
    for part in parts:
        content = part.get('content') or ''
        embed = None
        counts = []
        if content:
            counts.append({'label': 'text', 'used': results.discord_length(content), 'limit': results.MESSAGE_LIMIT})
        if part.get('title') is not None or part.get('description') is not None:
            title, description = part.get('title') or '', part.get('description') or ''
            embed = {'title': discord_message(title, resolve) if title else '', 'html': discord_message(description, resolve)}
            counts.append({'label': 'embed title', 'used': results.discord_length(title), 'limit': results.EMBED_TITLE_LIMIT})
            counts.append({'label': 'embed text', 'used': results.discord_length(description), 'limit': results.EMBED_DESCRIPTION_LIMIT})
        out.append({'html': discord_message(content, resolve) if content else Markup(''), 'embed': embed, 'counts': counts})
    return out

def _sample_artfight(repo: ArtfightRepo, guild_id: int) -> dict:
    """
    A sample artfight played with the server's scoring rules, its real
    teams (or two stand-ins) and its dates, for previews.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: samples.build() output
    """
    teams = results.ranked_teams(repo, guild_id)
    if len(teams) < 2:
        teams = [{'name': 'Sun', 'role_id': None}, {'name': 'Moon', 'role_id': None}]
    start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
    duration = (end - start).days + 1 if start and end and end >= start else 7
    return samples.build(scoring.rules_for(repo, guild_id), teams, min(duration, 31),
                         repo.get_prompts(guild_id) or {}, end, seed=guild_id)

def _preview_teams(repo: ArtfightRepo, guild_id: int, mode: str) -> list[dict]:
    """The ranked teams for a results preview: as they stand, tied at the top, or a sample artfight's scores."""
    if mode == 'sample':
        return _sample_artfight(repo, guild_id)['teams']
    teams = results.ranked_teams(repo, guild_id)
    if mode == 'tie' and len(teams) > 1:
        teams[1] = dict(teams[1], score=teams[0]['score'])
    return teams

def _standings_preview(repo: ArtfightRepo, real_guild, guild_id: int, points_name: str | None = None,
                       templates: dict | None = None, mode: str = 'current') -> list[dict]:
    """The daily standings as the bot posts them, for previews."""
    templates = templates or results.merged_templates(repo.get_message_templates(guild_id))
    text = results.render_standings(
        _preview_teams(repo, guild_id, mode), points_name or repo.get_points_name(guild_id),
        repo.get_artfight_role(guild_id), templates, results.year_of(repo, guild_id))
    return _preview_messages(real_guild, [{'content': message} for message in results.pack_messages([text])])

def _coverage(repo: ArtfightRepo, guild_id: int) -> dict:
    """
    Content readiness for the readiness checks: which days are still
    missing a prompt or a yap, or whether everything is complete. The
    last day is left out (the cog posts the final results then, its
    prompt and yap are never sent), and so are days already posted
    (writing them now changes nothing on Discord).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild to check
    :return: {'scheduled', 'duration', 'prompts_days', 'yaps_days', 'prompts_label', 'yaps_label', 'complete'}
    """
    duration = repo.get_duration_in_days(guild_id)

    if duration is None:
        return {'scheduled': False, 'duration': 0, 'prompts_days': [], 'yaps_days': [],
                'prompts_label': '', 'yaps_label': '', 'complete': False}

    prompts = repo.get_prompts(guild_id) or {}
    yaps = repo.get_yap_messages(guild_id) or {}

    content_days = range(1, duration)
    missing_prompts = [day for day in content_days
                       if not prompts.get(str(day)) and not repo.has_sent_message(guild_id, day, 'prompt')]
    missing_yaps = [day for day in content_days
                    if not yaps.get(str(day)) and not repo.has_sent_message(guild_id, day, 'yap')]

    def label(missing: list[int]) -> str:
        if not missing:
            return ''
        if len(missing) == 1:
            return f'day {missing[0]}'
        if len(missing) > 8:
            return f'{len(missing)} of {duration} days'
        joined = ', '.join(str(day) for day in missing[:-1])
        return f'days {joined} and {missing[-1]}'

    return {
        'scheduled': True,
        'duration': duration,
        'prompts_days': missing_prompts,
        'yaps_days': missing_yaps,
        'prompts_label': label(missing_prompts) if missing_prompts else '',
        'yaps_label': label(missing_yaps) if missing_yaps else '',
        'complete': not missing_prompts and not missing_yaps,
    }

def _until(moment: datetime.datetime, now: datetime.datetime) -> str:
    """How far away a moment is, in words: 'in 40 minutes', 'in 5 hours', 'in 3 days'."""
    minutes = max(0, int((moment - now).total_seconds() // 60))
    if minutes < 60:
        return f"in {minutes} minute{'' if minutes == 1 else 's'}"
    hours = minutes // 60
    if hours < 48:
        return f"in {hours} hour{'' if hours == 1 else 's'}"
    return f'in {hours // 24} days'

def _attention(repo: ArtfightRepo, guild, guild_id: int) -> list[dict]:
    """
    The overview's attention list. First what the readiness checks flag
    (blocking problems, then soft ones), then prompt and yap coverage:
    each with a strip of every day (written, missing, posted, final)
    and, when the next day to go out has nothing written, how soon that
    happens. Empty when all is well.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The real guild object (duck typed)
    :param guild_id: The guild
    :return: [{'kind': 'check'|'content', 'level': 'bad'|'warn'|'info', 'title', 'detail', 'href', 'action', ...}]
    """
    base = f'/guild/{guild_id}/artfight'
    items = []
    for check in _readiness(repo, guild, guild_id):
        href = check['href'] or ''
        if check['level'] == 'ok' or href.endswith(('/prompts', '/yaps')):
            continue
        items.append({**check, 'kind': 'check', 'href': base + '/config' + href if href.startswith('#') else href})

    start = repo.get_start_date(guild_id)
    prompt_time = repo.get_next_prompt_hour(guild_id)
    now = datetime.datetime.now(datetime.timezone.utc)

    for kind, level, noun, missing_text, detail in (
        ('prompts', 'warn', 'prompt', 'have no prompt', 'Those days post "No prompt set for today".'),
        ('yaps', 'info', 'yap', 'use the default yap', 'The built-in placeholder message goes out instead.'),
    ):
        days = _day_calendar(repo, guild_id, kind)
        if not days['scheduled']:
            continue
        content = [cell for cell in days['cells'] if not cell['final']]
        missing = [cell for cell in content if not cell['value'] and not cell['posted']]
        if not missing:
            continue

        next_cell, next_when = None, ''
        if prompt_time is not None:
            for cell in content:
                moment = datetime.datetime.combine(
                    start + datetime.timedelta(days=cell['day'] - 1), prompt_time, tzinfo=datetime.timezone.utc)
                if moment > now and not cell['posted']:
                    next_cell, next_when = cell, _until(moment, now)
                    break

        strip = []
        for cell in days['cells']:
            if cell['final']:
                state, note = 'final', 'the final results go out instead'
            elif cell['posted']:
                state, note = 'posted', 'already posted'
            elif cell['value']:
                state, note = 'written', _excerpt(cell['value'], 40)
            else:
                state, note = 'missing', f'no {noun} yet' if kind == 'prompts' else 'default yap'
            strip.append({
                'day': cell['day'], 'state': state,
                'next': next_cell is not None and cell['day'] == next_cell['day'],
                'title': f"Day {cell['day']}, {cell['weekday']} {cell['short_date']}: {note}",
                'href': f"{base}/results?part=final" if cell['final'] else f"{base}/{kind}?day={cell['day']}",
            })

        urgent = None
        if next_cell is not None and not next_cell['value']:
            urgent = f"Day {next_cell['day']} goes out {next_when} " + ('without a prompt.' if kind == 'prompts' else 'with the default yap.')

        items.append({
            'kind': 'content', 'level': level,
            'title': f'{len(missing)} of {len(content)} days {missing_text}',
            'detail': detail, 'strip': strip, 'urgent': urgent,
            'href': f"{base}/{kind}?day={missing[0]['day']}", 'action': f'Write {noun}s',
        })

    order = {'bad': 0, 'warn': 1, 'info': 2}
    items.sort(key=lambda item: order[item['level']])
    return items

# --- scoring: the form, the explanations, the examples ---

VARIABLE_GROUPS = {
    'base': 'piece', 'shaded': 'piece', 'background': 'piece',
    'enemies': 'chars', 'friendlies': 'chars', 'characters': 'chars', 'artists': 'chars',
    'friendly_fire': 'value', 'day_multiplier': 'mult', 'prompt_multiplier': 'mult',
}

VARIABLE_SOURCES = {
    'base': 'The type picked in the DM flow ("What type of submission is this?")',
    'shaded': '"Is this shaded?"',
    'background': '"Is there a background?"',
    'enemies': 'The character owners from other teams',
    'friendlies': 'The character owners from the submitter\'s team, the submitter included',
    'characters': '"How many characters are in your attack?"',
    'artists': '"Did you collaborate with anyone?" plus the submitter',
    'friendly_fire': 'Set below, under Characters',
    'day_multiplier': 'Set below, under Bonus days',
    'prompt_multiplier': 'The prompt picked in /artfight submit and when it was submitted',
}

PROMPT_KINDS = (
    ('current', 'The current prompt'),
    ('grace', 'The previous prompt, in the grace period'),
    ('late', 'An older prompt'),
    ('unrelated', 'Unrelated art, no prompt'),
)

def _number(value) -> str:
    """A number for display: whole numbers without decimals, others with up to four digits."""
    value = float(value)
    if value.is_integer():
        return f'{int(value):,}'
    return f'{value:.4f}'.rstrip('0').rstrip('.')

def _scoring_from_form(form) -> tuple[dict, list[str]]:
    """
    The scoring rules as submitted, unrepaired, plus everything wrong
    with them in words. The rules are complete (defaults fill in fields
    the form did not send).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param form: The submitted form
    :return: (rules, problems)
    """
    rules = scoring.normalise_rules(None)
    problems = []

    if 'type_label' in form:
        labels, points, keys = form.getlist('type_label'), form.getlist('type_points'), form.getlist('type_key')
        types, used = [], set()
        for index, label in enumerate(labels):
            label = str(label).strip()
            raw_points = str(points[index] if index < len(points) else '').strip()
            if not label and not raw_points:
                continue
            if not label:
                problems.append(f'Submission type {index + 1} needs a name')
                continue
            if len(label) > 80:
                problems.append(f'"{label[:20]}..." is longer than 80 characters')
                continue
            try:
                value = int(raw_points)
            except ValueError:
                problems.append(f'{label}: the points must be a whole number')
                continue
            if not 0 <= value <= 1000:
                problems.append(f'{label}: the points must be between 0 and 1000')
                continue
            key = scoring._slug(str(keys[index] if index < len(keys) else '').strip() or label)
            while key in used:
                key += '_2'
            used.add(key)
            types.append({'key': key, 'label': label, 'points': value})
        rules['types'] = types

    for key, label, kind, low, high in scoring.NUMBERS:
        if key not in form:
            continue
        raw = str(form.get(key, '')).strip().replace(',', '.')
        try:
            value = int(raw) if kind is int else float(raw)
        except ValueError:
            problems.append(f'{label} must be {"a whole number" if kind is int else "a number"}')
            continue
        if not low <= value <= high:
            problems.append(f'{label} must be between {_number(low)} and {_number(high)}')
            continue
        rules[key] = int(value) if float(value).is_integer() else value

    if str(form.get('collab_mode', '')) in scoring.COLLAB_MODES:
        rules['collab_mode'] = str(form.get('collab_mode'))
    if str(form.get('rounding', '')) in scoring.ROUNDING:
        rules['rounding'] = str(form.get('rounding'))
    if 'formula' in form:
        rules['formula'] = ' '.join(str(form.get('formula', '')).split())

    problems += scoring.validate(rules)
    return rules, problems

def _formula_view(rules: dict, values: dict | None = None) -> list[dict]:
    """The formula as display tokens, variables optionally replaced by their values."""
    out = []
    for token in scoring.tokens(rules['formula']):
        entry = dict(token, group=VARIABLE_GROUPS.get(token['text'], ''))
        if token['kind'] == 'op':
            entry['text'] = {'*': '\u00d7', '/': '\u00f7', '-': '\u2212'}.get(token['text'], token['text'])
        if values is not None and token['kind'] == 'var':
            entry['value'] = _number(values[token['text']])
        out.append(entry)
    return out

def _worked(rules: dict, title: str, story: str, type_key: str, shaded: bool, background: bool,
            enemies: int, friendlies: int, kind: str, prompt_day: int, artists: int = 1) -> dict:
    """One worked example: what was submitted, the formula with the numbers in, every step."""
    try:
        result = scoring.score(rules, type_key, shaded, background, enemies, friendlies, kind, prompt_day, artists)
    except scoring.FormulaError as error:
        return {'title': title, 'story': story, 'error': str(error)}
    raw, rounded = result['raw'], result['rounded']
    return {
        'title': title,
        'story': story,
        'inputs': [
            scoring.type_label(rules, type_key),
            'shaded' if shaded else 'not shaded',
            'background' if background else 'no background',
            f"{enemies} enem{'y' if enemies == 1 else 'ies'}",
            f"{friendlies} friendl{'y' if friendlies == 1 else 'ies'}",
            dict(PROMPT_KINDS)[kind].lower() + (f' (day {prompt_day})' if prompt_day else ''),
        ] + ([f'{artists} artists'] if artists > 1 else []),
        'tokens': _formula_view(rules, result['values']),
        'raw': _number(raw),
        'rounded': _number(rounded),
        'rounding_note': '' if float(raw).is_integer() else f'{_number(raw)} rounds to {rounded}',
        'clamped': result['clamped'],
        'final': result['final'],
        'shares': result['shares'] if artists > 1 else [],
    }

def _scoring_examples(rules: dict) -> list[dict]:
    """
    Worked examples covering every rule: extras per enemy, friendly fire,
    a bonus day, the grace period, a late prompt, a collab split and
    unrelated art, with the server's own types and numbers.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param rules: The scoring rules
    :return: Worked example dicts
    """
    by_points = sorted(rules['types'], key=lambda t: t['points'])
    best, simple = by_points[-1], by_points[0]
    middle = by_points[len(by_points) // 2]
    bonus_day = rules['bonus_every'] or 0
    normal_day = next((day for day in range(1, 8) if not bonus_day or day % bonus_day), 1)
    examples = [
        _worked(rules, 'Two enemies, all the extras', f"A {best['label'].lower()} piece, shaded and with a background, of two characters from the other team.",
                best['key'], True, True, 2, 0, 'current', normal_day),
        _worked(rules, 'Friendly fire', f"A {simple['label'].lower()} of one enemy character plus your own character.",
                simple['key'], False, False, 1, 1, 'current', normal_day),
    ]
    if bonus_day:
        examples.append(_worked(rules, f'Bonus day (day {bonus_day})', f"A {middle['label'].lower()} of one enemy for the prompt of day {bonus_day}, a bonus day.",
                                middle['key'], True, False, 1, 0, 'current', bonus_day))
    if rules['grace_minutes']:
        examples.append(_worked(rules, 'Grace period', f"A shaded {middle['label'].lower()} for yesterday's prompt, submitted in the first {rules['grace_minutes']} minutes after today's prompt dropped.",
                                middle['key'], True, False, 1, 0, 'grace', normal_day + 1))
    examples += [
        _worked(rules, 'Late', 'A prompt from two days ago.', best['key'], True, True, 2, 0, 'late', normal_day),
        _worked(rules, 'A collab of three', f"Three artists of one team made a shaded {best['label'].lower()} with a background, of one enemy and one of their own characters.",
                best['key'], True, True, 1, 1, 'current', normal_day, 3),
        _worked(rules, 'Unrelated art', 'Art that is not made for any prompt.', middle['key'], False, False, 1, 0, 'unrelated', 0),
    ]
    return examples

def _calculator_inputs(form, rules: dict) -> dict:
    """The calculator's inputs from the form, kept inside sensible bounds."""
    def number(name, default, low, high):
        try:
            return max(low, min(high, int(str(form.get(name, default)).strip() or default)))
        except ValueError:
            return default
    index = number('calc_type', len(rules['types']) - 1, 0, max(0, len(rules['types']) - 1))
    kind = str(form.get('calc_prompt', 'current'))
    return {
        'type_index': index,
        'type_key': rules['types'][index]['key'] if rules['types'] else '',
        'shaded': str(form.get('calc_shaded', '')) == '1',
        'background': str(form.get('calc_background', '')) == '1',
        'enemies': number('calc_enemies', 1, 0, 50),
        'friendlies': number('calc_friendlies', 0, 0, 50),
        'kind': kind if kind in dict(PROMPT_KINDS) else 'current',
        'day': number('calc_day', 1, 1, 365),
        'prompt_day': 0 if kind == 'unrelated' else number('calc_day', 1, 1, 365),
        'artists': number('calc_artists', 1, 1, 10),
    }

def _calculation(rules: dict, inputs: dict) -> dict:
    """The calculator's result with every step."""
    try:
        result = scoring.score(rules, inputs['type_key'], inputs['shaded'], inputs['background'], inputs['enemies'],
                               inputs['friendlies'], inputs['kind'], inputs['prompt_day'], inputs['artists'])
    except scoring.FormulaError as error:
        return {'error': str(error)}
    # the cap follows the day it is when submitting: a day after the prompt in the grace period, later when late
    today = inputs['day'] + {'grace': 1, 'late': 2}.get(inputs['kind'], 0)
    cap = scoring.character_cap(rules, today)
    characters = inputs['enemies'] + inputs['friendlies']
    return {
        'tokens': _formula_view(rules, result['values']),
        'raw': _number(result['raw']),
        'rounded': result['rounded'],
        'rounding_note': '' if float(result['raw']).is_integer() else f"{_number(result['raw'])} rounds to {result['rounded']}",
        'clamped': result['clamped'],
        'final': result['final'],
        'shares': result['shares'] if inputs['artists'] > 1 else [],
        'team_total': sum(result['shares']),
        'over_cap': cap is not None and characters > cap,
        'cap': cap,
    }

# --- the submissions gallery ---

def _artfight_member(repo: ArtfightRepo, guild_id: int, member) -> bool:
    """Members with the artfight role (or on a team) may browse the submissions."""
    role_id = repo.get_artfight_role(guild_id)
    if role_id and any(getattr(role, 'id', None) == role_id for role in getattr(member, 'roles', None) or []):
        return True
    return any(repo.get_team_member(guild_id, team, member.id) is not None for team in repo.get_teams(guild_id) or {})

def _pieces(repo: ArtfightRepo, guild, guild_id: int) -> list[dict]:
    """
    Every submitted piece, newest first. A collab is one piece with one
    entry per artist; the submitter comes first.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The real guild object, for names
    :param guild_id: The guild
    :return: Piece dicts for the gallery
    """
    repo.ensure_submission_ids(guild_id)
    prompts = repo.get_prompts(guild_id) or {}
    teams = repo.get_teams(guild_id) or {}
    groups = {}
    for team_name, user_id, url, entry in repo.iter_submission_entries(guild_id):
        piece = groups.setdefault(url, {
            'url': url, 'sid': entry.get('sid'), 'title': entry.get('title') or 'Untitled', 'team': team_name,
            'role_id': teams.get(team_name), 'prompt_day': entry.get('prompt_day'), 'datetime': str(entry.get('datetime') or ''),
            'entries': [], 'victim_ids': [], 'posts': entry.get('posts') if isinstance(entry.get('posts'), dict) else {},
            'submitter': entry.get('submitter'),
        })
        piece['entries'].append({'team': team_name, 'user_id': int(user_id), 'points': _safe_int(entry.get('points'))})
        for victim in entry.get('victims') or []:
            if str(victim).isdigit() and int(victim) not in piece['victim_ids']:
                piece['victim_ids'].append(int(victim))
        if entry.get('datetime') and str(entry['datetime']) < piece['datetime']:
            piece['datetime'] = str(entry['datetime'])

    def name(user_id: int) -> str:
        member = guild.get_member(user_id) if hasattr(guild, 'get_member') else None
        return getattr(member, 'display_name', None) or f'member {user_id}'

    pieces = []
    for piece in groups.values():
        submitter = piece['submitter'] if isinstance(piece['submitter'], int) else max(piece['entries'], key=lambda e: e['points'])['user_id']
        piece['entries'].sort(key=lambda e: (e['user_id'] != submitter, -e['points']))
        piece['artists'] = [{'id': e['user_id'], 'name': name(e['user_id']), 'points': e['points']} for e in piece['entries']]
        piece['victims'] = [{'id': v, 'name': name(v)} for v in piece['victim_ids']]
        piece['points'] = sum(e['points'] for e in piece['entries'])
        day = piece['prompt_day']
        piece['prompt'] = prompts.get(str(day)) if day else None
        piece['when'] = piece['datetime'][:16].replace('T', ' ')
        piece['search'] = ' '.join(str(part) for part in [
            piece['title'], f"#{piece['sid']}", piece['sid'], piece['team'], piece['prompt'] or '', f'day {day}' if day else 'unrelated',
            *[f"{a['name']} {a['id']}" for a in piece['artists']], *[f"{v['name']} {v['id']}" for v in piece['victims']],
            piece['posts'].get('message_id', ''), piece['posts'].get('thread_message_id', ''),
        ]).lower()
        pieces.append(piece)
    pieces.sort(key=lambda p: (p['datetime'], p['sid'] or 0), reverse=True)
    return pieces

def _filter_pieces(pieces: list[dict], query: str, team: str, day: str) -> list[dict]:
    """Search: every word must appear (title, people, ids, message ids); team and day filters."""
    words = [word.lstrip('#') if word.startswith('#') and word[1:].isdigit() else word for word in query.lower().split()]
    out = []
    for piece in pieces:
        if team and piece['team'] != team:
            continue
        if day == 'unrelated' and piece['prompt_day']:
            continue
        if day.isdecimal() and piece['prompt_day'] != int(day):
            continue
        if all(word in piece['search'] for word in words):
            out.append(piece)
    return out

def _join_context(repo: ArtfightRepo, guild_id: int) -> dict:
    """
    The join message section: every phase with its text and when it
    starts, the closing day and the phase it is in now.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: {'close_day', 'now', 'phases', 'teams'}
    """
    settings = repo.get_join_settings(guild_id)
    moments = phase_moments(repo, guild_id) or {}
    def when(moment):
        return f"{moment.strftime('%A')} {moment.day} {moment.strftime('%B')}, {moment.strftime('%H:%M')} UTC" if moment else ''
    starts = {
        'before': 'Once posted',
        'started': f"From the first prompt, {when(moments.get('start'))}" if moments else 'From the first prompt',
        'closed': (f"From the prompt of day {settings['close_day']}, {when(moments.get('close'))}" if settings['close_day'] else 'Not used, joining stays open'),
        'ended': f"From the final results, {when(moments.get('end'))}" if moments else 'From the final results',
    }
    return {
        'close_day': settings['close_day'],
        'now': join_phase(repo, guild_id),
        'phases': [{'key': phase, 'label': JOIN_PHASE_LABELS[phase], 'starts': starts[phase],
                    'text': settings['texts'].get(phase) or DEFAULT_JOIN_TEXTS[phase], 'default': DEFAULT_JOIN_TEXTS[phase]}
                   for phase in JOIN_PHASES],
        'teams': list((repo.get_teams(guild_id) or {}).items())[:24],
    }

def _server_checks(guild) -> list[dict]:
    """
    Server wide permissions the artfight needs, for the setup page where
    no role or channel is picked yet.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: The real guild object (duck typed)
    :return: [{'name', 'why', 'ok', 'optional'}], empty when the bot member is unknown
    """
    me = _bot_member(guild)
    permissions = getattr(me, 'guild_permissions', None) if me is not None else None
    if permissions is None:
        return []
    administrator = bool(getattr(permissions, 'administrator', False))
    rows = (
        ('manage_roles', 'Manage Roles', 'gives participants their artfight and team roles', False),
        ('send_messages', 'Send Messages', 'posts the prompts, standings and yaps', False),
        ('embed_links', 'Embed Links', 'shows the prompt and standings embeds', False),
        ('mention_everyone', 'Mention All Roles', 'lets the daily ping reach a role that is not mentionable', True),
        ('manage_threads', 'Manage Threads', 'keeps the submissions thread read only', True),
    )
    return [
        {'name': name, 'why': why, 'optional': optional,
         'ok': administrator or bool(getattr(permissions, flag, False))}
        for flag, name, why, optional in rows
    ]

def build_artfight_plugin(repo: ArtfightRepo, notify_config_changed: Callable[[int], None] | None = None,
                          actions=None) -> WebPlugin:
    """
    Builds the artfight web plugin: setup, read pages and the mutation
    forms. The plugin is available in every server; until a server is
    set up its pages show the setup page instead. The submissions
    gallery and the preview stylesheet sit on the member router, so
    members with the artfight role or a team may open them too. The
    notify callback wakes the cog's scheduler after configuration
    changes that affect activity or scheduled times.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository shared with the cog
    :param notify_config_changed: Hook fired after scheduling relevant mutations
    :param actions: What the bot does on Discord for the panel (modules.artfight.WebActions): post the
                    join message, take roles away, update and delete submission posts, renew image links;
                    every method returns a concurrent future
    :return: The WebPlugin to register with the WebAdminServer
    """
    router = APIRouter()
    member_router = APIRouter()
    notify = notify_config_changed

    def render(request: Request, template: str, guild_id: int, **context):
        web_admin = request.app.state.web_admin
        return web_admin.render(
            request, f'artfight/{template}',
            guild_id=guild_id,
            plugin_nav=NAV_ITEMS,
            plugin_static='/plugin-static/artfight',
            summary=artfight_summary(repo, guild_id),
            **context
        )

    def page(request: Request, guild_id: int):
        return f'/guild/{current_guild(request).id}/artfight'

    def needs_setup(request: Request, guild_id: int) -> RedirectResponse | None:
        """Pages of a server that is not set up lead to the setup page."""
        if repo.has_guild_entry(current_guild(request).id):
            return None
        return RedirectResponse(page(request, guild_id), status_code=303)

    def blocked_mutation(request: Request, guild_id: int) -> RedirectResponse | None:
        """Writes into a server that is not set up are refused, never implicit setups."""
        if repo.has_guild_entry(current_guild(request).id):
            return None
        flash(request, 'error', 'Set up Artfight in this server first')
        return RedirectResponse(page(request, guild_id), status_code=303)

    def real_guild_of(request: Request):
        return request.app.state.bot.get_guild(current_guild(request).id)

    # --- overview and first time setup ---

    @router.get('')
    def overview(request: Request, guild_id: int):
        guild = current_guild(request)
        real_guild = real_guild_of(request)

        if not repo.has_guild_entry(guild.id):
            return render(
                request, 'setup.html', guild.id,
                page_title=f'Set up Artfight | {guild.name}',
                server_checks=_server_checks(real_guild)
            )

        data = _guild_data(repo, guild.id)
        teams = _team_tables(repo, real_guild, guild.id)
        return render(
            request, 'overview.html', guild.id,
            page_title=f'Artfight | {guild.name}',
            active_path='',
            data=data,
            day=_current_day(repo, guild.id),
            team_tables=teams,
            team_total=sum(team['score'] for team in teams),
            calendar=_schedule_calendar(repo, guild.id),
            attention=_attention(repo, real_guild, guild.id),
            world_pins=_world_pins(),
            role_names={r['id']: r['name'] for r in _guild_roles(real_guild)},
            role_channels={c['id']: c['name'] for c in _guild_channels(real_guild)}
        )

    @router.post('/setup', dependencies=[Depends(require_csrf)])
    async def set_up(request: Request, guild_id: int):
        """
        First time setup from the panel: creates the server's artfight
        entry. This is the only way to set up artfight in a server, there
        is no Discord command for it.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        guild = current_guild(request)
        user = get_session_user(request)

        if not repo.has_guild_entry(guild.id):
            repo.ensure_guild_entry(guild.id)
            audit_log('artfight.setup', user.id, user.username, f'guild {guild.id}')
            flash(request, 'ok', 'Artfight is set up. Pick a role, the channels and the dates to get going.')

        return RedirectResponse(page(request, guild_id) + '/config', status_code=303)

    # --- configuration ---

    @router.get('/config')
    def configuration(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect

        guild = current_guild(request)
        real_guild = real_guild_of(request)
        data = _guild_data(repo, guild.id)
        prompts_channel = _channel_by_id(real_guild, data['prompts_channel'])
        roles = _guild_roles(real_guild)
        for role in roles:
            role['access'] = _role_access(real_guild, role['id'], prompts_channel)

        return render(
            request, 'config.html', guild.id,
            page_title=f'Artfight config | {guild.name}',
            active_path='/config',
            data=data,
            roles=roles,
            role_names={r['id']: r['name'] for r in roles},
            channel_groups=_channel_groups(real_guild),
            checks=_readiness(repo, real_guild, guild.id),
            timeline=_daily_timeline(repo, guild.id),
            calendar=_schedule_calendar(repo, guild.id),
            world_pins=_world_pins(),
            join=_join_context(repo, guild.id),
            thread=repo.get_submission_thread(guild.id),
            join_channel=(data['join_message'] or (data['prompts_channel'], None))[0],
            preview_messages=_standings_preview(repo, real_guild, guild.id),
            preview_bot=_bot_identity(request.app.state.bot),
            preview_time=_post_time(repo, guild.id, minutes_before=5)
        )

    @router.post('/config', dependencies=[Depends(require_csrf)])
    async def save_configuration(request: Request, guild_id: int):
        """
        Save the general, schedule and channel settings from one form.
        Empty fields clear their setting (an empty points name keeps the
        current one), so the artfight can be fully unscheduled from the
        panel. Dates starting after the previous run ended start a new run.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()
        errors = []

        def text(name: str) -> str:
            return str(form.get(name, '')).strip()

        # validate everything first: a rejected form must write nothing
        role_raw = text('artfight_role')
        if role_raw and not role_raw.isdecimal():
            errors.append('invalid artfight role')

        points_name = text('points_name')

        dates = {}
        for key, label in (('start_date', 'start date'), ('end_date', 'end date')):
            raw = text(key)
            dates[key] = None
            if raw:
                try:
                    dates[key] = datetime.date.fromisoformat(raw)
                except ValueError:
                    errors.append(f'invalid {label} (use YYYY-MM-DD)')

        if dates['start_date'] and dates['end_date'] and dates['end_date'] < dates['start_date']:
            errors.append('end date is before the start date')
        elif dates['start_date'] and dates['end_date'] and (dates['end_date'] - dates['start_date']).days + 1 > MAX_DAYS:
            errors.append(f'an artfight can last at most {MAX_DAYS} days')

        prompt_time = None
        time_raw = text('prompt_time')
        if time_raw:
            try:
                prompt_time = datetime.time.fromisoformat(time_raw)
            except ValueError:
                errors.append('invalid prompt time (use HH:MM)')
        if prompt_time and prompt_time < EARLIEST_PROMPT:
            errors.append('pick a prompt time of 00:30 UTC or later, the heads-up goes out 30 minutes before it on the same UTC day')

        real_guild = real_guild_of(request)
        if role_raw.isdecimal():
            role = real_guild.get_role(int(role_raw)) if hasattr(real_guild, 'get_role') else None
            if role is None:
                errors.append('that artfight role does not exist in this server')
            elif int(role_raw) in (repo.get_teams(guild.id) or {}).values():
                errors.append('the artfight role is also a team role, pick a role of its own')

        channels = {}
        for name in ('prompts_channel', 'submissions_channel'):
            raw = text(name)
            if raw and not raw.isdecimal():
                errors.append(f'invalid {name.replace("_", " ")}')
            elif raw and _channel_by_id(real_guild, int(raw)) is None:
                errors.append(f'the {name.replace("_", " ")} is not a text channel of this server')
            channels[name] = int(raw) if raw.isdecimal() else None

        # dates after the previous run ended start a new artfight: its day numbers start over
        old_end = repo.get_end_date(guild.id)
        new_run = bool(dates['start_date'] and old_end and dates['start_date'] > old_end)

        if not errors:
            if role_raw:
                repo.set_artfight_role(guild.id, int(role_raw))
            else:
                repo.clear_artfight_role(guild.id)

            if points_name:
                repo.set_points_name(guild.id, points_name)

            for key, setter, clearer in (
                ('start_date', repo.set_start_date, repo.clear_start_date),
                ('end_date', repo.set_end_date, repo.clear_end_date),
            ):
                if dates[key]:
                    setter(guild.id, dates[key])
                else:
                    clearer(guild.id)

            if prompt_time:
                repo.set_next_prompt_hour(guild.id, prompt_time)
            else:
                repo.clear_next_prompt_hour(guild.id)

            for name, setter, clearer in (
                ('prompts_channel', repo.set_prompts_channel, repo.clear_prompts_channel),
                ('submissions_channel', repo.set_submissions_channel, repo.clear_submissions_channel),
            ):
                if channels[name]:
                    setter(guild.id, channels[name])
                else:
                    clearer(guild.id)

            repo.set_submission_thread(
                guild.id, enabled=str(form.get('thread_enabled', '')) == '1',
                notify=str(form.get('thread_notify', '')) == '1',
                name=(text('thread_name') or 'Submissions')[:100]
            )

            if new_run:
                repo.start_new_run(guild.id)

        if errors:
            flash(request, 'error', 'Not saved: ' + '; '.join(errors))
        else:
            flash(request, 'ok', 'Configuration saved' + (
                ', a new artfight: the daily messages start again from day 1' if new_run else ''))
            audit_log('config.update', user.id, user.username, f'guild {guild.id}')
            if notify is not None:
                notify(guild.id)

        return RedirectResponse(page(request, guild_id) + '/config', status_code=303)

    @router.post('/config/join', dependencies=[Depends(require_csrf)])
    async def save_join_message(request: Request, guild_id: int):
        """
        Save the join message (the text of every phase and the day joining
        closes) and have the bot post it, or update it in place.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked
        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()
        back = page(request, guild_id) + '/config#section-join'
        raw = str(form.get('join_channel', '')).strip()
        channel = _channel_by_id(real_guild_of(request), int(raw)) if raw.isdecimal() else None
        duration = repo.get_duration_in_days(guild.id)

        problems = []
        texts = {}
        for phase in JOIN_PHASES:
            text = _form_text(form, f'join_{phase}')
            if len(text) > JOIN_TEXT_LIMIT:
                problems.append(f'the {JOIN_PHASE_LABELS[phase].lower()} text is {len(text)} characters, at most {JOIN_TEXT_LIMIT} fit')
            elif text and text != DEFAULT_JOIN_TEXTS[phase]:
                texts[phase] = text
        close_raw = str(form.get('close_day', '0')).strip() or '0'
        close_day = int(close_raw) if close_raw.isdecimal() else -1
        if close_day < 0:
            problems.append('the closing day must be a day number, or 0 to keep joining open')
        elif close_day == 1:
            problems.append('day 1 would close joining the moment it opens, pick day 2 or later')
        elif duration and close_day > duration:
            problems.append(f'the artfight only has {duration} days')
        if channel is None:
            problems.append('pick the channel for the join message')
        if not repo.get_teams(guild.id):
            problems.append('add the teams first, the buttons let members pick one')
        if repo.get_start_date(guild.id) is None or repo.get_end_date(guild.id) is None:
            problems.append('set the dates first, the buttons follow the artfight')
        if problems:
            flash(request, 'error', 'Join message not posted: ' + '; '.join(problems[:4]))
            return RedirectResponse(back, status_code=303)

        repo.set_join_settings(guild.id, close_day=close_day, texts=texts)
        outcome, problem = await run_action('post_join_message', guild.id, channel.id)
        if problem:
            flash(request, 'error', f'The join message settings are saved, but the message was not posted: {problem}')
            return RedirectResponse(back, status_code=303)
        flash(request, 'ok', f'Join message {outcome} in #{channel.name}')
        audit_log('join.' + str(outcome), user.id, user.username, f'guild {guild.id}: #{channel.name}')
        return RedirectResponse(back, status_code=303)

    # --- prompts and yaps: day calendar plus one focused editor ---

    def day_editor(request: Request, guild_id: int, kind: str) -> dict:
        """Shared context of the prompt and yap editors."""
        guild = current_guild(request)
        real_guild = real_guild_of(request)
        days = _day_calendar(repo, guild.id, kind)
        active = _preview_day(repo, guild.id, request.query_params.get('day'))
        if not 1 <= active <= len(days['cells']):
            active = 1
        role_id = repo.get_artfight_role(guild.id)
        prompts_channel = _channel_by_id(real_guild, repo.get_prompts_channel(guild.id))

        mention_roles = []
        if role_id:
            mention_roles.append({'id': role_id, 'name': _mention_label(real_guild, True, role_id)[1:]})
        for team_role in (repo.get_teams(guild.id) or {}).values():
            if team_role and team_role != role_id:
                mention_roles.append({'id': team_role, 'name': _mention_label(real_guild, True, team_role)[1:]})

        return {
            'days': days,
            'active_day': active,
            'active_cell': days['cells'][active - 1],
            'written': sum(1 for cell in days['cells'] if cell['value'] and not cell['final']),
            'content_days': sum(1 for cell in days['cells'] if not cell['final']),
            'channel_name': getattr(prompts_channel, 'name', None),
            'mention_roles': mention_roles,
            'preview_bot': _bot_identity(request.app.state.bot),
            'preview_time': _post_time(repo, guild.id),
        }

    @router.get('/prompts')
    def prompts(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        context = day_editor(request, guild_id, 'prompts')
        preview_text = context['active_cell']['value'] or '*No prompt set for today*'
        return render(
            request, 'prompts.html', guild.id,
            page_title=f'Artfight prompts | {guild.name}',
            active_path='/prompts',
            preview_segments=_chat_segments(preview_text, real_guild_of(request)),
            limit=PROMPT_LIMIT,
            **context
        )

    @router.post('/prompts', dependencies=[Depends(require_csrf)])
    async def save_prompts(request: Request, guild_id: int):
        """
        Bulk save the prompts: one field per day, empty clears the day's
        prompt, unchanged days are left untouched.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        duration = repo.get_duration_in_days(guild.id)
        if duration is None:
            flash(request, 'error', 'Set the start and end dates before editing prompts')
            return RedirectResponse(page(request, guild_id) + '/prompts', status_code=303)

        changed = 0
        errors = []

        for day in range(1, duration + 1):
            field = f'day_{day}'
            if field not in form:
                continue

            value = _form_text(form, field)
            current = repo.get_prompt(guild.id, day) or ''

            if value == current:
                continue

            if day == duration and value:
                errors.append(f'day {day} is the last day, bot posts the final results instead of a prompt')
                continue

            if len(value) > PROMPT_LIMIT:
                errors.append(f'day {day}: {len(value)} characters, Discord allows {PROMPT_LIMIT}')
                continue

            if not value:
                repo.remove_prompt(guild.id, day)
                changed += 1
                continue

            try:
                repo.add_prompt(guild.id, day, value)
                changed += 1
            except ValueError as exc:
                errors.append(f'day {day}: {exc}')

        if errors:
            flash(request, 'error', 'Some prompts were not saved: ' + '; '.join(errors[:5]))
        elif changed:
            flash(request, 'ok', f'{changed} prompt(s) saved')
            audit_log('prompts.update', user.id, user.username, f'guild {guild.id}: {changed} prompt(s)')
        else:
            flash(request, 'ok', 'Nothing to change')

        return RedirectResponse(page(request, guild_id) + '/prompts' + _day_query(form), status_code=303)

    def default_yap(day: int) -> str:
        return (
            f"It's day {day} of Artfight!\n"
            "Some skibidi cheese car didn't write a message, or something...\n"
            "Maybe he fell in the hole-"
        )

    @router.get('/yaps')
    def yaps(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        context = day_editor(request, guild_id, 'yaps')
        preview_text = context['active_cell']['value'] or default_yap(context['active_day'])

        role_id = repo.get_artfight_role(guild.id)
        if role_id:
            preview_text = f'<@&{role_id}>\n{preview_text}'

        return render(
            request, 'yaps.html', guild.id,
            page_title=f'Artfight yaps | {guild.name}',
            active_path='/yaps',
            preview_segments=_chat_segments(preview_text, real_guild_of(request)),
            limit=_yap_limit(repo, guild.id),
            **context
        )

    @router.post('/yaps', dependencies=[Depends(require_csrf)])
    async def save_yaps(request: Request, guild_id: int):
        """
        Bulk save the yaps: one field per day, empty clears the day's
        yap, unchanged days are left untouched.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        duration = repo.get_duration_in_days(guild.id)
        yap_limit = _yap_limit(repo, guild.id)
        if duration is None:
            flash(request, 'error', 'Set the start and end dates before editing yaps')
            return RedirectResponse(page(request, guild_id) + '/yaps', status_code=303)

        changed = 0
        errors = []

        for day in range(1, duration + 1):
            field = f'day_{day}'
            if field not in form:
                continue

            value = _form_text(form, field)
            current = repo.get_yap_message(guild.id, day) or ''

            if value == current:
                continue

            if day == duration and value:
                errors.append(f'day {day} is the last day, bot posts the final results instead of a yap')
                continue

            if len(value) > yap_limit:
                errors.append(f'day {day}: {len(value)} characters, {yap_limit} fit next to the role ping')
                continue

            if not value:
                repo.remove_yap_message(guild.id, day)
                changed += 1
                continue

            try:
                repo.add_yap_message(guild.id, day, value)
                changed += 1
            except ValueError as exc:
                errors.append(f'day {day}: {exc}')

        if errors:
            flash(request, 'error', 'Some yaps were not saved: ' + '; '.join(errors[:5]))
        elif changed:
            flash(request, 'ok', f'{changed} yap(s) saved')
            audit_log('yaps.update', user.id, user.username, f'guild {guild.id}: {changed} yap(s)')
        else:
            flash(request, 'ok', 'Nothing to change')

        return RedirectResponse(page(request, guild_id) + '/yaps' + _day_query(form), status_code=303)

    # --- preview stylesheet (embed bar and role colors, CSP safe) ---

    @member_router.get('/preview.css')
    def preview_css(request: Request, guild_id: int):
        """
        Serves the per guild preview colors as a stylesheet so role
        colors, the embed bar and the scoreboard bars stay dynamic
        without inline styles. On the member router because the
        submissions gallery colors its pieces by team role too.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        guild = current_guild(request)
        real_guild = real_guild_of(request)

        rules = []
        embed_color = _role_color_hex(real_guild, repo.get_artfight_role(guild.id)) or DISCORD_PURPLE
        rules.append(f'.discord-embed {{ border-left-color: {embed_color}; }}')

        for role in _guild_roles(real_guild):
            if role.get('text_color'):
                rules.append(f'.role-c-{role["id"]} {{ color: {role["text_color"]}; }}')
            rules.append(f'.role-b-{role["id"]} {{ border-left-color: {role["color"] or "var(--edge)"}; }}')
            rules.append(f'.role-bg-{role["id"]} {{ background-color: {role["color"] or "#8fa3b3"}; }}')

        # the race bar on the overview: each team's share of all points
        teams = _team_tables(repo, real_guild, guild.id)
        everyone_zero = all(team['score'] <= 0 for team in teams)
        for team in teams:
            rules.append(f".share-{team['role_id']} {{ flex-grow: {1 if everyone_zero else max(team['score'], 0)}; }}")

        return Response(content='\n'.join(rules), media_type='text/css')

    # --- live preview fragments (same origin fetch, stateless renders) ---

    @router.get('/prompts/render')
    def prompts_fragment(request: Request, guild_id: int, day: int = 0, text: str = ''):
        guild = current_guild(request)
        real_guild = real_guild_of(request)
        preview_day = day if day > 0 else _current_day(repo, guild.id)
        segments = _chat_segments(text if text else '*No prompt set for today*', real_guild)
        return request.app.state.templates.TemplateResponse(
            name='artfight/_embed_fragment.html',
            request=request,
            context={
                'day': preview_day,
                'segments': segments,
                'bot': _bot_identity(request.app.state.bot),
                'time': _post_time(repo, guild.id)
            }
        )

    @router.get('/yaps/render')
    def yaps_fragment(request: Request, guild_id: int, day: int = 0, text: str = ''):
        guild = current_guild(request)
        real_guild = real_guild_of(request)
        preview_day = day if day > 0 else _current_day(repo, guild.id)
        preview_text = text if text else default_yap(preview_day)

        role_id = repo.get_artfight_role(guild.id)
        if role_id:
            preview_text = f'<@&{role_id}>\n{preview_text}'

        return request.app.state.templates.TemplateResponse(
            name='artfight/_chat_fragment.html',
            request=request,
            context={
                'bot': _bot_identity(request.app.state.bot),
                'time': _post_time(repo, guild.id),
                'segments': _chat_segments(preview_text, real_guild)
            }
        )

    @router.get('/status/render')
    def status_fragment(request: Request, guild_id: int, points_name: str = ''):
        guild = current_guild(request)
        return request.app.state.templates.TemplateResponse(
            name='artfight/_messages_fragment.html',
            request=request,
            context={
                'messages': _standings_preview(repo, real_guild_of(request), guild.id, points_name.strip() or None),
                'bot': _bot_identity(request.app.state.bot),
                'time': _post_time(repo, guild.id, minutes_before=5),
            }
        )

    # --- results messages: standings, final scores, hall of fame ---

    RESULT_PARTS = ('standings', 'final', 'hall')
    PREVIEW_MODES = (('current', 'The scores as they stand'), ('tie', 'A tie at the top'), ('sample', 'Sample scores and artists'))

    def result_parts(guild_id: int, overrides: dict) -> list[dict]:
        """The three result messages with when they go out and whether they were changed."""
        start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
        prompt_time = repo.get_next_prompt_hour(guild_id)
        at = f' at {prompt_time.strftime("%H:%M")} UTC' if prompt_time else ''
        before = f' at {_shift(prompt_time, 5)} UTC' if prompt_time else ''
        last = f"{end.strftime('%A')} {end.day} {end.strftime('%B')}" if end else 'the last day'
        info = {
            'standings': ('Daily standings', f'5 minutes before each prompt{before}, from day 2 until the day before the last'),
            'final': ('Final scores', f'On {last}{at}, when submissions close'),
            'hall': ('Hall of fame', 'Right after the final scores, split over as many messages as needed'),
        }
        return [
            {'key': key, 'label': info[key][0], 'when': info[key][1],
             'changed': any(k.startswith(key + '.') for k in overrides),
             'specs': [spec for spec in results.SPECS if spec.part == key]}
            for key in RESULT_PARTS
        ]

    def submitted_templates(form) -> dict[str, str]:
        templates = {}
        for spec in results.SPECS:
            field = f't.{spec.key}'
            if field in form:
                templates[spec.key] = str(form.get(field, '')).replace('\r\n', '\n').strip()
        return templates

    def results_preview(request: Request, guild_id: int, part: str, mode: str, templates: dict) -> dict:
        real_guild = real_guild_of(request)
        points_name = repo.get_points_name(guild_id)
        role_id = repo.get_artfight_role(guild_id)
        year = results.year_of(repo, guild_id)
        teams = _preview_teams(repo, guild_id, mode)
        names = None
        if part == 'standings':
            parts = [{'content': message} for message in
                     results.pack_messages([results.render_standings(teams, points_name, role_id, templates, year)])]
            time = _post_time(repo, guild_id, minutes_before=5)
        elif part == 'final':
            parts = [results.render_final(teams, points_name, role_id, templates, year)]
            time = _post_time(repo, guild_id)
        else:
            if mode == 'sample':
                sample = _sample_artfight(repo, guild_id)
                stats, names = results.collect_hall_of_fame(sample['repo'], guild_id), sample['names']
            else:
                stats = results.collect_hall_of_fame(repo, guild_id)

            def display_name(member_id: int) -> str:
                if names and member_id in names:
                    return names[member_id]
                member = real_guild.get_member(member_id) if hasattr(real_guild, 'get_member') else None
                return getattr(member, 'display_name', None) or f'Unknown ({member_id})'

            parts = [{'content': message} for message in results.render_hall_of_fame(stats, templates, display_name, points_name)]
            time = _post_time(repo, guild_id)
        return {
            'messages': _preview_messages(real_guild, parts, names),
            'bot': _bot_identity(request.app.state.bot),
            'time': time,
            'show_counts': True,
        }

    @router.get('/results')
    def results_page(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        overrides = repo.get_message_templates(guild.id)
        templates = results.merged_templates(overrides)
        part = request.query_params.get('part')
        part = part if part in RESULT_PARTS else 'final'
        mode = request.query_params.get('mode')
        mode = mode if mode in dict(PREVIEW_MODES) else 'current'
        prompts_channel = _channel_by_id(real_guild_of(request), repo.get_prompts_channel(guild.id))
        return render(
            request, 'results.html', guild.id,
            page_title=f'Artfight results | {guild.name}',
            active_path='/results',
            parts=result_parts(guild.id, overrides),
            active_part=part,
            templates=templates,
            overrides=overrides,
            variables=results.VARIABLES,
            team_slot_names=('team1_name', 'team1_mention', 'team1_score'),
            modes=PREVIEW_MODES,
            mode=mode,
            channel_name=getattr(prompts_channel, 'name', None),
            preview=results_preview(request, guild.id, part, mode, templates),
        )

    @router.post('/results', dependencies=[Depends(require_csrf)])
    async def save_results(request: Request, guild_id: int):
        """
        Save the result message templates. Every template is checked
        first; one problem saves nothing. Templates equal to the default
        are not stored, so later default improvements reach them.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()
        submitted = submitted_templates(form)
        part = str(form.get('active_part', ''))
        back = page(request, guild_id) + '/results' + (f'?part={part}' if part in RESULT_PARTS else '')

        merged = results.merged_templates(repo.get_message_templates(guild.id))
        merged.update(submitted)
        problems = []
        for spec in results.SPECS:
            problems += results.validate(spec.key, merged[spec.key])
        if not merged['final.title'].strip() and not merged['final.description'].strip():
            problems.append('The final scores need an embed title or an embed text')

        if problems:
            flash(request, 'error', 'Not saved: ' + '; '.join(problems[:5]))
            return RedirectResponse(back, status_code=303)

        overrides = {key: value for key, value in merged.items() if value != results.DEFAULTS[key]}
        before = repo.get_message_templates(guild.id)
        repo.set_message_templates(guild.id, overrides)
        changed = sorted(key for key in results.DEFAULTS if before.get(key) != overrides.get(key))
        if changed:
            flash(request, 'ok', f'{len(changed)} template(s) saved')
            audit_log('results.update', user.id, user.username, f'guild {guild.id}: {", ".join(changed)}')
        else:
            flash(request, 'ok', 'Nothing to change')
        return RedirectResponse(back, status_code=303)

    @router.post('/results/render', dependencies=[Depends(require_csrf)])
    async def results_fragment(request: Request, guild_id: int):
        """The live preview of one result message with the templates as typed, nothing is saved."""
        guild = current_guild(request)
        form = await request.form()
        part = str(form.get('part', 'final'))
        mode = str(form.get('mode', 'current'))
        templates = results.merged_templates(repo.get_message_templates(guild.id))
        templates.update(submitted_templates(form))
        return request.app.state.templates.TemplateResponse(
            name='artfight/_messages_fragment.html',
            request=request,
            context=results_preview(request, guild.id, part if part in RESULT_PARTS else 'final',
                                    mode if mode in dict(PREVIEW_MODES) else 'current', templates)
        )

    # --- scoring ---

    def scoring_context(guild_id: int, rules: dict, problems: list[str], inputs: dict) -> dict:
        start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
        duration = (end - start).days + 1 if start and end and end >= start else 14
        bonus_days = [day for day in range(1, duration + 1) if scoring.day_multiplier(rules, day) != 1]
        return {
            'rules': rules,
            'defaults': scoring.DEFAULT_RULES,
            'problems': problems,
            'formula_tokens': _formula_view(rules),
            'variables': scoring.VARIABLES,
            'variable_groups': VARIABLE_GROUPS,
            'variable_sources': VARIABLE_SOURCES,
            'numbers': {key: (label, kind is int, low, high) for key, label, kind, low, high in scoring.NUMBERS},
            'rounding_modes': scoring.ROUNDING,
            'collab_modes': scoring.COLLAB_MODES,
            'prompt_kinds': PROMPT_KINDS,
            'examples': _scoring_examples(rules) if not problems else [],
            'calc_inputs': inputs,
            'calc': _calculation(rules, inputs) if not problems else {'error': problems[0]},
            'duration': duration,
            'bonus_days': bonus_days,
            'percent': scoring.percent,
            'number': _number,
            'changed': bool(scoring.differences(rules)),
        }

    @router.get('/scoring')
    def scoring_page(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        rules = scoring.rules_for(repo, guild.id)
        inputs = _calculator_inputs({}, rules)
        return render(
            request, 'scoring.html', guild.id,
            page_title=f'Artfight scoring | {guild.name}',
            active_path='/scoring',
            points_name=repo.get_points_name(guild.id),
            **scoring_context(guild.id, rules, [], inputs)
        )

    @router.post('/scoring', dependencies=[Depends(require_csrf)])
    async def save_scoring(request: Request, guild_id: int):
        """
        Save the scoring rules. Everything is checked first, including a
        trial run of the formula over every kind of submission; one
        problem saves nothing. Only values that differ from the defaults
        are stored. Points already given stay as they are.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked
        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()
        rules, problems = _scoring_from_form(form)
        if problems:
            flash(request, 'error', 'Not saved: ' + '; '.join(problems[:5]))
            return RedirectResponse(page(request, guild_id) + '/scoring', status_code=303)

        before = repo.get_scoring_rules(guild.id)
        after = scoring.differences(rules)
        repo.set_scoring_rules(guild.id, after)
        changed = sorted(key for key in scoring.DEFAULT_RULES if before.get(key) != after.get(key))
        if changed:
            flash(request, 'ok', 'Scoring saved, it applies to new submissions')
            audit_log('scoring.update', user.id, user.username, f'guild {guild.id}: {", ".join(changed)}')
        else:
            flash(request, 'ok', 'Nothing to change')
        return RedirectResponse(page(request, guild_id) + '/scoring', status_code=303)

    @router.post('/scoring/calculate', dependencies=[Depends(require_csrf)])
    async def scoring_calculate(request: Request, guild_id: int):
        """The live parts of the scoring page for the rules as typed: problems, formula, calculator, examples."""
        guild = current_guild(request)
        form = await request.form()
        rules, problems = _scoring_from_form(form)
        context = scoring_context(guild.id, rules, problems, _calculator_inputs(form, rules))
        context['points_name'] = repo.get_points_name(guild.id)
        templates = request.app.state.templates
        module = templates.env.get_template('artfight/_scoring_parts.html').make_module(context)
        return JSONResponse({
            'problems': problems,
            'formula': str(module.formula_view(context['formula_tokens'])),
            'calculator': str(module.calculator_result(context['calc'], context['points_name'])),
            'examples': str(module.examples(context['examples'], context['points_name'])),
            'bonus': str(module.bonus_strip(context['duration'], context['bonus_days'], rules)),
        })

    # --- submissions gallery (members browse, admins change) ---

    image_links: dict[str, tuple[str, float]] = {}

    async def fresh_images(urls: list[str]) -> dict[str, str]:
        """Working links for the pieces' images: Discord renews its signed links, nothing is downloaded."""
        now = datetime.datetime.now().timestamp()
        wanted = [url for url in urls if url not in image_links or image_links[url][1] < now]
        if wanted and actions is not None and hasattr(actions, 'refresh_images'):
            try:
                fresh = await asyncio.wait_for(asyncio.wrap_future(actions.refresh_images(wanted)), timeout=8)
            except Exception:
                fresh = {}
            for url in wanted:
                image_links[url] = (fresh.get(url, url), now + IMAGE_LINK_HOURS * 3600 if url in fresh else now + 300)
        return {url: image_links.get(url, (url, 0))[0] for url in urls}

    def gallery_context(request: Request, guild_id: int) -> dict:
        guild = current_guild(request)
        return {
            'is_admin': getattr(request.state, 'access_level', 'admin') == 'admin',
            'points_name': repo.get_points_name(guild.id),
            'teams': list((repo.get_teams(guild.id) or {}).items()),
        }

    @member_router.get('/submissions')
    async def submissions(request: Request, guild_id: int, q: str = '', team: str = '', day: str = '', page_number: int = 1):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        pieces = _pieces(repo, real_guild_of(request), guild.id)
        found = _filter_pieces(pieces, q.strip()[:100], team, day)
        pages = max(1, -(-len(found) // GALLERY_PAGE))
        page_number = max(1, min(pages, page_number))
        shown = found[(page_number - 1) * GALLERY_PAGE:page_number * GALLERY_PAGE]
        links = await fresh_images([piece['url'] for piece in shown])
        for piece in shown:
            piece['image'] = links.get(piece['url'], piece['url'])
        duration = repo.get_duration_in_days(guild.id) or max([p['prompt_day'] or 0 for p in pieces] + [0])
        return render(
            request, 'submissions.html', guild.id,
            page_title=f'Artfight submissions | {guild.name}',
            active_path='/submissions',
            pieces=shown, total=len(pieces), found=len(found),
            q=q, team=team, day=day, page_number=page_number, pages=pages,
            days=list(range(1, duration + 1)),
            **gallery_context(request, guild_id)
        )

    @member_router.get('/submissions/{sid}')
    async def submission_detail(request: Request, guild_id: int, sid: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect
        guild = current_guild(request)
        piece = next((p for p in _pieces(repo, real_guild_of(request), guild.id) if p['sid'] == sid), None)
        if piece is None:
            flash(request, 'error', f'There is no submission #{sid}')
            return RedirectResponse(page(request, guild_id) + '/submissions', status_code=303)
        piece['image'] = (await fresh_images([piece['url']])).get(piece['url'], piece['url'])
        posts = piece['posts']
        rules = scoring.rules_for(repo, guild.id)
        return render(
            request, 'submission.html', guild.id,
            page_title=f'Submission #{sid} | {guild.name}',
            active_path='/submissions',
            sub_crumb=f'#{sid} ' + (piece['title'] if len(piece['title'] or '') <= 40 else piece['title'][:39] + '…') if piece.get('title') else f'#{sid}',
            piece=piece,
            jump=f"https://discord.com/channels/{guild.id}/{posts['channel_id']}/{posts['message_id']}" if posts.get('message_id') else None,
            thread_jump=f"https://discord.com/channels/{guild.id}/{posts['thread_id']}/{posts['thread_message_id']}" if posts.get('thread_message_id') else None,
            collab_mode=rules['collab_mode'],
            **gallery_context(request, guild_id)
        )

    async def run_action(name: str, *args, timeout: float = 20):
        """Ask the bot to do something on Discord; (result, problem in words)."""
        if actions is None or not hasattr(actions, name):
            return None, 'Bot is not connected to this panel right now'
        try:
            return await asyncio.wait_for(asyncio.wrap_future(getattr(actions, name)(*args)), timeout=timeout), None
        except asyncio.TimeoutError:
            return None, 'Discord did not answer in time'
        except Exception as exc:
            return None, str(exc)

    @router.post('/submissions/{sid}/points', dependencies=[Depends(require_csrf)])
    async def change_submission_points(request: Request, guild_id: int, sid: int):
        """
        Set what a piece is worth. The artists' shares are split again
        with the scoring rules, every artist's points and the team score
        follow, and Echo updates the Discord post and its thread copy.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked
        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()
        back = page(request, guild_id) + f'/submissions/{sid}'
        piece = next((p for p in _pieces(repo, real_guild_of(request), guild.id) if p['sid'] == sid), None)
        raw = str(form.get('points', '')).strip()
        if piece is None:
            flash(request, 'error', f'There is no submission #{sid}')
            return RedirectResponse(page(request, guild_id) + '/submissions', status_code=303)
        if not raw.isdecimal() or int(raw) > scoring.MAX_POINTS_PER_PIECE:
            flash(request, 'error', f'Points must be a whole number from 0 to {scoring.MAX_POINTS_PER_PIECE:,}')
            return RedirectResponse(back, status_code=303)

        total = int(raw)
        new_shares = scoring.shares(scoring.rules_for(repo, guild.id), total, len(piece['entries']))
        for entry, share in zip(piece['entries'], new_shares):
            if share != entry['points']:
                repo.modify_submission_points(guild.id, entry['team'], entry['user_id'], piece['url'], share - entry['points'])
        audit_log('submission.points', user.id, user.username, f"guild {guild.id}: #{sid} {piece['points']} -> {total}")

        result, problem = (None, None)
        if piece['posts'].get('message_id'):
            result, problem = await run_action('update_submission', guild.id, sid)
        points_name = repo.get_points_name(guild.id)
        if not piece['posts'].get('message_id'):
            flash(request, 'ok', f'#{sid} is worth {total} {points_name} now. It was posted before bot kept message ids, so its Discord post still shows the old score')
        elif problem or (result and result.get('failed')):
            flash(request, 'error', f'#{sid} is worth {total} {points_name} now, but its Discord post could not be updated: {problem or "Discord refused the edit"}')
        else:
            flash(request, 'ok', f'#{sid} is worth {total} {points_name} now, its Discord post shows it too')
        return RedirectResponse(back, status_code=303)

    @router.post('/submissions/{sid}/remove', dependencies=[Depends(require_csrf)])
    async def remove_submission(request: Request, guild_id: int, sid: int):
        """
        Remove a piece: every artist loses its points (and so does the team)
        and Echo deletes the Discord post and its thread copy.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked
        guild = current_guild(request)
        user = get_session_user(request)
        piece = next((p for p in _pieces(repo, real_guild_of(request), guild.id) if p['sid'] == sid), None)
        if piece is None:
            flash(request, 'error', f'There is no submission #{sid}')
            return RedirectResponse(page(request, guild_id) + '/submissions', status_code=303)
        for entry in piece['entries']:
            repo.remove_team_member_submission(guild.id, entry['team'], entry['user_id'], piece['url'])
        audit_log('submission.remove', user.id, user.username, f"guild {guild.id}: #{sid} ({piece['points']} points)")
        result, problem = (None, None)
        if piece['posts'].get('message_id'):
            result, problem = await run_action('delete_submission', guild.id, [piece['posts']])
        points_name = repo.get_points_name(guild.id)
        if problem or (result and result.get('failed')):
            flash(request, 'error', f'#{sid} is removed and its {piece["points"]} {points_name} are taken off, but its Discord post could not be deleted: {problem or "Discord refused the delete"}')
        else:
            flash(request, 'ok', f'#{sid} "{piece["title"]}" is removed, its {piece["points"]} {points_name} are taken off'
                  + (' and its Discord post is deleted' if piece['posts'].get('message_id') else ''))
        return RedirectResponse(page(request, guild_id) + '/submissions', status_code=303)

    # --- teams ---

    @router.get('/teams')
    def teams(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect

        guild = current_guild(request)
        real_guild = real_guild_of(request)
        team_tables = _team_tables(repo, real_guild, guild.id)
        data = _guild_data(repo, guild.id)

        roles = _guild_roles(real_guild)
        # members busy with /artfight submit: their team cannot be renamed until they are done
        submitting = actions.submitting(guild.id) if actions is not None and hasattr(actions, 'submitting') else {}
        for team in team_tables:
            team['access'] = _role_access(real_guild, team['role_id'])
            team['submitting'] = submitting.get(team['name'], 0)

        return render(
            request, 'teams.html', guild.id,
            page_title=f'Artfight teams | {guild.name}',
            active_path='/teams',
            team_tables=team_tables,
            points_name=data['points_name'],
            roles=roles,
            role_names={r['id']: r['name'] for r in roles},
            team_role_ids=[team['role_id'] for team in team_tables],
            artfight_role_id=repo.get_artfight_role(guild.id)
        )

    @router.post('/teams/add', dependencies=[Depends(require_csrf)])
    async def add_team(request: Request, guild_id: int):
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        team_name = str(form.get('team_name', '')).strip()
        role_raw = str(form.get('team_role', '')).strip()

        teams = repo.get_teams(guild.id) or {}
        real_guild = real_guild_of(request)
        role = real_guild.get_role(int(role_raw)) if role_raw.isdecimal() and hasattr(real_guild, 'get_role') else None
        if not team_name:
            flash(request, 'error', 'Team name is required')
        elif any(name.lower() == team_name.lower() for name in teams):
            flash(request, 'error', f'There already is a team called "{team_name}", adding it again would reset its score')
        elif len(teams) >= MAX_TEAMS:
            flash(request, 'error', f'At most {MAX_TEAMS} teams, the join message holds no more team buttons')
        elif not role_raw.isdecimal():
            flash(request, 'error', 'Pick a role for the team')
        elif role is None:
            flash(request, 'error', 'That role does not exist in this server')
        elif getattr(role, 'managed', False):
            flash(request, 'error', 'That role belongs to an integration, bot cannot give it to members')
        elif int(role_raw) in teams.values():
            flash(request, 'error', f'Another team already uses @{role.name}')
        elif int(role_raw) == repo.get_artfight_role(guild.id):
            flash(request, 'error', f'@{role.name} is the artfight role, a team needs a role of its own')
        else:
            try:
                repo.add_team(guild.id, team_name, int(role_raw))
                flash(request, 'ok', f'Team "{team_name}" added')
                audit_log('team.add', user.id, user.username, f'guild {guild.id}: {team_name}')
                return RedirectResponse(page(request, guild_id) + f'/teams#{_team_anchor(team_name)}', status_code=303)
            except ValueError as exc:
                flash(request, 'error', str(exc))

        return RedirectResponse(page(request, guild_id) + '/teams', status_code=303)

    async def take_roles(guild_id: int, user_ids: list[int], team_role_id: int | None) -> str:
        """Ask the bot to take the team and artfight roles away; the outcome in words for the flash."""
        if not user_ids:
            return ''
        result, problem = await run_action('remove_roles', guild_id, user_ids, team_role_id)
        if problem:
            return f'but their Discord roles could not be taken away: {problem}'
        if result and result.get('failed'):
            return f"but bot could not take the roles from {result['failed']} member(s), check bot's role position"
        return 'their team and artfight roles are taken away on Discord' if result and result.get('removed') else ''

    @router.post('/teams/rename', dependencies=[Depends(require_csrf)])
    async def rename_team(request: Request, guild_id: int):
        """
        Rename a team (a typo). Role, score, members and their submissions
        stay; the join message on Discord gets its buttons rebuilt, since
        each team button carries the team name.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        old_name = str(form.get('team_name', '')).strip()
        new_name = str(form.get('new_name', '')).strip()
        teams = repo.get_teams(guild.id) or {}

        if old_name not in teams:
            flash(request, 'error', f'Unknown team "{old_name}"')
            return RedirectResponse(page(request, guild_id) + '/teams', status_code=303)

        back = page(request, guild_id) + f'/teams#{_team_anchor(old_name)}'
        if not new_name:
            flash(request, 'error', 'Team name is required')
            return RedirectResponse(back, status_code=303)
        if len(new_name) > 32:
            flash(request, 'error', 'A team name is at most 32 characters')
            return RedirectResponse(back, status_code=303)
        if new_name == old_name:
            flash(request, 'ok', 'Nothing to change')
            return RedirectResponse(back, status_code=303)
        if any(name.lower() == new_name.lower() for name in teams if name != old_name):
            flash(request, 'error', f'There already is a team called "{new_name}"')
            return RedirectResponse(back, status_code=303)

        # the bot renames: it knows who is submitting, and checks and renames in one go
        result, problem = await run_action('rename_team', guild.id, old_name, new_name)
        if problem:
            renamed = old_name not in (repo.get_teams(guild.id) or {})
            if not renamed:
                flash(request, 'error', f'Could not rename the team: {problem}')
                return RedirectResponse(back, status_code=303)
            result = {'status': 'renamed', 'join': 'failed'}
        if result['status'] == 'busy':
            count = result['submitting']
            flash(request, 'error', f'Not renamed: {count} member{"s" if count != 1 else ""} of "{old_name}" '
                  f'{"are" if count != 1 else "is"} submitting right now, renaming would lose {"their submissions" if count != 1 else "that submission"}. '
                  f'Try again once {"they are" if count != 1 else "it is"} done (a submission closes after {SubmissionFlowView.IDLE_MINUTES} minutes without an answer).')
            return RedirectResponse(back, status_code=303)
        audit_log('team.rename', user.id, user.username, f'guild {guild.id}: {old_name} -> {new_name}')

        text = f'Team "{old_name}" is now called "{new_name}"'
        kind = 'ok'
        if result['join'] == 'failed':
            kind = 'error'
            text += (f', but the join message on Discord could not be updated. Its "{old_name}" button no longer works, '
                     'post the join message again on the configuration page.')
        elif result['join'] == 'updated':
            text += ', the join message on Discord is updated too'
        flash(request, kind, text)
        return RedirectResponse(page(request, guild_id) + f'/teams#{_team_anchor(new_name)}', status_code=303)

    @router.post('/teams/remove', dependencies=[Depends(require_csrf)])
    async def remove_team(request: Request, guild_id: int):
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        team_name = str(form.get('team_name', '')).strip()

        if team_name not in repo.get_teams(guild.id):
            flash(request, 'error', f'Unknown team "{team_name}"')
        else:
            role_id = repo.get_teams(guild.id).get(team_name)
            members = [int(uid) for uid in (repo.get_team_members(guild.id, team_name) or {}) if str(uid).isdigit()]
            repo.remove_team(guild.id, team_name)
            audit_log('team.remove', user.id, user.username, f'guild {guild.id}: {team_name}')
            note = await take_roles(guild.id, members, role_id)
            flash(request, 'ok' if not note.startswith('but') else 'error',
                  f'Team "{team_name}" removed with its members and their points' + (f', {note}' if note else ''))

        return RedirectResponse(page(request, guild_id) + '/teams', status_code=303)

    @router.post('/teams/score', dependencies=[Depends(require_csrf)])
    async def adjust_score(request: Request, guild_id: int):
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        team_name = str(form.get('team_name', '')).strip()
        delta = _safe_int(form.get('delta'))

        if team_name not in repo.get_teams(guild.id):
            flash(request, 'error', f'Unknown team "{team_name}"')
        elif delta:
            if delta > 0:
                repo.add_to_team_score(guild.id, team_name, delta)
            else:
                repo.subtract_from_team_score(guild.id, team_name, abs(delta))
            flash(request, 'ok', f'Team "{team_name}" score adjusted by {delta:+d}')
            audit_log('team.score', user.id, user.username, f'guild {guild.id}: {team_name} {delta:+d}')
        else:
            flash(request, 'ok', 'Nothing to change')

        return RedirectResponse(page(request, guild_id) + f'/teams#{_team_anchor(team_name)}', status_code=303)

    @router.post('/teams/member-points', dependencies=[Depends(require_csrf)])
    async def adjust_member_points(request: Request, guild_id: int):
        """
        Adjust a member's points; the repo keeps the team score in sync
        the same way the bot commands do.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        team_name = str(form.get('team_name', '')).strip()
        user_raw = str(form.get('user_id', '')).strip()
        delta = _safe_int(form.get('delta'))

        if team_name not in repo.get_teams(guild.id) or not user_raw.isdecimal():
            flash(request, 'error', 'Unknown team or member')
        elif delta:
            if delta > 0:
                repo.add_to_team_member_points(guild.id, team_name, int(user_raw), delta)
            else:
                repo.subtract_from_team_member_points(guild.id, team_name, int(user_raw), abs(delta))
            flash(request, 'ok', f'Member {user_raw} adjusted by {delta:+d} {repo.get_points_name(guild.id)}')
            audit_log('member.points', user.id, user.username, f'guild {guild.id}: {team_name}/{user_raw} {delta:+d}')
        else:
            flash(request, 'ok', 'Nothing to change')

        return RedirectResponse(page(request, guild_id) + f'/teams#{_team_anchor(team_name)}', status_code=303)

    @router.post('/teams/member-remove', dependencies=[Depends(require_csrf)])
    async def remove_member(request: Request, guild_id: int):
        """
        Remove a member from the artfight data. points=keep (the default)
        leaves their points on the team score, points=remove takes them
        off the team as well, like the bot's own remove member command
        does when submissions are not kept.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)
        form = await request.form()

        team_name = str(form.get('team_name', '')).strip()
        user_raw = str(form.get('user_id', '')).strip()
        keep_points = str(form.get('points', 'keep')).strip() != 'remove'
        points_name = repo.get_points_name(guild.id)

        if team_name not in repo.get_teams(guild.id) or not user_raw.isdecimal():
            flash(request, 'error', 'Unknown team or member')
        elif repo.get_team_member(guild.id, team_name, int(user_raw)) is None:
            flash(request, 'error', f'Member {user_raw} is not on team "{team_name}"')
        else:
            role_id = repo.get_teams(guild.id).get(team_name)
            removed = repo.remove_team_member(guild.id, team_name, int(user_raw), keep_points=keep_points)
            note = await take_roles(guild.id, [int(user_raw)], role_id)
            if keep_points:
                text = f'Member {user_raw} removed from "{team_name}", their {points_name} stay on the team'
            else:
                text = f'Member {user_raw} removed from "{team_name}" and {removed} {points_name} taken off the team'
            flash(request, 'ok' if not note.startswith('but') else 'error', text + (f', {note}' if note else ''))
            audit_log('member.remove', user.id, user.username,
                      f'guild {guild.id}: {team_name}/{user_raw} ' + ('points kept' if keep_points else f'-{removed} points'))

        return RedirectResponse(page(request, guild_id) + f'/teams#{_team_anchor(team_name)}', status_code=303)

    # --- archive (back to a clean slate) ---

    @router.get('/archive')
    def archive(request: Request, guild_id: int):
        redirect = needs_setup(request, guild_id)
        if redirect:
            return redirect

        guild = current_guild(request)
        team_tables = _team_tables(repo, real_guild_of(request), guild.id)
        data = _guild_data(repo, guild.id)

        return render(
            request, 'archive.html', guild.id,
            page_title=f'Archive Artfight | {guild.name}',
            active_path='/archive',
            data=data,
            team_count=len(team_tables),
            member_count=sum(team['member_count'] for team in team_tables),
            submission_count=sum(member['submissions'] for team in team_tables for member in team['members']),
        )

    @router.post('/archive', dependencies=[Depends(require_csrf)])
    async def archive_artfight(request: Request, guild_id: int):
        """
        Archive the server's artfight and start over: the data is written
        to the archive folder, the server keeps an empty, set up artfight
        with its result message templates and scoring rules.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        blocked = blocked_mutation(request, guild_id)
        if blocked:
            return blocked

        guild = current_guild(request)
        user = get_session_user(request)

        try:
            archive_path = repo.archive_artfight(guild.id)
        except OSError as exc:
            flash(request, 'error', f'Archiving failed, nothing was changed: {exc}')
            return RedirectResponse(page(request, guild_id) + '/archive', status_code=303)

        audit_log('artfight.archive', user.id, user.username, f'guild {guild.id}: {archive_path}')
        if notify:
            notify(guild.id)
        flash(request, 'ok', f'Artfight archived as {Path(archive_path).name}. '
                             'Everything is cleared, pick a role, the channels and the dates for the next one.')
        return RedirectResponse(page(request, guild_id) + '/config', status_code=303)

    return WebPlugin(
        name='Artfight',
        slug='artfight',
        router=router,
        templates_dir=_TEMPLATES_DIR,
        guild_is_relevant=lambda guild_id: True,
        nav_items=NAV_ITEMS,
        guild_summary=lambda guild_id, guild=None: artfight_summary(repo, guild_id, guild),
        guild_is_set_up=repo.has_guild_entry,
        static_dir=_STATIC_DIR,
        description='Daily art prompts, teams and points for a server wide art fight.',
        icon='icon.svg',
        member_router=member_router,
        member_nav_items=MEMBER_NAV_ITEMS,
        member_access=lambda guild_id, member: _artfight_member(repo, guild_id, member)
    )
