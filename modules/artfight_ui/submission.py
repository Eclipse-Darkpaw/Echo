import discord
import datetime
import logging
import math
import time

from collections import Counter
from discord.ui import View, Button, Select, Modal, TextInput
from discord import SelectOption
from repositories import ArtfightRepo
from typing import Callable, Awaitable
from util import get_current_artfight_day

from . import limits, scoring

# The default scoring values, kept for imports; servers set their own
# rules on the web panel's Scoring page (see scoring.py).
SCORE_BASE = {entry['key']: entry['points'] for entry in scoring.DEFAULT_RULES['types']}
SCORE_SHADED = scoring.DEFAULT_RULES['shaded']
SCORE_BACKGROUND = scoring.DEFAULT_RULES['background']
SCORE_FRIENDLY_FIRE = scoring.DEFAULT_RULES['friendly_fire']
GRACE_PERIOD_MULTIPLIER = scoring.DEFAULT_RULES['grace_multiplier']

def join_limited(parts: list[str], limit: int = limits.FIELD_VALUE, separator: str = ', ') -> str:
    """Kept for older imports, see limits.join."""
    return limits.join(parts, limit, separator)

# members kept typing names where a user ID was asked, so every ID prompt says what one is
USER_ID_HELP = ("-# A user ID is a long number like `123456789012345678`, **not** a name or username. "
                "To copy it: turn on Developer Mode (Settings → Advanced), "
                "then right-click or long-press the member and pick **Copy User ID**.")
NOT_A_USER_ID = "That is not a user ID. Names and usernames do not work here, only the number.\n" + USER_ID_HELP

def parse_user_id(text: str) -> int | None:
    """
    A typed user ID (or a <@mention>), None when it is not one: Discord
    IDs are numbers of 17 to 20 digits.

    Last docstring edit: -FoxyHunter V5.2.1
    Last method edit: -FoxyHunter V5.2.1
    :param text: What the member typed
    :return: The user ID or None
    """
    raw = text.strip().removeprefix('<@').removeprefix('!').removesuffix('>').strip()
    return int(raw) if raw.isascii() and raw.isdigit() and 17 <= len(raw) <= 20 else None


class SubmissionData:
    """Holds all data collected during the submission process."""
    def __init__(self, guild_id: int, submitter_id: int, submitter_team: str):
        self.guild_id = guild_id
        self.submitter_id = submitter_id
        self.submitter_team = submitter_team
        
        self.image_url: str | None = None
        self.title: str | None = None
        self.submission_type: str | None = None  # Key from SCORE_BASE
        self.is_shaded: bool = False
        self.has_background: bool = False
        self.prompt_day: int | None = None
        self.prompt_text: str | None = None  # The actual prompt text
        self.collaborators: list[int] = []  # User IDs
        self.character_owners: list[int] = []  # User IDs for each character
        
        # Calculated during scoring
        self.base_score: int = 0
        self.final_score: int = 0
        self.is_grace_period: bool = False
        self.prompt_kind: str = 'current'  # 'current', 'grace', 'late' or 'unrelated'
        self.sid: int | None = None        # the short submission id, set when posting
        self.rules: dict | None = None     # the server's scoring rules, set when scoring
        self.friendly_count: int = 0
        self.enemy_count: int = 0
        self.victims: list[int] = []  # Unique enemy user IDs


def calculate_score(
    data: SubmissionData,
    artfight_repo: ArtfightRepo,
    current_prompt_day: int,
    is_within_grace_period: bool
) -> int:
    """
    Calculate the score for a submission with the server's scoring rules
    (see scoring.py; the defaults are the classic artfight formula).

    Characters owned by the submitter's team (the submitter included)
    are friendly fire, every other owner is an enemy and a victim.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0

    :param data: The submission data, updated in place
    :param artfight_repo: The artfight repository
    :param current_prompt_day: The prompt day running now
    :param is_within_grace_period: Whether the grace period after the latest prompt drop runs
    :return: The calculated score
    """
    rules = scoring.rules_for(artfight_repo, data.guild_id)
    data.rules = rules

    friendly_count = 0
    enemy_count = 0
    victims = set()

    for owner_id in data.character_owners:
        owner_team = get_user_team(artfight_repo, data.guild_id, owner_id)
        if owner_team == data.submitter_team:
            friendly_count += 1
        else:
            enemy_count += 1
            victims.add(owner_id)

    data.friendly_count = friendly_count
    data.enemy_count = enemy_count
    data.victims = list(victims)

    kind = scoring.prompt_kind(data.prompt_day, current_prompt_day, is_within_grace_period)
    data.prompt_kind = kind
    data.is_grace_period = kind == 'grace'

    try:
        result = scoring.score(
            rules, data.submission_type, data.is_shaded, data.has_background,
            enemy_count, friendly_count, kind, data.prompt_day, 1 + len(data.collaborators)
        )
        before_prompt = scoring.score(
            rules, data.submission_type, data.is_shaded, data.has_background,
            enemy_count, friendly_count, 'current', data.prompt_day, 1 + len(data.collaborators)
        )
    except scoring.FormulaError:
        # a formula that breaks on this submission falls back to the default rules
        fallback = scoring.normalise_rules(None)
        result = scoring.score(fallback, data.submission_type, data.is_shaded, data.has_background,
                               enemy_count, friendly_count, kind, data.prompt_day)
        before_prompt = result

    data.base_score = before_prompt['final']
    data.final_score = result['final']
    return data.final_score


FOOTER_SEPARATOR = ' · '

def _display_name(guild, user_id: int) -> str:
    member = guild.get_member(user_id) if guild is not None else None
    return member.display_name if member else str(user_id)

def character_owner_parts(data: SubmissionData, guild) -> tuple[list[str], list[str]]:
    """
    Whose characters a piece shows, from the owners picked in the flow:
    (victims, friendly fire) as "@mention (Name)", with "*2" for several
    of their characters, in the order they were picked. Friendly fire is
    the artists' own team, their own characters included, so a piece
    always names whose characters it shows (attacking only your own
    character used to name nobody).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param data: Scored submission data (calculate_score sets the victims)
    :param guild: The guild, for display names
    :return: (victim labels, friendly fire labels)
    """
    counts = Counter(data.character_owners)
    artists = {data.submitter_id, *data.collaborators}
    victims, friendly = [], []
    for owner, count in counts.items():
        name = _display_name(guild, owner) + (', own character' if owner in artists else '')
        label = f"<@{owner}> ({name})" + (f" ×{count}" if count > 1 else '')
        (victims if owner in data.victims else friendly).append(label)
    return victims, friendly

def submission_footer(data: SubmissionData, points_name: str) -> str:
    """
    A posted submission's footer: the score first, then the prompt day
    (with the prompt as plain text), a grace period, late or unrelated
    note and the submission id, for example
    "41 seashells · Day 2: the sea at night · Submission #7".

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param data: Scored submission data
    :param points_name: What points are called
    :return: The footer text
    """
    rules = data.rules or scoring.normalise_rules(None)
    parts = [f"{data.final_score} {points_name}"]
    if data.prompt_kind == 'unrelated':
        parts.append(f"Unrelated art ({scoring.percent(rules['unrelated_multiplier'])} score)")
    else:
        excerpt = limits.plain_excerpt(data.prompt_text, 60)
        parts.append(f"Day {data.prompt_day}: {excerpt}" if excerpt else f"Day {data.prompt_day}")
        if data.prompt_kind == 'grace':
            parts.append(f"Grace period ({scoring.percent(rules['grace_multiplier'])} score)")
        elif data.prompt_kind == 'late':
            parts.append(f"Late ({scoring.percent(rules['late_multiplier'])} score)")
    if data.sid:
        parts.append(f"Submission #{data.sid}")
    return FOOTER_SEPARATOR.join(parts)

def footer_with_score(footer: str | None, total: int, points_name: str) -> str:
    """A posted submission's footer with a changed score (the footer's first part)."""
    parts = (footer or '').split(FOOTER_SEPARATOR)
    parts[0] = f"{total} {points_name}"
    return FOOTER_SEPARATOR.join(parts)


