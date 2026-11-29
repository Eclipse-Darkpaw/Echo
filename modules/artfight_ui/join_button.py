"""
The join message: an embed with buttons that changes with the artfight.

    before   until the first prompt drops: one "Join <team>" button per
             team plus "Surprise me!" (Echo picks the team)
    started  from the first prompt: one "Join a random team" button
             (Echo puts the member on the smallest team)
    closed   from the prompt of the closing day (optional): joining is over
    ended    from the final results: the artfight is over

The texts and the closing day are set on the web panel. The buttons are
DynamicItems (their custom id carries the action and the team), so they
keep working after a restart without registering every message. The
cog edits the message at every phase change. /artfight join and the
buttons share one join function.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import discord
import datetime

from discord.ui import View, Button
from random import randint
from repositories import ArtfightRepo

from . import limits

PHASES = ('before', 'started', 'closed', 'ended')

DEFAULT_JOIN_TEXTS = {
    'before': ("**Join the artfight!**\n"
               "Press the button of the team you want to fight for, or press **Surprise me!** and the bot picks a team for you.\n"),
    'started': "**Artfight has started!**\nPress the button below to join a random team.",
    'closed': "**You can no longer join a team.**\nJoining closed on day {{close_day}}.",
    'ended': "**Artfight has ended!** Thank you for participating! ✨",
}

PHASE_COLORS = {
    'before': discord.Color.green(),
    'started': discord.Color.blue(),
    'closed': discord.Color.light_grey(),
    'ended': discord.Color.greyple(),
}

# --- phases ---

def phase_moments(repo: ArtfightRepo, guild_id: int) -> dict | None:
    """
    When the join message changes: the first prompt drop, the closing
    moment (the prompt of the closing day) and the final results.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :return: {'start', 'close', 'end'} UTC datetimes (close may be None), None when unscheduled
    """
    start, end = repo.get_start_date(guild_id), repo.get_end_date(guild_id)
    if start is None or end is None:
        return None
    prompt_time = repo.get_next_prompt_hour(guild_id) or datetime.time(0, 0)
    utc = datetime.timezone.utc
    first_drop = datetime.datetime.combine(start, prompt_time, tzinfo=utc)
    close_day = repo.get_join_settings(guild_id)['close_day']
    close = first_drop + datetime.timedelta(days=close_day - 1) if close_day and close_day > 1 else None
    return {'start': first_drop, 'close': close, 'end': datetime.datetime.combine(end, prompt_time, tzinfo=utc)}

def join_phase(repo: ArtfightRepo, guild_id: int, now: datetime.datetime | None = None) -> str | None:
    """
    The join message's phase right now.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild_id: The guild
    :param now: The moment, now by default
    :return: 'before', 'started', 'closed', 'ended', or None when unscheduled
    """
    moments = phase_moments(repo, guild_id)
    if moments is None:
        return None
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if now >= moments['end']:
        return 'ended'
    if now < moments['start']:
        return 'before'
    if moments['close'] is not None and now >= moments['close']:
        return 'closed'
    return 'started'

def phase_text(repo: ArtfightRepo, guild_id: int, phase: str) -> str:
    """The join message text of a phase, from the web panel or the default."""
    settings = repo.get_join_settings(guild_id)
    text = settings['texts'].get(phase) or DEFAULT_JOIN_TEXTS[phase]
    return text.replace('{{close_day}}', str(settings['close_day'] or ''))

def build_join_embed(custom_message: str, artfight_over: bool = False, phase: str | None = None) -> discord.Embed:
    """
    The join message embed.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param custom_message: The text
    :param artfight_over: Old style call: the ended look
    :param phase: The phase, for the color
    :return: The embed
    """
    phase = phase or ('ended' if artfight_over else 'before')
    embed = discord.Embed(description=custom_message or 'Join the artfight!', color=PHASE_COLORS.get(phase, discord.Color.green()))
    if artfight_over and phase == 'ended' and custom_message and 'ended' not in custom_message.lower():
        embed.add_field(name=limits.EMPTY, value="**Artfight has ended!** Thank you for participating! 🎉", inline=False)
    return limits.embed(embed)

# --- joining ---

def pick_team(repo: ArtfightRepo, guild: discord.Guild) -> tuple[str, discord.Role] | None:
    """
    The team for a member Echo places: the smallest team, then the one
    with the fewest points, then a random one of those tied.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The guild
    :return: (team name, team role), None when no team role exists
    """
    candidates = []
    for team_name, role_id in (repo.get_teams(guild.id) or {}).items():
        role = guild.get_role(role_id)
        if role is None:
            continue
        candidates.append({
            'name': team_name, 'role': role,
            'members': len(repo.get_team_members(guild.id, team_name) or {}),
            'score': repo.get_team_score(guild.id, team_name) or 0,
        })
    if not candidates:
        return None
    fewest = min(team['members'] for team in candidates)
    candidates = [team for team in candidates if team['members'] == fewest]
    lowest = min(team['score'] for team in candidates)
    candidates = [team for team in candidates if team['score'] == lowest]
    chosen = candidates[randint(0, len(candidates) - 1)]
    return chosen['name'], chosen['role']

def registered_team(repo: ArtfightRepo, guild_id: int, user_id: int) -> str | None:
    for team_name in (repo.get_teams(guild_id) or {}):
        if repo.get_team_member(guild_id, team_name, user_id) is not None:
            return team_name
    return None

async def join_member(repo: ArtfightRepo, guild: discord.Guild, member: discord.Member, team_name: str | None = None) -> tuple[bool, str]:
    """
    Put a member on a team: the given one, or the one Echo picks. Saves
    first, then gives the team and artfight roles; when Discord refuses
    the roles the registration is undone.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The guild
    :param member: The joining member
    :param team_name: The chosen team, None to let Echo pick
    :return: (joined, message for the member)
    """
    teams = repo.get_teams(guild.id) or {}
    if team_name is None:
        picked = pick_team(repo, guild)
        if picked is None:
            return False, "Could not find any of the team roles. Please contact a moderator."
        team_name, role = picked
    else:
        role = guild.get_role(teams.get(team_name) or 0)
        if team_name not in teams or role is None:
            return False, "That team does not exist anymore."

    artfight_role_id = repo.get_artfight_role(guild.id)
    artfight_role = guild.get_role(artfight_role_id) if artfight_role_id else None
    try:
        repo.add_team_member(guild.id, team_name, member.id)
    except Exception as e:
        return False, f"Failed to register you: {e}"

    try:
        await member.add_roles(*[r for r in (role, artfight_role) if r is not None], reason='Joined the artfight')
    except (discord.Forbidden, discord.HTTPException) as e:
        try:
            repo.remove_team_member(guild.id, team_name, member.id)
        except Exception:
            pass
        reason = "I don't have permission to give out the team roles." if isinstance(e, discord.Forbidden) else f"Failed to give you the roles: {e}"
        return False, f"{reason}"
    return True, f"Welcome to the fight! You joined **{role.name}**!"

async def fix_roles(repo: ArtfightRepo, guild: discord.Guild, member: discord.Member, team_name: str) -> str:
    """An already registered member: quietly give back missing roles, the data is the source of truth."""
    role = guild.get_role((repo.get_teams(guild.id) or {}).get(team_name) or 0)
    artfight_role_id = repo.get_artfight_role(guild.id)
    artfight_role = guild.get_role(artfight_role_id) if artfight_role_id else None
    missing = [r for r in (role, artfight_role) if r is not None and r not in member.roles]
    if missing:
        try:
            await member.add_roles(*missing, reason='Artfight roles restored')
        except (discord.Forbidden, discord.HTTPException):
            pass
    return f"You're already on **{role.name if role else team_name}**!"

async def handle_join(interaction: discord.Interaction, action: str, team_name: str = '') -> None:
    """
    A join button was pressed: check the phase at the moment of the click,
    then join (or explain why not). Replies are only visible to the member.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param interaction: The button press
    :param action: 'team', 'surprise' or 'random'
    :param team_name: The team for 'team'
    :return: None
    """
    cog = interaction.client.get_cog('artfight')
    repo = getattr(cog, 'artfight_repo', None)
    if repo is None:
        await interaction.response.send_message("The bot is still starting, please try again in a moment.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild
    phase = join_phase(repo, guild.id)

    async def reply(text: str):
        await interaction.followup.send(limits.content(text), ephemeral=True)

    if phase is None:
        await reply("Artfight is not scheduled in this server.")
        return
    if phase in ('closed', 'ended'):
        await reply("Joining is closed, you can no longer join a team." if phase == 'closed' else "Artfight has ended, joining is no longer possible.")
        if cog is not None:
            await cog.update_join_message(guild)
        return
    if not repo.get_teams(guild.id):
        await reply("No teams are configured for this artfight.")
        return

    current = registered_team(repo, guild.id, interaction.user.id)
    if current is not None:
        await reply(await fix_roles(repo, guild, interaction.user, current))
        return

    if action == 'team' and phase != 'before':
        await reply("The artfight has started, so teams can no longer be picked. If available choose the random option instead.")
        if cog is not None:
            await cog.update_join_message(guild)
        return

    joined, text = await join_member(repo, guild, interaction.user, team_name if action == 'team' else None)
    if joined and action == 'surprise':
        text += " Surprise!"
    await reply(text)

class JoinButton(discord.ui.DynamicItem[discord.ui.Button], template=r'artfight:join:(?P<action>team|surprise|random):(?P<team>.*)'):
    """
    A join message button. The custom id carries what it does, so it works
    on every join message and after restarts.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, action: str, team: str = '', label: str = 'Join', style: discord.ButtonStyle = discord.ButtonStyle.primary):
        super().__init__(discord.ui.Button(
            label=limits.label(label), style=style,
            custom_id=f'artfight:join:{action}:{team}'[:limits.CUSTOM_ID]
        ))
        self.action = action
        self.team = team

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match['action'], match['team'])

    async def callback(self, interaction: discord.Interaction):
        await handle_join(interaction, self.action, self.team)

