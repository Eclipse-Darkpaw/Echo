import discord
import datetime

from repositories import ArtfightRepo

from . import limits, result_messages
from .scoring import percent as result_messages_percent


def build_warning_message(
    artfight_role_id: int | None,
    prompt_datetime: datetime.datetime | None = None,
    is_last_day: bool = False,
    grace_minutes: int = 15,
    grace_multiplier: float = 0.75
) -> str:
    """
    Builds the warning message sent 30 minutes before prompt time.
    Simple text message, no embed. The grace period line follows the
    server's scoring rules and is left out when there is no grace period.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    
    :param artfight_role_id: The artfight role ID to ping (or None)
    :param prompt_datetime: The datetime when the prompt drops (for Discord timestamp)
    :param is_last_day: Whether this is the last day of artfight
    :param grace_minutes: The grace period after the prompt drop, 0 for none
    :param grace_multiplier: What a submission in the grace period earns
    :return: The warning message string
    """
    role_ping = f"<@&{artfight_role_id}>" if artfight_role_id else ""
    
    # Build Discord timestamp
    if prompt_datetime:
        timestamp = int(prompt_datetime.timestamp())
        time_str = f"<t:{timestamp}:R>"  # Relative format like "in 30 minutes"
    else:
        time_str = "in 30 minutes"
    
    if is_last_day:
        return f"{role_ping} **TIME IS ALMOST UP!** Submissions close {time_str}!\nThis is your last chance, you **CANNOT** submit after the score is announced today. "
    else:
        grace = f"\n-# There is a {grace_minutes}min grace period with {result_messages_percent(grace_multiplier)} points" if grace_minutes else ""
        return f"{role_ping} **Just 30 more minutes!!**\nNext prompt {time_str}{grace}"


def build_scores_messages(
    artfight_repo: ArtfightRepo,
    guild_id: int,
    artfight_role_id: int | None
) -> list[str]:
    """
    The standings as messages of at most 2000 characters each (one for
    any normal number of teams).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0

    :param artfight_repo: The artfight repository
    :param guild_id: The guild ID
    :param artfight_role_id: The artfight role ID to ping (or None)
    :return: The messages to send, in order
    """
    templates = result_messages.merged_templates(artfight_repo.get_message_templates(guild_id))
    text = result_messages.render_standings(
        result_messages.ranked_teams(artfight_repo, guild_id),
        artfight_repo.get_points_name(guild_id),
        artfight_role_id,
        templates,
        result_messages.year_of(artfight_repo, guild_id)
    )
    return result_messages.pack_messages([text]) or ['No teams configured!']


def build_scores_message(
    artfight_repo: ArtfightRepo,
    guild_id: int,
    artfight_role_id: int | None
) -> str:
    """
    Builds the standings message sent 5 minutes before prompt time, from
    the server's standings templates (the defaults reproduce the classic
    "Team Scores" list).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0

    :param artfight_repo: The artfight repository
    :param guild_id: The guild ID
    :param artfight_role_id: The artfight role ID to ping (or None)
    :return: The first scores message (see build_scores_messages for all of them)
    """
    return build_scores_messages(artfight_repo, guild_id, artfight_role_id)[0]


def build_yap_with_ping(
    yap_message: str | None,
    artfight_role_id: int | None,
    artfight_day: int
) -> str:
    """
    Builds the yap message with the artfight role ping.
    
    :param yap_message: The custom yap message (or None)
    :param artfight_role_id: The artfight role ID to ping (or None)
    :param artfight_day: The current day of artfight
    :return: The yap message with ping
    """
    role_ping = f"<@&{artfight_role_id}>" if artfight_role_id else ""
    
    if yap_message:
        # the panel keeps yaps short enough next to the ping, older data may not be
        return result_messages.fit(f"{role_ping}\n{yap_message}", result_messages.MESSAGE_LIMIT)
    else:
        return f"{role_ping}\nIt's day {artfight_day} of Artfight!\nSome skibidi cheese car didn't write a message, or something...\nMaybe he fell in the hole-"


def build_prompt_embed(
    prompt: str | None,
    artfight_day: int,
    artfight_role: 'discord.Role | None' = None
) -> discord.Embed:
    """
    Builds a clean embed showing just the daily prompt.
    No ping - this is for easy reference.
    
    :param prompt: The prompt for the day (or None)
    :param artfight_day: The current day of artfight
    :param artfight_role: The artfight role (for embed color)
    :return: The prompt embed
    """
    embed_color = artfight_role.color if artfight_role else discord.Color.purple()
    
    embed = discord.Embed(
        title=f"Prompt {artfight_day}",
        color=embed_color
    )
    
    if prompt:
        embed.description = result_messages.fit(prompt, result_messages.EMBED_DESCRIPTION_LIMIT)
    else:
        embed.description = "*No prompt set for today*"
    
    return limits.embed(embed)


def build_final_scores_message(
    artfight_repo: ArtfightRepo,
    guild_id: int,
    artfight_role_id: int | None,
    artfight_role_color: 'discord.Color | None' = None
) -> tuple[str, discord.Embed]:
    """
    Builds the final scores message sent at the end of artfight from the
    server's final scores templates. Embed limits are enforced so an edited
    template can never make the send fail.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0

    :param artfight_repo: The artfight repository
    :param guild_id: The guild ID
    :param artfight_role_id: The artfight role ID to ping (or None)
    :param artfight_role_color: The artfight role color (or None for gold)
    :return: A tuple of (message content, possibly empty, final scores embed)
    """
    templates = result_messages.merged_templates(artfight_repo.get_message_templates(guild_id))
    parts = result_messages.render_final(
        result_messages.ranked_teams(artfight_repo, guild_id),
        artfight_repo.get_points_name(guild_id),
        artfight_role_id,
        templates,
        result_messages.year_of(artfight_repo, guild_id)
    )
    title = result_messages.fit(parts['title'], result_messages.EMBED_TITLE_LIMIT) or None
    description = result_messages.fit(parts['description'], result_messages.EMBED_DESCRIPTION_LIMIT)
    if not title and not description:
        description = 'Submissions are now closed!'
    embed = discord.Embed(
        title=title,
        description=description or None,
        color=artfight_role_color or discord.Color.gold()
    )
    return result_messages.fit(parts['content'], result_messages.MESSAGE_LIMIT), limits.embed(embed)


def build_fancy_leaderboard_embed(
    artfight_repo: ArtfightRepo,
    guild: 'discord.Guild',
    guild_id: int,
    artfight_role: 'discord.Role | None' = None
) -> list[str]:
    """
    Builds the Hall of Fame messages from the server's hall of fame
    templates (the defaults reproduce the classic hall of fame). Plain
    text messages with markdown, each at most 2000 characters.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0

    :param artfight_repo: The artfight repository
    :param guild: The Discord guild (for member lookups)
    :param guild_id: The guild ID
    :param artfight_role: The artfight role (unused, kept for compatibility)
    :return: List of Hall of Fame message strings
    """
    def display_name(member_id: int) -> str:
        member = guild.get_member(member_id)
        return member.display_name if member else f"Unknown ({member_id})"

    templates = result_messages.merged_templates(artfight_repo.get_message_templates(guild_id))
    return result_messages.render_hall_of_fame(
        result_messages.collect_hall_of_fame(artfight_repo, guild_id),
        templates,
        display_name,
        artfight_repo.get_points_name(guild_id)
    )