async def post_submission_copy(repo: ArtfightRepo, guild: discord.Guild, channel: discord.TextChannel,
                               posted: discord.Message, embed: discord.Embed, data: 'SubmissionData') -> dict | None:
    """
    Copy a posted submission into the submissions thread (when the panel
    turned it on): the same embed, the artists and victims by name and a
    link to the post, so the thread is a clean list to search through
    while the channel stays open for chatting. Creates the thread the
    first time. The thread is locked, so only the bot (and moderators)
    post in it and it stays a timeline without chat; that takes Manage
    Threads, without it the thread stays open. Never stops a submission:
    problems are only logged.

    Last docstring edit: -FoxyHunter V5.2.1
    Last method edit: -FoxyHunter V5.2.1
    :param repo: The artfight repository
    :param guild: The guild
    :param channel: The submissions channel
    :param posted: The posted submission
    :param embed: Its embed
    :param data: The submission data
    :return: {'thread_id', 'thread_message_id'} or None
    """
    settings = repo.get_submission_thread(guild.id)
    if not settings['enabled']:
        return None
    try:
        thread = guild.get_thread(settings['thread_id']) if settings['thread_id'] else None
        if thread is None and settings['thread_id']:
            try:
                thread = await guild.fetch_channel(settings['thread_id'])
            except (discord.NotFound, discord.Forbidden):
                thread = None
        if thread is None or getattr(thread, 'parent_id', None) != channel.id:
            thread = await channel.create_thread(
                name=limits.fit(settings['name'] or 'Submissions', 100),
                type=discord.ChannelType.public_thread,
                auto_archive_duration=10080
            )
            repo.set_submission_thread(guild.id, thread_id=thread.id)
        # read only: a locked thread takes messages from the bot and moderators only
        me = getattr(guild, 'me', None)
        can_lock = me is not None and channel.permissions_for(me).manage_threads
        changes = {}
        if getattr(thread, 'archived', False):
            changes['archived'] = False
        if can_lock and not getattr(thread, 'locked', False):
            changes['locked'] = True
        if changes:
            try:
                await thread.edit(**changes)
            except discord.Forbidden:
                if 'locked' not in changes:
                    raise
                # the lock was refused: still post, in the open thread
                logging.getLogger('artfight').warning(f'Could not lock the submissions thread in guild {guild.id}')
                if 'archived' in changes:
                    await thread.edit(archived=False)
        artists = [data.submitter_id] + list(data.collaborators)
        line = f"**{data.title or 'Untitled'}** (#{data.sid}) by {limits.join([f'<@{a}>' for a in artists], 600)}"
        if data.victims:
            line += f" on {limits.join([f'<@{v}>' for v in data.victims], 900)}"
        copy = await thread.send(
            content=limits.content(f"{line}\n{posted.jump_url}"),
            embed=embed,
            allowed_mentions=discord.AllowedMentions(users=bool(settings['notify']), roles=False, everyone=False)
        )
        return {'thread_id': thread.id, 'thread_message_id': copy.id}
    except (discord.HTTPException, AttributeError) as e:
        logging.getLogger('artfight').warning(f'Could not copy submission #{data.sid} to the thread in guild {guild.id}: {e}')
        return None


def get_user_team(artfight_repo: ArtfightRepo, guild_id: int, user_id: int) -> str | None:
    """Get which team a user is on."""
    teams = artfight_repo.get_teams(guild_id)
    for team_name in teams.keys():
        if artfight_repo.get_team_member(guild_id, team_name, user_id) is not None:
            return team_name
    return None


def get_all_participants(
    artfight_repo: ArtfightRepo,
    guild: 'discord.Guild',
    guild_id: int,
    exclude_user_id: int | None = None,
    team_filter: str | None = None
) -> list[tuple[int, str, str]]:
    """
    Get all artfight participants as (user_id, display_name, team_name).
    
    :param artfight_repo: The artfight repository
    :param guild: The Discord guild (for member lookups)
    :param guild_id: The guild ID
    :param exclude_user_id: User ID to exclude (e.g., the submitter)
    :param team_filter: If set, only return members of this team
    :return: List of (user_id, display_name, team_name) tuples
    """
    participants = []
    teams = artfight_repo.get_teams(guild_id)
    
    for team_name in teams.keys():
        if team_filter and team_name != team_filter:
            continue
        
        members = artfight_repo.get_team_members(guild_id, team_name) or {}
        for user_id_str in members.keys():
            user_id = int(user_id_str)
            if exclude_user_id and user_id == exclude_user_id:
                continue
            
            member = guild.get_member(user_id)
            if member:
                display_name = member.display_name[:50]
            else:
                display_name = f"User {user_id}"
            
            participants.append((user_id, display_name, team_name))
    
    return participants


def split_score_for_collab(total_score: int, num_collaborators: int, submitter_gets_extra: bool = True) -> list[int]:
    """
    Split score among collaborators.
    If not evenly divisible, submitter gets the extra point(s).
    
    :param total_score: The total score to split
    :param num_collaborators: Number of people to split between (including submitter)
    :param submitter_gets_extra: If True, submitter gets the remainder
    :return: List of scores, first element is submitter's share
    """
    if num_collaborators <= 1:
        return [total_score]
    
    base_share = total_score // num_collaborators
    remainder = total_score % num_collaborators
    
    shares = [base_share] * num_collaborators
    if submitter_gets_extra:
        shares[0] += remainder
    
    return shares