def build_join_view(repo: ArtfightRepo, guild: discord.Guild, phase: str | None) -> View:
    """
    The buttons of a phase: team buttons and Surprise me! before the start
    (24 teams at most, Discord holds 25 buttons), one random team button
    after it, a disabled button once joining is over.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param repo: The artfight repository
    :param guild: The guild
    :param phase: The join phase
    :return: The view
    """
    view = View(timeout=None)
    if phase == 'before':
        for team_name, role_id in list((repo.get_teams(guild.id) or {}).items())[:limits.VIEW_ITEMS - 1]:
            role = guild.get_role(role_id)
            view.add_item(JoinButton('team', team_name, f'Join {role.name if role else team_name}'))
        view.add_item(JoinButton('surprise', '', 'Surprise me!', discord.ButtonStyle.success))
    elif phase == 'started':
        view.add_item(JoinButton('random', '', 'Join a random team', discord.ButtonStyle.success))
    else:
        label = 'Joining closed' if phase == 'closed' else 'Artfight has ended'
        view.add_item(Button(label=label, style=discord.ButtonStyle.secondary, disabled=True, custom_id=f'artfight:closed:{phase}'))
    return view

def build_join_message(repo: ArtfightRepo, guild: discord.Guild, phase: str | None = None) -> tuple[discord.Embed, View, str]:
    """The join message for the current (or given) phase: (embed, view, phase)."""
    phase = phase or join_phase(repo, guild.id) or 'before'
    return build_join_embed(phase_text(repo, guild.id, phase), phase=phase), build_join_view(repo, guild, phase), phase

