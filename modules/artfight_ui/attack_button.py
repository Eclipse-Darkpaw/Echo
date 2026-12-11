"""
The Attack! button under every prompt: starts a submission for that
prompt's day, the same as /artfight submit with that day picked. The
custom id carries the artfight's start date and the day, so the button
keeps working after a restart, an older prompt's button submits for its
own day (late, like the command does), and a button left over from an
earlier artfight is refused instead of submitting for today's run.

Last docstring edit: -FoxyHunter V5.2.1
Last method edit: -FoxyHunter V5.2.1
"""
import datetime
import discord

from discord.ui import View

from . import limits

ATTACK_LABEL = 'Attack!'


class AttackButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r'artfight:attack:(?P<start>\d{4}-\d{2}-\d{2}):(?P<day>\d+)'):
    """
    The green Attack! button of a prompt.

    Last docstring edit: -FoxyHunter V5.2.1
    Last method edit: -FoxyHunter V5.2.1
    """
    def __init__(self, start: datetime.date, day: int):
        super().__init__(discord.ui.Button(
            label=ATTACK_LABEL, style=discord.ButtonStyle.success,
            custom_id=f'artfight:attack:{start.isoformat()}:{day}'
        ))
        self.start = start
        self.day = day

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(datetime.date.fromisoformat(match['start']), int(match['day']))

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog('artfight')
        if cog is None or interaction.guild is None:
            await interaction.response.send_message("The bot is still starting, please try again in a moment.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        async def respond(text: str, view: View | None = None):
            extra = {'view': view} if view is not None else {}
            await interaction.followup.send(limits.content(text), ephemeral=True, **extra)

        await cog.start_submission(interaction.guild, interaction.user, self.day, respond, run_start=self.start)


def build_attack_view(start: datetime.date, day: int) -> View:
    """The view under a prompt: one Attack! button for that day."""
    view = View(timeout=None)
    view.add_item(AttackButton(start, day))
    return view


def is_prompt_without_button(message: discord.Message) -> int | None:
    """
    The day of a prompt message the bot posted before prompts had the
    Attack! button, None for any other message.

    Last docstring edit: -FoxyHunter V5.2.1
    Last method edit: -FoxyHunter V5.2.1
    :param message: A message in the prompts channel
    :return: The prompt day, or None
    """
    if message.components or not message.embeds:
        return None
    title = message.embeds[0].title or ''
    if not title.startswith('Prompt '):
        return None
    day = title.removeprefix('Prompt ').strip()
    return int(day) if day.isascii() and day.isdigit() else None