class SubmissionTypeSelect(Select):
    """
    Dropdown for selecting the submission type, from the server's scoring rules.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, rules: dict | None = None):
        rules = rules or scoring.normalise_rules(None)
        options = [
            SelectOption(
                label=entry['label'][:100],
                value=entry['key'],
                description=f"+{entry['points']} base points"
            )
            for entry in rules['types'][:25]
        ]
        super().__init__(
            placeholder="What type of submission is this?",
            options=options,
            custom_id="submission_type_select"
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.data.submission_type = self.values[0]
        await self.view.advance_step(interaction)


class PromptDaySelect(Select):
    """Dropdown for selecting which prompt day this submission is for."""
    def __init__(self, prompts: dict[str, str], current_day: int):
        options = []
        for day_str, prompt_text in sorted(prompts.items(), key=lambda x: int(x[0]), reverse=True):
            day = int(day_str)
            if day <= current_day:
                # Truncate prompt text if too long
                display_text = prompt_text[:50] + "..." if len(prompt_text) > 50 else prompt_text
                is_current = day == current_day
                options.append(SelectOption(
                    label=f"Day {day}{' (Current)' if is_current else ''}",
                    value=day_str,
                    description=display_text,
                    default=is_current
                ))
        
        # Limit to 25 options (Discord limit)
        options = options[:25]
        
        super().__init__(
            placeholder="Which prompt is this submission for?",
            options=options,
            custom_id="prompt_day_select"
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.data.prompt_day = int(self.values[0])
        await self.view.advance_step(interaction)


class ShadedView(View):
    """Buttons for shaded yes/no."""
    def __init__(self, parent_view: 'SubmissionFlowView'):
        super().__init__(timeout=300)
        self.parent_view = parent_view

    @discord.ui.button(label="Yes, it's shaded", style=discord.ButtonStyle.success, custom_id="shaded_yes")
    async def shaded_yes(self, interaction: discord.Interaction, button: Button):
        self.parent_view.data.is_shaded = True
        await self.parent_view.advance_step(interaction)

    @discord.ui.button(label="No shading", style=discord.ButtonStyle.secondary, custom_id="shaded_no")
    async def shaded_no(self, interaction: discord.Interaction, button: Button):
        self.parent_view.data.is_shaded = False
        await self.parent_view.advance_step(interaction)


class BackgroundView(View):
    """Buttons for background yes/no."""
    def __init__(self, parent_view: 'SubmissionFlowView'):
        super().__init__(timeout=300)
        self.parent_view = parent_view

    @discord.ui.button(label="Yes, has background", style=discord.ButtonStyle.success, custom_id="bg_yes")
    async def bg_yes(self, interaction: discord.Interaction, button: Button):
        self.parent_view.data.has_background = True
        await self.parent_view.advance_step(interaction)

    @discord.ui.button(label="No background", style=discord.ButtonStyle.secondary, custom_id="bg_no")
    async def bg_no(self, interaction: discord.Interaction, button: Button):
        self.parent_view.data.has_background = False
        await self.parent_view.advance_step(interaction)


class CharacterCountModal(Modal):
    """Modal to input number of characters."""
    def __init__(self, parent_view: 'SubmissionFlowView'):
        super().__init__(title="Character Count")
        self.parent_view = parent_view
        
        self.count_input = TextInput(
            label="How many characters are in your attack?",
            placeholder="Enter a number (e.g., 2)",
            min_length=1,
            max_length=3,
            required=True
        )
        self.add_item(self.count_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            count = int(self.count_input.value)
            if count <= 0:
                await interaction.response.send_message("Please enter a number greater than 0.", ephemeral=True)
                return
            
            # First 9 days: max 5 characters
            if self.parent_view.current_day <= 9 and count > 5:
                await interaction.response.send_message("Maximum 5 characters allowed during the first 9 days of artfight.", ephemeral=True)
                return
            
            self.parent_view.character_count = count
            await self.parent_view.advance_step(interaction)
        except ValueError:
            await interaction.response.send_message("Please enter a valid number.", ephemeral=True)


class TitleModal(Modal):
    """Modal to input submission title."""
    def __init__(self, parent_view: 'SubmissionFlowView'):
        super().__init__(title="Submission Title")
        self.parent_view = parent_view
        
        self.title_input = TextInput(
            label="What is the title of this piece?",
            placeholder="Enter a title for your submission",
            min_length=1,
            max_length=100,
            required=True
        )
        self.add_item(self.title_input)

    async def on_submit(self, interaction: discord.Interaction):
        self.parent_view.data.title = self.title_input.value
        await self.parent_view.advance_step(interaction)


class ConfirmationView(View):
    """Final confirmation view with Submit/Cancel."""
    def __init__(self, parent_view: 'SubmissionFlowView'):
        super().__init__(timeout=300)
        self.parent_view = parent_view

    @discord.ui.button(label="✅ SUBMIT", style=discord.ButtonStyle.success, custom_id="confirm_submit")
    async def confirm(self, interaction: discord.Interaction, button: Button):
        await self.parent_view.finalize_submission(interaction)

    @discord.ui.button(label="❌ CANCEL", style=discord.ButtonStyle.danger, custom_id="cancel_submit")
    async def cancel(self, interaction: discord.Interaction, button: Button):
        await interaction.response.edit_message(content="Submission cancelled.", embed=None, view=None)
        self.parent_view.stop()


def build_submission_embed(
    data: SubmissionData,
    team_role: discord.Role | None,
    points_name: str,
    guild: discord.Guild
) -> discord.Embed:
    """
    Build the submission embed to be posted in the submissions channel:
    the artists, the victims and the friendly fire by name, the score and
    the prompt day in the footer.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param data: The scored submission data
    :param team_role: The attacking team's role (for color)
    :param points_name: The custom name for points
    :param guild: The Discord guild
    :return: The submission embed
    """
    embed = discord.Embed(
        title=(data.title or 'Untitled')[:256],
        color=team_role.color if team_role else discord.Color.purple()
    )
    if data.image_url:
        embed.set_image(url=data.image_url)

    artists = [data.submitter_id] + list(data.collaborators)
    embed.add_field(name="⚔️ Attack by", value=limits.join([f"<@{a}> ({_display_name(guild, a)})" for a in artists]), inline=True)
    victims, friendly = character_owner_parts(data, guild)
    if victims:
        embed.add_field(name="Victims", value=limits.join(victims), inline=True)
    if friendly:
        embed.add_field(name="Friendly Fire", value=limits.join(friendly), inline=True)

    embed.set_footer(text=submission_footer(data, points_name))
    return limits.embed(embed)


def build_preview_embed(
    data: SubmissionData,
    points_name: str,
    team_role: discord.Role | None = None,
    guild: discord.Guild | None = None
) -> discord.Embed:
    """
    The review before posting: every answer, whose characters the piece
    shows and what it scores.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param data: The scored submission data
    :param points_name: What points are called
    :param team_role: The submitter's team role (for color)
    :param guild: The guild, for display names
    :return: The review embed
    """
    embed = discord.Embed(
        title=f"Submission Preview: {data.title or 'Untitled'}"[:256],
        color=team_role.color if team_role else discord.Color.blue()
    )
    if data.image_url:
        embed.set_image(url=data.image_url)

    rules = data.rules or scoring.normalise_rules(None)
    embed.add_field(name="Type", value=scoring.type_label(rules, data.submission_type), inline=True)
    embed.add_field(name="Shaded", value="Yes" if data.is_shaded else "No", inline=True)
    embed.add_field(name="Background", value="Yes" if data.has_background else "No", inline=True)
    if data.prompt_kind == 'unrelated':
        prompt = "Unrelated art, not for a prompt"
    else:
        excerpt = limits.plain_excerpt(data.prompt_text, 100)
        prompt = f"Day {data.prompt_day}: {excerpt}" if excerpt else f"Day {data.prompt_day}"
    embed.add_field(name="Prompt", value=prompt, inline=False)

    victims, friendly = character_owner_parts(data, guild)
    embed.add_field(name="Victims", value=limits.join(victims) if victims else "None, no enemy characters", inline=True)
    embed.add_field(name="Friendly Fire", value=limits.join(friendly) if friendly else "None", inline=True)
    if data.collaborators:
        embed.add_field(name="Collaborators", value=limits.join([f"<@{c}> ({_display_name(guild, c)})" for c in data.collaborators]), inline=False)

    score_text = f"**{data.final_score}** {points_name}"
    if data.prompt_kind == 'grace':
        score_text += f" *({scoring.percent(rules['grace_multiplier'])}, grace period)*"
    elif data.prompt_kind == 'late':
        score_text += f" *({scoring.percent(rules['late_multiplier'])}, late)*"
    elif data.prompt_kind == 'unrelated':
        score_text += f" *({scoring.percent(rules['unrelated_multiplier'])}, unrelated art)*"
    if data.collaborators:
        artist_shares = scoring.shares(rules, data.final_score, 1 + len(data.collaborators))
        score_text += f"\nYour share: **{artist_shares[0]}** {points_name}"
    embed.add_field(name="Total Score", value=score_text, inline=False)

    return limits.embed(embed)


class FlowStepView(View):
    """
    The view of one submission step. It never times out on its own (the
    flow closes after a stretch of inactivity instead), only the submitter
    can use it, and every press counts as activity.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, flow: 'SubmissionFlowView'):
        super().__init__(timeout=None)
        self.flow = flow
        flow._views.append(self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.flow.submitter.id or self.flow.is_finished():
            return False
        self.flow.touch()
        return True


class SubmissionFlowView(View):
    """
    Main orchestrator for the submission flow in DMs.
    Guides the user through all steps of submitting artwork.

    Every step names its number ("Step 3 of 9"). The flow stays open as
    long as the submitter is active and closes after IDLE_MINUTES without
    any message or button press; a reminder comes IDLE_WARNING minutes
    before that.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    IDLE_MINUTES = 30
    IDLE_WARNING = 5
    TOTAL_STEPS = 9
    MAX_CHARACTERS = 25   # one piece can tag at most this many characters
    
    # Flow steps, Image upload first!
    STEP_IMAGE = 0
    STEP_TITLE = 1
    STEP_TYPE = 2
    STEP_SHADED = 3
    STEP_BACKGROUND = 4
    STEP_CHAR_COUNT = 5
    STEP_CHAR_OWNERS = 6  # Repeats for each character
    STEP_CHAR_OWNER_INPUT = 7  # For typing character owner user ID
    STEP_COLLABORATORS = 8
    STEP_COLLAB_INPUT = 9  # For typing collaborator user ID
    STEP_CONFIRM = 10
    
    # Steps that expect a text message (not button/select)
    MESSAGE_STEPS = {STEP_IMAGE, STEP_TITLE, STEP_CHAR_COUNT, STEP_COLLAB_INPUT, STEP_CHAR_OWNER_INPUT}
    
    def __init__(
        self,
        artfight_repo: ArtfightRepo,
        guild: discord.Guild,
        submitter: discord.Member,
        submitter_team: str,
        prompt_day: int,
        dm_channel: discord.DMChannel,
        submissions_channel: discord.TextChannel,
        on_complete: Callable[['SubmissionData'], Awaitable[None]] | None = None
    ):
        super().__init__(timeout=600)  # 10 minute timeout
        self.artfight_repo = artfight_repo
        self.guild = guild
        self.submitter = submitter
        self.submitter_team = submitter_team
        self.dm_channel = dm_channel
        self.submissions_channel = submissions_channel
        self.on_complete = on_complete
        
        self.data = SubmissionData(guild.id, submitter.id, submitter_team)
        self.data.prompt_day = prompt_day  # Set from command parameter
        
        self.current_step = self.STEP_IMAGE
        self.character_count = 0
        self.current_character = 0
        self.message: discord.Message | None = None
        self._views: list[View] = []
        self._owner_message: discord.Message | None = None
        self.last_activity = time.monotonic()
        self.idle_warned = False
        
        # Cache participants for selection (populated in start())
        self._all_participants: list[tuple[int, str, str]] = []  # All participants (for char owners)
        self._team_participants: list[tuple[int, str, str]] = []  # Same team only (for collabs)
        self._participants_by_team: dict[str, list[tuple[int, str, str]]] = {}  # By team (for multi-message owner selection)
        
        # Get current artfight day info for grace period calculation
        start_date = artfight_repo.get_start_date(guild.id)
        prompt_time = artfight_repo.get_next_prompt_hour(guild.id)
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        self.rules = scoring.rules_for(artfight_repo, guild.id)
        
        # Calculate current day based on when prompts drop, not calendar date
        if start_date:
            self.current_day = get_current_artfight_day(start_date, prompt_time, now_utc)
        else:
            self.current_day = 1
        
        # Grace period: the first minutes after the latest prompt drop (server rule)
        self.is_within_grace_period = bool(start_date) and scoring.within_grace(self.rules, prompt_time, now_utc)

    def _is_artfight_over(self) -> bool:
        """
        Check if artfight has ended.
        Returns True if we're past the end date, or past prompt hour on the last day.
        Note: There is NO grace period at the end of artfight - only for late submissions during the event.
        """
        end_date = self.artfight_repo.get_end_date(self.guild.id)
        if end_date is None:
            return True  # No end date = not configured
        
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        current_date = now_utc.date()
        
        if current_date > end_date:
            return True
        
        if current_date == end_date:
            # On the last day, artfight ends at prompt hour - NO grace period
            prompt_time = self.artfight_repo.get_next_prompt_hour(self.guild.id)
            if prompt_time:
                if now_utc.time() >= prompt_time:
                    return True
        
        return False

    def expects_message(self) -> bool:
        """Return True if the current step expects a text message input."""
        return self.current_step in self.MESSAGE_STEPS

    def touch(self):
        """The submitter did something: the idle clock starts again."""
        self.last_activity = time.monotonic()
        self.idle_warned = False

    def idle_seconds(self) -> float:
        return time.monotonic() - self.last_activity

    def _view(self) -> 'FlowStepView':
        """A view for the current step."""
        return FlowStepView(self)

    def stop(self):
        """Close the flow and every step view it sent."""
        for view in self._views:
            view.stop()
        super().stop()

    def step(self, number: int, title: str) -> str:
        """A step heading, for example '**Step 3 of 9: Type**'."""
        return f"**Step {number} of {self.TOTAL_STEPS}: {title}**"

    async def warn_idle(self):
        """Remind the submitter before the flow closes, with a button to keep it open."""
        self.idle_warned = True
        view = self._view()
        keep = Button(label="Keep it open", style=discord.ButtonStyle.success)

        async def keep_open(interaction: discord.Interaction):
            await interaction.response.edit_message(content="👍 Your submission stays open, carry on where you were.", view=None)
        keep.callback = keep_open
        view.add_item(keep)
        await self.dm_channel.send(
            f"⏳ **Still there?** Your submission closes in {self.IDLE_WARNING} minutes if nothing happens. "
            f"Answer the last question or press the button to keep it open.",
            view=view
        )

    async def go_back(self, interaction: discord.Interaction | None = None):
        """
        Go back to the previous step and undo the data set in the current step.
        
        Flow order: IMAGE → TITLE → TYPE → SHADED → BACKGROUND → CHAR_COUNT → CHAR_OWNERS → COLLABORATORS → CONFIRM
        """
        # Define what to clear and where to go for each step
        step_actions = {
            self.STEP_TITLE: (self.STEP_IMAGE, self._clear_image, self.ask_for_image),
            self.STEP_TYPE: (self.STEP_TITLE, self._clear_title, self.show_title_prompt),
            self.STEP_SHADED: (self.STEP_TYPE, self._clear_type, self.show_type_select),
            self.STEP_BACKGROUND: (self.STEP_SHADED, self._clear_shaded, self.show_shaded_buttons),
            self.STEP_CHAR_COUNT: (self.STEP_BACKGROUND, self._clear_background, self.show_background_buttons),
            self.STEP_CHAR_OWNERS: (self.STEP_CHAR_COUNT, self._clear_char_count, self.ask_character_count),
            self.STEP_CHAR_OWNER_INPUT: (self.STEP_CHAR_OWNERS, self._clear_nothing, self.ask_character_owner),  # Just re-show dropdowns
            # only the last owner is picked again, the others stay
            self.STEP_COLLABORATORS: (self.STEP_CHAR_OWNERS, self._clear_collaborators, self._go_back_to_last_char_owner),
            # typing an ID: back to the collaborator picker it came from
            self.STEP_COLLAB_INPUT: (self.STEP_COLLABORATORS, self._clear_nothing, self.show_collaborator_select),
            # the review: back to the collaborators as they were (solo: the solo or collab question)
            self.STEP_CONFIRM: (self.STEP_COLLABORATORS, self._clear_nothing, self._show_collaborators_again),
        }
        
        if self.current_step == self.STEP_IMAGE:
            # Can't go back from the first step
            if interaction:
                await interaction.response.send_message("This is the first step, can't go back further.", ephemeral=True)
            else:
                await self.dm_channel.send("This is the first step, can't go back further.")
            return
        
        # Handle going back within character owners (multiple characters)
        if self.current_step == self.STEP_CHAR_OWNERS and self.current_character > 1:
            # Go back to previous character
            self.current_character -= 1
            if self.data.character_owners:
                self.data.character_owners.pop()
            if interaction:
                await interaction.response.edit_message(content="Going back to previous character...", view=None)
            if self._owner_message is None:
                await self._cleanup_owner_messages()
            await self.ask_character_owner()
            return
        
        action = step_actions.get(self.current_step)
        if action:
            prev_step, clear_func, show_func = action
            clear_func()
            self.current_step = prev_step
            
            if interaction:
                await interaction.response.edit_message(content="⬅️ Going back...", view=None)
            
            await show_func()
        else:
            if interaction:
                await interaction.response.send_message("Cannot go back from this step.", ephemeral=True)

    def _clear_nothing(self):
        """Placeholder for steps that don't need data clearing."""
        pass

    def _clear_image(self):
        """Clear the image data."""
        self.data.image_url = None

    def _clear_title(self):
        """Clear the title data."""
        self.data.title = None

    def _clear_type(self):
        """Clear the submission type."""
        self.data.submission_type = None

    def _clear_shaded(self):
        """Clear the shaded flag."""
        self.data.is_shaded = False

    def _clear_background(self):
        """Clear the background flag."""
        self.data.has_background = False

    def _clear_char_count(self):
        """Clear character count and reset character tracking."""
        self.character_count = 0
        self.current_character = 0
        self.data.character_owners = []

    def _clear_collaborators(self):
        """Clear collaborators list."""
        self.data.collaborators = []

    async def _show_collaborators_again(self):
        """The collaborators screen that fits: the list with Remove Last when there are some, else the question."""
        if self.data.collaborators:
            await self.show_add_more_collaborators()
        else:
            await self.show_collaborator_question()

    async def _remove_last_collaborator(self, interaction: discord.Interaction):
        """
        Go Back and Remove Last on the collaborator screens: take the last
        added collaborator off; with none left, back to the solo or collab
        question.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1
        :param interaction: The button press
        :return: None
        """
        self.current_step = self.STEP_COLLABORATORS
        if self.data.collaborators:
            removed = self.data.collaborators.pop()
            await interaction.response.edit_message(content=f"⬅️ Removed <@{removed}>", view=None)
        else:
            await interaction.response.edit_message(content="⬅️ Going back...", view=None)
        await self._show_collaborators_again()

    async def _go_back_to_last_char_owner(self):
        """Go back to the last character owner selection."""
        if self.character_count > 0:
            self.current_character = self.character_count
            if self.data.character_owners:
                self.data.character_owners.pop()  # Remove the last one so they can re-select
            await self.ask_character_owner()
        else:
            # No characters were set, go back to the background question
            self.current_step = self.STEP_BACKGROUND
            await self.show_background_buttons()

    def _create_back_button(self, row: int = 4) -> Button:
        """Create a 'Go Back' button for use in views."""
        back_btn = Button(label="⬅️ Go Back", style=discord.ButtonStyle.secondary, row=row)
        
        async def back_callback(interaction: discord.Interaction):
            await self.go_back(interaction)
        
        back_btn.callback = back_callback
        return back_btn

    async def _check_artfight_active(self) -> bool:
        """
        Check if artfight is still active. If not, notify the user and return False.
        Call this before key steps to interrupt if time is up.
        """
        if self._is_artfight_over():
            await self.dm_channel.send(
                "**Sorry, artfight has ended!**\n"
                "The submission window has closed. "
                "Your submission could not be completed in time.\n"
            )
            self.stop()
            return False
        return True

    async def start(self):
        """Start the submission flow by asking for image upload."""
        # Cache all participants for character owner selection (includes self - can attack yourself)
        self._all_participants = get_all_participants(
            self.artfight_repo,
            self.guild,
            self.guild.id,
            exclude_user_id=None  # Include self - user can attack themselves
        )
        
        # Cache participants grouped by team for multi-message owner selection
        self._participants_by_team: dict[str, list[tuple[int, str, str]]] = {}
        teams = self.artfight_repo.get_teams(self.guild.id)
        for team_name in teams.keys():
            team_participants = get_all_participants(
                self.artfight_repo,
                self.guild,
                self.guild.id,
                exclude_user_id=None,
                team_filter=team_name
            )
            if team_participants:
                self._participants_by_team[team_name] = sorted(team_participants, key=lambda p: p[1].lower())
        
        # Cache same-team participants for collaborator selection (excludes self)
        self._team_participants = get_all_participants(
            self.artfight_repo,
            self.guild,
            self.guild.id,
            exclude_user_id=self.submitter.id,
            team_filter=self.submitter_team
        )
        
        # Start with image upload
        self.current_step = self.STEP_IMAGE
        await self.ask_for_image()

    async def show_collaborator_question(self):
        """
        Solo or collab: solo is the usual answer (the green button), a
        collab with teammates is the grey one.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.1
        """
        view = self._view()
        self.current_step = self.STEP_COLLABORATORS
        
        async def solo(interaction: discord.Interaction):
            self.data.collaborators = []
            await interaction.response.edit_message(content="Solo submission", view=None)
            await self.show_confirmation()
        
        async def collaborated(interaction: discord.Interaction):
            await interaction.response.edit_message(content="Working with collaborators", view=None)
            await self.show_collaborator_select()
        
        solo_btn = Button(label="Solo, just me", style=discord.ButtonStyle.success)
        solo_btn.callback = solo
        collab_btn = Button(label="Collaborated", style=discord.ButtonStyle.secondary)
        collab_btn.callback = collaborated
        
        view.add_item(solo_btn)
        view.add_item(collab_btn)
        view.add_item(self._create_back_button(row=0))
        
        await self.dm_channel.send(
            f"{self.step(8, 'Solo or collab')}\nDid you make this piece on your own? "
            f"If teammates made it with you, pick **Collaborated**: the points then get split amongst everyone who worked on it.",
            view=view
        )

    async def show_collaborator_select(self):
        """
        Show the collaborator selection - dropdown(s) of team members or
        type a user ID. Go Back works like Remove Last: it takes the last
        added collaborator off, with none it goes back to the solo or
        collab question.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1
        """
        view = self._view()
        self.current_step = self.STEP_COLLABORATORS
        
        # Filter out already selected collaborators and the submitter themselves
        available = [p for p in self._team_participants 
                     if p[0] not in self.data.collaborators and p[0] != self.submitter.id]
        
        # Callback for when a collaborator is selected from any dropdown
        async def member_selected(interaction: discord.Interaction):
            selected_id = int(interaction.data['values'][0])
            if selected_id not in self.data.collaborators:
                self.data.collaborators.append(selected_id)
            
            collab_mentions = [f"<@{c}>" for c in self.data.collaborators]
            await interaction.response.edit_message(
                content=limits.fit(f"Collaborators: {limits.join(collab_mentions, 1900)}", limits.MESSAGE),
                view=None
            )
            # Ask if they want to add more
            await self.show_add_more_collaborators()
        
        # Create multiple dropdowns if needed (max 25 per dropdown, max 3 dropdowns to leave room for buttons)
        if available:
            # Sort by display name for better UX
            sorted_available = sorted(available, key=lambda p: p[1].lower())
            
            # Split into chunks of 25
            chunks = [sorted_available[i:i+25] for i in range(0, len(sorted_available), 25)]
            
            # Add up to 3 dropdowns (leaving room for Type ID and Done buttons)
            for chunk_idx, chunk in enumerate(chunks[:3]):
                options = []
                for user_id, display_name, team_name in chunk:
                    options.append(SelectOption(
                        label=display_name[:100],
                        value=str(user_id),
                        description=f"User ID: {user_id}"[:100]
                    ))
                
                if options:
                    # Create range label for dropdown
                    first_name = chunk[0][1][:1].upper()
                    last_name = chunk[-1][1][:1].upper()
                    range_label = f"{first_name}-{last_name}" if first_name != last_name else first_name
                    
                    select = Select(
                        placeholder=f"Add collaborator ({range_label})" if len(chunks) > 1 else "Select a teammate to add as collaborator",
                        options=options,
                        row=chunk_idx
                    )
                    select.callback = member_selected
                    view.add_item(select)
        
        # Button to type user ID manually (always available)
        async def type_id(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content=f"Type the **user ID** of your collaborator (the number, not their name):\n{USER_ID_HELP}\n-# Type `back` to go back",
                view=None
            )
            self.current_step = self.STEP_COLLAB_INPUT
        
        # Button to skip/done
        async def done_collabs(interaction: discord.Interaction):
            if self.data.collaborators:
                collab_mentions = [f"<@{c}>" for c in self.data.collaborators]
                await interaction.response.edit_message(
                    content=limits.fit(f"Collaborators: {limits.join(collab_mentions, 1900)}", limits.MESSAGE),
                    view=None
                )
            else:
                await interaction.response.edit_message(content="Solo submission", view=None)
            await self.show_confirmation()
        
        type_btn = Button(label="📝 Type User ID Instead", style=discord.ButtonStyle.primary, row=4)
        type_btn.callback = type_id
        done_btn = Button(label="Done Adding" if self.data.collaborators else "Skip", style=discord.ButtonStyle.success, row=4)
        done_btn.callback = done_collabs
        back_btn = Button(label="⬅️ Remove Last" if self.data.collaborators else "⬅️ Go Back",
                          style=discord.ButtonStyle.secondary, row=4)
        back_btn.callback = self._remove_last_collaborator
        
        view.add_item(type_btn)
        view.add_item(done_btn)
        view.add_item(back_btn)
        
        current_collabs = ""
        if self.data.collaborators:
            collab_mentions = [f"<@{c}>" for c in self.data.collaborators]
            current_collabs = f"\n\n**Current collaborators:** {limits.join(collab_mentions, 1500)}"
        
        # Show message - mention if there are more than 75 teammates (3 dropdowns worth)
        if len(available) > 75:
            await self.dm_channel.send(
                f"**Select a collaborator from your team** (or type their **user ID**, not their name):\n"
                f"-# (Showing first 75 teammates alphabetically){current_collabs}",
                view=view
            )
        else:
            await self.dm_channel.send(
                f"**Select a collaborator from your team** (or type their **user ID**, not their name):{current_collabs}",
                view=view
            )

    async def show_add_more_collaborators(self):
        """Ask if user wants to add more collaborators."""
        view = self._view()
        self.current_step = self.STEP_COLLABORATORS
        
        async def add_more(interaction: discord.Interaction):
            await interaction.response.edit_message(content="Adding more...", view=None)
            await self.show_collaborator_select()
        
        async def done(interaction: discord.Interaction):
            collab_mentions = [f"<@{c}>" for c in self.data.collaborators]
            await interaction.response.edit_message(
                content=limits.fit(f"Final collaborators: {limits.join(collab_mentions, 1900)}", limits.MESSAGE),
                view=None
            )
            # Collaborators done, go to confirmation
            await self.show_confirmation()
        
        add_btn = Button(label="Add Another", style=discord.ButtonStyle.primary)
        add_btn.callback = add_more
        done_btn = Button(label="Done Adding", style=discord.ButtonStyle.success)
        done_btn.callback = done
        remove_btn = Button(label="⬅️ Remove Last", style=discord.ButtonStyle.secondary)
        remove_btn.callback = self._remove_last_collaborator
        
        view.add_item(add_btn)
        view.add_item(done_btn)
        view.add_item(remove_btn)
        
        collab_mentions = [f"<@{c}>" for c in self.data.collaborators]
        await self.dm_channel.send(
            limits.fit(f"**Current collaborators:** {limits.join(collab_mentions, 1800)}\n\nAdd more collaborators?", limits.MESSAGE),
            view=view
        )

    async def ask_for_image(self):
        """Ask for the image upload with a cancel option."""
        view = self._view()
        
        cancel_btn = Button(label="🫷 Cancel Submission", style=discord.ButtonStyle.gray)
        
        async def cancel_callback(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content="**Submission cancelled.**\nYou can start a new submission anytime with `/artfight submit`.",
                view=None
            )
            self.stop()
        
        cancel_btn.callback = cancel_callback
        view.add_item(cancel_btn)
        
        await self.dm_channel.send(
            f"{self.step(1, 'Your art')}\n"
            "Send the image of your piece here in this DM, as an upload (not a link).\n\n"
            "-# Started this by mistake? Cancel below.",
            view=view
        )

    async def handle_message(self, message: discord.Message) -> bool:
        """
        Handle a message from the user during the flow.
        Returns True if the message was handled, False otherwise.
        """
        if message.author.id != self.submitter.id:
            return False
        
        # Check for "back" command in text input steps
        if message.content.strip().lower() == "back" and self.current_step in self.MESSAGE_STEPS:
            if self.current_step == self.STEP_IMAGE:
                await self.dm_channel.send("This is the first step, can't go back further.")
            else:
                await self.go_back(None)
            return True
        
        if self.current_step == self.STEP_COLLAB_INPUT:
            # User is typing a user ID for collaborator
            user_id = parse_user_id(message.content)
            if user_id is None:
                await self.dm_channel.send(NOT_A_USER_ID)
                return True
            # Validate the user
            if user_id == self.submitter.id:
                await self.dm_channel.send("You can't add yourself as a collaborator!")
                return True
            
            # Check if on same team
            collab_team = get_user_team(self.artfight_repo, self.guild.id, user_id)
            if collab_team is None:
                await self.dm_channel.send("Nobody in the artfight has that user ID. Check that you copied the right member's ID.")
                return True
            
            if collab_team != self.submitter_team:
                await self.dm_channel.send("Cross-team collaborations are not allowed!")
                return True
            
            if user_id in self.data.collaborators:
                await self.dm_channel.send("This user is already in your collaborator list!")
                return True
            
            self.data.collaborators.append(user_id)
            await self.show_add_more_collaborators()
            return True
        
        if self.current_step == self.STEP_CHAR_OWNER_INPUT:
            # User is typing a user ID for character owner
            user_id = parse_user_id(message.content)
            if user_id is None:
                await self.dm_channel.send(NOT_A_USER_ID)
                return True
            # Validate the user is a participant
            owner_team = get_user_team(self.artfight_repo, self.guild.id, user_id)
            if owner_team is None:
                await self.dm_channel.send("Nobody in the artfight has that user ID. Check that you copied the right member's ID.")
                return True
            
            # Get display name for the selected user
            member = self.guild.get_member(user_id)
            display_name = member.display_name if member else f"User {user_id}"
            
            self.data.character_owners.append(user_id)
            await self.dm_channel.send(f"Character {self.current_character}: <@{user_id}> ({display_name})")
            
            self.current_character += 1
            if self.current_character <= self.character_count:
                # Go back to dropdown selection for next character
                self.current_step = self.STEP_CHAR_OWNERS
                await self.ask_character_owner()
            else:
                # After all characters, ask about collaborators
                self.current_step = self.STEP_COLLABORATORS
                await self.show_collaborator_question()
            return True
        
        if self.current_step == self.STEP_IMAGE:
            # Check for image attachment
            if not message.attachments:
                await self.dm_channel.send("No image attached. Please send an image.")
                return True
            
            attachment = message.attachments[0]
            if not attachment.content_type or not attachment.content_type.startswith('image/'):
                await self.dm_channel.send("Please send an image file (PNG, JPG, etc.).")
                return True
            
            self.data.image_url = attachment.url
            self.current_step = self.STEP_TITLE
            await self.show_title_prompt()
            return True
        
        if self.current_step == self.STEP_TITLE:
            return await self.handle_title_response(message)
        
        if self.current_step == self.STEP_CHAR_COUNT:
            return await self.handle_character_count(message)
        
        return False

    async def show_title_prompt(self):
        """Ask for the title."""
        await self.dm_channel.send(
            f"{self.step(2, 'Title')}\n"
            "What is the title of this piece? Reply with the title, up to 100 characters.\n"
            "-# Type `back` to go back"
        )
        self.current_step = self.STEP_TITLE

    async def handle_title_response(self, message: discord.Message) -> bool:
        """Handle the title response."""
        if self.current_step != self.STEP_TITLE:
            return False
        if message.author.id != self.submitter.id:
            return False
        
        self.data.title = message.content[:100]  # Limit to 100 chars
        self.current_step = self.STEP_TYPE
        await self.show_type_select()
        return True

    async def show_type_select(self):
        """Show the submission type dropdown."""
        view = self._view()
        select = SubmissionTypeSelect(self.rules)
        view.add_item(select)
        view.add_item(self._create_back_button(row=1))
        
        # Override the select callback to use our flow
        async def new_callback(interaction: discord.Interaction):
            self.data.submission_type = select.values[0]
            self.current_step = self.STEP_SHADED
            await interaction.response.edit_message(
                content=f"Type: **{scoring.type_label(self.rules, select.values[0])}**",
                view=None
            )
            await self.show_shaded_buttons()
        select.callback = new_callback
        
        self.message = await self.dm_channel.send(
            f"{self.step(3, 'Type')}\nWhat type of submission is this? Pick the one that fits best.",
            view=view
        )

    async def show_shaded_buttons(self):
        """Show shaded yes/no buttons."""
        view = self._view()
        
        async def shaded_yes(interaction: discord.Interaction):
            self.data.is_shaded = True
            await interaction.response.edit_message(content="Shaded: **Yes**", view=None)
            self.current_step = self.STEP_BACKGROUND
            await self.show_background_buttons()
        
        async def shaded_no(interaction: discord.Interaction):
            self.data.is_shaded = False
            await interaction.response.edit_message(content="Shaded: **No**", view=None)
            self.current_step = self.STEP_BACKGROUND
            await self.show_background_buttons()
        
        yes_btn = Button(label="Yes, it is shaded", style=discord.ButtonStyle.success)
        yes_btn.callback = shaded_yes
        no_btn = Button(label="No shading", style=discord.ButtonStyle.secondary)
        no_btn.callback = shaded_no
        
        view.add_item(yes_btn)
        view.add_item(no_btn)
        view.add_item(self._create_back_button(row=0))
        
        await self.dm_channel.send(f"{self.step(4, 'Shading')}\nIs this piece shaded?", view=view)

    async def show_background_buttons(self):
        """Show background yes/no buttons."""
        view = self._view()
        
        async def bg_yes(interaction: discord.Interaction):
            self.data.has_background = True
            await interaction.response.edit_message(content="Background: **Yes**", view=None)
            self.current_step = self.STEP_CHAR_COUNT
            await self.ask_character_count()
        
        async def bg_no(interaction: discord.Interaction):
            self.data.has_background = False
            await interaction.response.edit_message(content="Background: **No**", view=None)
            self.current_step = self.STEP_CHAR_COUNT
            await self.ask_character_count()
        
        yes_btn = Button(label="Yes, has background", style=discord.ButtonStyle.success)
        yes_btn.callback = bg_yes
        no_btn = Button(label="No background", style=discord.ButtonStyle.secondary)
        no_btn.callback = bg_no
        
        view.add_item(yes_btn)
        view.add_item(no_btn)
        view.add_item(self._create_back_button(row=0))
        
        await self.dm_channel.send(f"{self.step(5, 'Background')}\nDoes this piece have a background?", view=view)

    async def ask_character_count(self):
        """Ask for the number of characters."""
        cap = scoring.character_cap(self.rules, self.current_day) or self.MAX_CHARACTERS
        await self.dm_channel.send(
            f"{self.step(6, 'Characters')}\n"
            "How many characters are in this piece? Count every character.\n"
            f"Reply with a number (at most {min(cap, self.MAX_CHARACTERS)} right now). Next you pick who owns each one.\n"
            "-# Type `back` to go back"
        )

    async def handle_character_count(self, message: discord.Message) -> bool:
        """Handle the character count response."""
        if self.current_step != self.STEP_CHAR_COUNT:
            return False
        if message.author.id != self.submitter.id:
            return False
        
        try:
            count = int(message.content.strip())
            if count <= 0:
                await self.dm_channel.send("Please enter a number greater than 0.")
                return True
            
            if count > self.MAX_CHARACTERS:
                await self.dm_channel.send(f"One piece can have at most {self.MAX_CHARACTERS} characters.")
                return True

            # The server's character cap (default: at most 5 during the first 9 days)
            cap = scoring.character_cap(self.rules, self.current_day)
            if cap is not None and count > cap:
                await self.dm_channel.send(
                    f"Maximum {cap} character{'s' if cap != 1 else ''} allowed during the first "
                    f"{self.rules['character_cap_days']} days of artfight."
                )
                return True
            
            self.character_count = count
            self.current_character = 1
            self.current_step = self.STEP_CHAR_OWNERS
            await self.ask_character_owner()
            return True
        except ValueError:
            await self.dm_channel.send("Please enter a valid number.")
            return True

    def _owner_prompt(self) -> str:
        """The owner picker text: which character, and who was picked so far."""
        lines = [self.step(7, 'Character owners'),
                 f"Character **{self.current_character} of {self.character_count}**: who owns this character? "
                 f"Pick them below, or type their **user ID** (the number, not their name)."]
        if self.data.character_owners:
            picked = []
            for index, owner in enumerate(self.data.character_owners, start=1):
                team = get_user_team(self.artfight_repo, self.guild.id, owner)
                side = 'your team' if team == self.submitter_team else 'enemy'
                picked.append(f"{index}. <@{owner}> ({side})")
            lines.append("Picked so far: " + limits.join(picked, 1500))
        return limits.fit('\n'.join(lines), limits.MESSAGE)

    def _owner_view(self) -> 'FlowStepView | None':
        """
        One view with a dropdown per team (25 members per dropdown, four
        dropdowns) and the Type ID / Go Back buttons; None when the teams
        need more dropdowns than one message holds.
        """
        chunks = []
        for team_name, participants in self._participants_by_team.items():
            for index in range(0, len(participants), 25):
                chunks.append((team_name, participants[index:index + 25], len(participants) > 25))
        if not chunks or len(chunks) > 4:
            return None

        view = self._view()
        teams = self.artfight_repo.get_teams(self.guild.id)
        for row, (team_name, chunk, split) in enumerate(chunks):
            role = self.guild.get_role(teams.get(team_name) or 0)
            team_display = role.name if role else team_name
            side = "your team" if team_name == self.submitter_team else "enemy team"
            span = f" {chunk[0][1][:1].upper()}-{chunk[-1][1][:1].upper()}" if split else ''
            select = Select(
                placeholder=limits.fit(f"{team_display} ({side}){span}", limits.PLACEHOLDER),
                options=[SelectOption(label=limits.option_text(f"⭐ {name}" if user_id == self.submitter.id else name),
                                      value=str(user_id), description=limits.option_text(f"ID: {user_id}"))
                         for user_id, name, _ in chunk],
                row=row
            )
            select.callback = self._owner_selected
            view.add_item(select)

        type_btn = Button(label="📝 Type User ID Instead", style=discord.ButtonStyle.secondary, row=4)
        back_btn = Button(label="⬅️ Go Back", style=discord.ButtonStyle.secondary, row=4)

        async def type_id(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content=f"{self.step(7, 'Character owners')}\nType the **user ID** of character "
                        f"#{self.current_character}'s owner below (the number, not their name).\n"
                        f"{USER_ID_HELP}\n-# Type `back` to go back",
                view=None
            )
            self._owner_message = None
            self.current_step = self.STEP_CHAR_OWNER_INPUT

        async def go_back(interaction: discord.Interaction):
            await interaction.response.edit_message(content="⬅️ Going back...", view=None)
            if self.current_character <= 1:
                self._owner_message = None
            await self.go_back(None)

        type_btn.callback = type_id
        back_btn.callback = go_back
        view.add_item(type_btn)
        view.add_item(back_btn)
        return view

    async def _owner_selected(self, interaction: discord.Interaction):
        """An owner was picked in the one picker message."""
        selected_id = int(interaction.data['values'][0])
        if selected_id != self.submitter.id:
            await self._owner_chosen(interaction, selected_id)
            return

        view = self._view()
        yes_btn = Button(label="Yes, attack myself", style=discord.ButtonStyle.danger)
        no_btn = Button(label="No, pick again", style=discord.ButtonStyle.secondary)

        async def confirm_self(confirm: discord.Interaction):
            await self._owner_chosen(confirm, selected_id)

        async def cancel_self(cancel: discord.Interaction):
            await cancel.response.edit_message(content=self._owner_prompt(), view=self._owner_view())

        yes_btn.callback = confirm_self
        no_btn.callback = cancel_self
        view.add_item(yes_btn)
        view.add_item(no_btn)
        await interaction.response.edit_message(
            content="⚠️ **You picked yourself.** Your own characters count as friendly fire. Is this your character?",
            view=view
        )

    async def _owner_chosen(self, interaction: discord.Interaction, selected_id: int):
        """Store the owner; the same message moves on to the next character or closes with a summary."""
        self.data.character_owners.append(selected_id)
        self.current_character += 1
        if self.current_character <= self.character_count:
            await interaction.response.edit_message(content=self._owner_prompt(), view=self._owner_view())
            return
        summary = [f"{index}. <@{owner}>" for index, owner in enumerate(self.data.character_owners, start=1)]
        await interaction.response.edit_message(
            content=limits.fit(f"✅ **Character owners:** {limits.join(summary, 1800)}", limits.MESSAGE),
            view=None
        )
        self._owner_message = None
        self.current_step = self.STEP_COLLABORATORS
        await self.show_collaborator_question()

    async def ask_character_owner(self):
        """
        Ask who owns the current character. One message is used for all
        characters and edited each time (no flood of messages); when the
        teams are too big for one message, the older one message per team
        picker is used.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        self.current_step = self.STEP_CHAR_OWNERS
        view = self._owner_view()
        if view is None:
            await self._ask_character_owner_multi()
            return
        if self._owner_message is not None:
            try:
                await self._owner_message.edit(content=self._owner_prompt(), view=view)
                return
            except discord.HTTPException:
                self._owner_message = None
        self._owner_message = await self.dm_channel.send(self._owner_prompt(), view=view)

    async def _ask_character_owner_multi(self):
        """
        Ask who owns the current character using multiple messages:
        - One message per team (each with up to 5 dropdowns = 125 members)
        - One message for Type ID button
        
        This allows supporting many more participants than the single-message approach.
        """
        # Track messages we send so we can clean them up after selection
        self._owner_selection_messages: list[discord.Message] = []
        
        # Callback for when an owner is selected from any dropdown
        async def owner_selected(interaction: discord.Interaction):
            selected_id = int(interaction.data['values'][0])
            is_self_attack = selected_id == self.submitter.id
            
            if is_self_attack:
                # Ask for confirmation when attacking yourself
                await interaction.response.edit_message(
                    content="⚠️ **You selected yourself!** Are you sure you want to attack your own character?",
                    view=self._build_self_attack_confirm_view(selected_id)
                )
            else:
                await self._finalize_owner_selection(interaction, selected_id)
        
        # Build self-attack confirmation view
        def _build_self_attack_confirm_view(selected_id: int) -> View:
            confirm_view = self._view()
            
            async def confirm_self(interaction: discord.Interaction):
                await self._finalize_owner_selection(interaction, selected_id)
            
            async def cancel_self(interaction: discord.Interaction):
                await interaction.response.edit_message(
                    content="Selection cancelled. Please select the character owner again.",
                    view=None
                )
                # Clean up old messages and re-ask
                await self._cleanup_owner_messages()
                await self.ask_character_owner()
            
            yes_btn = Button(label="Yes, attack myself", style=discord.ButtonStyle.danger)
            yes_btn.callback = confirm_self
            no_btn = Button(label="No, go back", style=discord.ButtonStyle.secondary)
            no_btn.callback = cancel_self
            confirm_view.add_item(yes_btn)
            confirm_view.add_item(no_btn)
            return confirm_view
        
        self._build_self_attack_confirm_view = _build_self_attack_confirm_view
        
        async def _finalize_owner_selection(interaction: discord.Interaction, selected_id: int):
            """Complete the owner selection and move to next character or step."""
            self.data.character_owners.append(selected_id)
            
            # Get display name for the selected user
            member = self.guild.get_member(selected_id)
            display_name = member.display_name if member else f"User {selected_id}"
            
            await interaction.response.edit_message(
                content=f"Character {self.current_character}: <@{selected_id}> ({display_name})",
                view=None
            )
            
            # Clean up other selection messages, but keep the one we just edited
            await self._cleanup_owner_messages(exclude_message_id=interaction.message.id)
            
            self.current_character += 1
            if self.current_character <= self.character_count:
                await self.ask_character_owner()
            else:
                # After all characters, ask about collaborators
                self.current_step = self.STEP_COLLABORATORS
                await self.show_collaborator_question()
        
        self._finalize_owner_selection = _finalize_owner_selection
        
        # Get team roles for display names
        teams = self.artfight_repo.get_teams(self.guild.id)
        
        # Send header message
        await self.dm_channel.send(
            f"**Character #{self.current_character}**: Who owns this character?\n"
            f"Select from a team below, or type their **user ID** (the number, not their name)."
        )
        
        # Send one message per team with dropdowns
        for team_name, participants in self._participants_by_team.items():
            if not participants:
                continue
            
            view = self._view()
            
            # Get team role for display
            team_role_id = teams.get(team_name)
            team_role = self.guild.get_role(team_role_id) if team_role_id else None
            team_display = team_role.name if team_role else team_name
            
            # Split into chunks of 25 (max per Select), up to 5 dropdowns per message
            chunks = [participants[i:i+25] for i in range(0, len(participants), 25)]
            
            for chunk_idx, chunk in enumerate(chunks[:5]):
                options = []
                for user_id, display_name, _ in chunk:
                    # Mark if this is the submitter
                    label = f"⭐ {display_name}" if user_id == self.submitter.id else display_name
                    options.append(SelectOption(
                        label=label[:100],
                        value=str(user_id),
                        description=f"ID: {user_id}"[:100]
                    ))
                
                if options:
                    # Create range label for dropdown (e.g., "A-M" or "N-Z")
                    first_name = chunk[0][1][:1].upper()
                    last_name = chunk[-1][1][:1].upper()
                    range_label = f"({first_name}-{last_name})" if first_name != last_name else f"({first_name})"
                    
                    select = Select(
                        placeholder=f"Select {range_label}" if len(chunks) > 1 else "Select member",
                        options=options,
                        row=chunk_idx
                    )
                    select.callback = owner_selected
                    view.add_item(select)
            
            # Note if team has more than 125 members
            overflow_note = ""
            if len(participants) > 125:
                overflow_note = f"\n-# (Showing 125 of {len(participants)} members)"
            
            msg = await self.dm_channel.send(
                f"**{team_display}** ({len(participants)} members){overflow_note}",
                view=view
            )
            self._owner_selection_messages.append(msg)
        
        # Send Type ID button message with Go Back option
        type_view = self._view()
        
        async def type_id(interaction: discord.Interaction):
            await interaction.response.edit_message(
                content="Type the user ID below:",
                view=None
            )
            await self._cleanup_owner_messages()
            await self.dm_channel.send(
                f"Please type the **user ID** of character #{self.current_character}'s owner (the number, not their name):\n"
                f"{USER_ID_HELP}\n-# Type `back` to go back"
            )
            self.current_step = self.STEP_CHAR_OWNER_INPUT
        
        async def go_back_char(interaction: discord.Interaction):
            await interaction.response.edit_message(content="⬅️ Going back...", view=None)
            await self._cleanup_owner_messages()
            await self.go_back(None)
        
        type_btn = Button(label="📝 Type User ID Instead", style=discord.ButtonStyle.secondary)
        type_btn.callback = type_id
        back_btn = Button(label="⬅️ Go Back", style=discord.ButtonStyle.secondary)
        back_btn.callback = go_back_char
        type_view.add_item(type_btn)
        type_view.add_item(back_btn)
        
        msg = await self.dm_channel.send(
            "**Can't find them?** Type their **user ID** (the number, not their name) instead:",
            view=type_view
        )
        self._owner_selection_messages.append(msg)
    
    async def _cleanup_owner_messages(self, exclude_message_id: int | None = None):
        """Remove the owner selection messages after a selection is made.
        
        :param exclude_message_id: Message ID to keep (the one showing the selection confirmation)
        """
        for msg in getattr(self, '_owner_selection_messages', []):
            if exclude_message_id and msg.id == exclude_message_id:
                continue  # Keep this one - it shows the selection
            try:
                await msg.delete()
            except (discord.NotFound, discord.Forbidden):
                pass
        self._owner_selection_messages = []

    async def show_confirmation(self):
        """Show the final confirmation with preview."""
        # Check if artfight is still active
        if not await self._check_artfight_active():
            return
        
        # Calculate score
        points_name = self.artfight_repo.get_points_name(self.guild.id)
        calculate_score(self.data, self.artfight_repo, self.current_day, self.is_within_grace_period)
        
        # Get team role for embed color
        teams = self.artfight_repo.get_teams(self.guild.id)
        team_role_id = teams.get(self.submitter_team)
        team_role = self.guild.get_role(team_role_id) if team_role_id else None
        
        # Get prompt text
        prompts = self.artfight_repo.get_prompts(self.guild.id) or {}
        self.data.prompt_text = prompts.get(str(self.data.prompt_day))
        
        # Build preview embed
        preview_embed = build_preview_embed(self.data, points_name, team_role, self.guild)
        
        # Confirmation buttons
        view = self._view()
        
        async def confirm(interaction: discord.Interaction):
            await interaction.response.edit_message(content="Submitting...", embed=preview_embed, view=None)
            await self.finalize_submission(interaction)
        
        async def cancel(interaction: discord.Interaction):
            await interaction.response.edit_message(content="Submission cancelled.", embed=None, view=None)
            self.stop()
        
        async def go_back_confirm(interaction: discord.Interaction):
            await interaction.response.edit_message(content="⬅️ Going back...", embed=None, view=None)
            await self.go_back(None)
        
        confirm_btn = Button(label="SUBMIT", style=discord.ButtonStyle.success)
        confirm_btn.callback = confirm
        cancel_btn = Button(label="CANCEL", style=discord.ButtonStyle.danger)
        cancel_btn.callback = cancel
        back_btn = Button(label="⬅️ Go Back", style=discord.ButtonStyle.secondary)
        back_btn.callback = go_back_confirm
        
        view.add_item(confirm_btn)
        view.add_item(cancel_btn)
        view.add_item(back_btn)
        
        self.current_step = self.STEP_CONFIRM
        await self.dm_channel.send(
            f"{self.step(9, 'Review')}\nCheck everything below. **SUBMIT** posts it, Go Back changes an answer.",
            embed=preview_embed,
            view=view
        )

    async def finalize_submission(self, interaction: discord.Interaction):
        """
        Post the submission, then save it. The post comes first: when
        Discord refuses it nothing is saved and the submitter is told, so
        points never exist without their post. Every artist's entry keeps
        the submission id and where it was posted (the channel message and
        the thread copy), so it can be found and changed later.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        # Final check - artfight must still be active
        if not await self._check_artfight_active():
            return
        
        teams = self.artfight_repo.get_teams(self.guild.id)
        team_role_id = teams.get(self.data.submitter_team)
        team_role = self.guild.get_role(team_role_id) if team_role_id else None
        points_name = self.artfight_repo.get_points_name(self.guild.id)

        # Collab shares follow the server's rule (default: split, remainder to the submitter)
        artists = [self.data.submitter_id] + list(self.data.collaborators)
        artist_shares = scoring.shares(self.data.rules or self.rules, self.data.final_score, len(artists))

        self.data.sid = self.artfight_repo.next_submission_id(self.guild.id)
        submission_embed = build_submission_embed(self.data, team_role, points_name, self.guild)

        # Ping all character owners (victims + friendly fire) outside the embed (mentions in embeds don't notify)
        attacker_ids = set(artists)
        all_targets = list(dict.fromkeys(uid for uid in self.data.character_owners if uid not in attacker_ids))
        ping_content = limits.join([f"<@{uid}>" for uid in all_targets], limits.MESSAGE) if all_targets else None

        try:
            posted = await self.submissions_channel.send(
                content=ping_content, embed=submission_embed,
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False)
            )
        except discord.HTTPException as e:
            await self.dm_channel.send(
                f"Discord refused to post your submission, unfortunatly nothing was saved 💦. Please try again with `/artfight submit`.\nIf your submission will late because of this error contant an admin so they can correct your score.-# {e}"
            )
            self.stop()
            return

        posts = {'channel_id': self.submissions_channel.id, 'message_id': posted.id}
        thread_post = await post_submission_copy(self.artfight_repo, self.guild, self.submissions_channel, posted, submission_embed, self.data)
        if thread_post:
            posts.update(thread_post)

        try:
            for index, artist in enumerate(artists):
                others = [a for a in artists if a != artist]
                self.artfight_repo.add_team_member_submission(
                    guild_id=self.guild.id,
                    team_name=self.data.submitter_team,  # Same team (cross-team collabs not allowed)
                    user_id=artist,
                    submission_url=self.data.image_url,
                    points=artist_shares[index],
                    title=self.data.title,
                    prompt_day=self.data.prompt_day,
                    victims=self.data.victims,
                    collaborators=others
                )
                self.artfight_repo.set_submission_fields(
                    self.guild.id, self.data.submitter_team, artist, self.data.image_url,
                    sid=self.data.sid, posts=posts, submitter=self.data.submitter_id
                )
        except Exception as e:
            await self.dm_channel.send(f"Your submission was posted but could not be saved in the system, please tell an admin (submission #{self.data.sid}): {e}")
            self.stop()
            raise

        await self.dm_channel.send(
            f"✅ **Submission #{self.data.sid} is posted!**\n"
            f"See it here: {posted.jump_url}\n"
            f"Your attack earned your team **{sum(artist_shares)}** {points_name}!"
        )

        if self.on_complete:
            await self.on_complete(self.data)

        self.stop()

    async def advance_step(self, interaction: discord.Interaction):
        """Advance to the next step - placeholder for step-based navigation."""
        pass  # Steps are handled individually now