# --- the views of older join messages (one "Join Artfight!" button) ---

class TeamChoiceView(View):
    """
    Ephemeral team picker of the older join message, before the start.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, artfight_repo: ArtfightRepo, guild: discord.Guild, user_id: int, message: discord.Message = None):
        super().__init__(timeout=300)
        self.artfight_repo = artfight_repo
        self.guild = guild
        self.user_id = user_id
        self.message = message
        for team_name, role_id in list((artfight_repo.get_teams(guild.id) or {}).items())[:limits.VIEW_ITEMS]:
            role = guild.get_role(role_id)
            if role:
                button = Button(label=limits.label(role.name), style=discord.ButtonStyle.primary,
                                custom_id=f"team_choice_{team_name}"[:limits.CUSTOM_ID])
                button.callback = self._make_callback(team_name)
                self.add_item(button)

    def _make_callback(self, team_name: str):
        async def callback(interaction: discord.Interaction):
            await interaction.response.defer()
            if registered_team(self.artfight_repo, self.guild.id, self.user_id) is not None:
                await interaction.edit_original_response(content="You have already joined a team!", view=None)
                return
            joined, text = await join_member(self.artfight_repo, self.guild, interaction.user, team_name)
            await interaction.edit_original_response(content=text, view=None)
        return callback

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content="Team selection timed out. Press the join button again.", view=None)
            except (discord.NotFound, discord.HTTPException):
                pass

class JoinArtfightView(View):
    """
    The persistent view of older join messages (custom id artfight_join_button).
    Still answers clicks; the cog swaps it for the new buttons at the next
    phase change.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, artfight_repo: ArtfightRepo = None):
        super().__init__(timeout=None)
        self.artfight_repo = artfight_repo

    def set_repo(self, artfight_repo: ArtfightRepo):
        self.artfight_repo = artfight_repo

    @discord.ui.button(label="Join Artfight!", style=discord.ButtonStyle.success, custom_id="artfight_join_button")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.artfight_repo is not None and join_phase(self.artfight_repo, interaction.guild.id) == 'before' \
                and registered_team(self.artfight_repo, interaction.guild.id, interaction.user.id) is None:
            view = TeamChoiceView(self.artfight_repo, interaction.guild, interaction.user.id)
            await interaction.response.send_message(
                "**Choose a team!**\nSelect the team you want to fight for:\n-# You have 5 minutes to decide.",
                view=view, ephemeral=True
            )
            try:
                view.message = await interaction.original_response()
            except discord.HTTPException:
                pass
            return
        await handle_join(interaction, 'random')

class JoinArtfightDisabledView(View):
    """A disabled button, for an artfight that is over."""
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(Button(label="Artfight has ended", style=discord.ButtonStyle.secondary, disabled=True,
                             custom_id="artfight_join_disabled"))

async def update_join_message_for_end(artfight_repo: ArtfightRepo, guild: discord.Guild, custom_message: str = None) -> bool:
    """
    Kept for older callers: show the ended phase on the join message.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :return: True if the message was updated
    """
    join_message_data = artfight_repo.get_join_message(guild.id)
    if join_message_data is None:
        return False
    channel = guild.get_channel(join_message_data[0])
    if channel is None:
        artfight_repo.clear_join_message(guild.id)
        return False
    try:
        message = await channel.fetch_message(join_message_data[1])
    except discord.NotFound:
        artfight_repo.clear_join_message(guild.id)
        return False
    except (discord.Forbidden, discord.HTTPException):
        return False
    embed, view, phase = build_join_message(artfight_repo, guild, 'ended')
    try:
        await message.edit(embed=embed, view=view)
        artfight_repo.set_join_settings(guild.id, phase=phase)
        return True
    except discord.HTTPException:
        return False
