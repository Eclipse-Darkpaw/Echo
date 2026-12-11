import asyncio
import discord
import datetime
import json
import time

from dataclasses import dataclass
from discord import app_commands
from modules.artfight_ui import (
    AttackButton,
    build_attack_view,
    build_fancy_leaderboard_embed,
    build_final_scores_message,
    build_join_message,
    build_prompt_embed,
    build_scores_messages,
    build_submission_embed,
    build_unregistered_members_embed,
    build_warning_message,
    build_yap_with_ping,
    FOOTER_SEPARATOR,
    footer_with_score,
    get_user_team,
    is_prompt_without_button,
    join_member,
    join_phase,
    JoinArtfightView,
    JoinButton,
    limits,
    registered_team,
    scoring,
    SubmissionFlowView,
    UnregisteredMembersView,
    update_join_message_for_end
)
from base_bot import EchoBot
from discord.ext import commands, tasks
from discord.ui import Button, View
from random import randint
from repositories import ArtfightRepo
from typing import Optional
from util import get_current_artfight_day


class WebActions:
    """
    What the web panel may ask the bot to do on Discord. The panel runs in
    its own thread, so every action is handed to the bot's event loop and
    returns a concurrent future the web route awaits.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, cog: 'Artfight'):
        self.cog = cog

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.cog.bot.loop)

    def post_join_message(self, guild_id: int, channel_id: int):
        return self._run(self.cog.post_join_message(guild_id, channel_id))

    def rename_team(self, guild_id: int, old_name: str, new_name: str):
        return self._run(self.cog.rename_team(guild_id, old_name, new_name))

    def submitting(self, guild_id: int) -> dict[str, int]:
        """How many members of each team are submitting right now (read directly, for page renders)."""
        counts: dict[str, int] = {}
        for _user_id, team_name in list(dict(self.cog._submitting.get(guild_id, {})).values()):
            counts[team_name] = counts.get(team_name, 0) + 1
        return counts

    def remove_roles(self, guild_id: int, user_ids: list[int], team_role_id: int | None):
        return self._run(self.cog.remove_artfight_roles(guild_id, user_ids, team_role_id))

    def update_submission(self, guild_id: int, sid: int):
        return self._run(self.cog.update_submission_posts(guild_id, sid))

    def delete_submission(self, guild_id: int, posts: list[dict]):
        return self._run(self.cog.delete_submission_posts(guild_id, posts))

    def refresh_images(self, urls: list[str]):
        return self._run(self.cog.refresh_image_urls(urls))


@dataclass
class ScheduledTimes:
    """Cached scheduled times for a guild's artfight."""
    warning_time: datetime.time   # 30 min before prompt
    scores_time: datetime.time    # 5 min before prompt
    prompt_time: datetime.time    # The prompt time


class Artfight(commands.GroupCog, name="artfight"):

    def __init__(self, bot: EchoBot):
        self.bot = bot
        self.artfight_repo = ArtfightRepo()
        
        # Persistent view for join button
        self._join_view = JoinArtfightView(self.artfight_repo)

        # guilds with active/upcoming artfight
        self._active_guilds: set[int] = set()
        
        # Cached scheduled times per guild
        self._scheduled_times: dict[int, ScheduledTimes] = {}
        
        # Member sync tracking
        self._initial_sync_done: dict[int, bool] = {}                # guild_id: whether initial sync on day 1 is done
        self._post_buffer_sync_done: dict[int, bool] = {}            # guild_id: whether 5-min buffer sync is done
        self._artfight_start_time: dict[int, datetime.datetime] = {} # guild_id: when artfight prompt was first sent
        self._minute_counter: dict[int, int] = {}                    # guild_id: minutes since last hourly check
        
        # Track if artfight end was already handled for each guild
        self._artfight_end_handled: dict[int, bool] = {}

        # Submissions in progress: guild_id: {flow key: (user_id, team name)}
        self._submitting: dict[int, dict[object, tuple[int, str]]] = {}
        # The open submission flow of a member: (guild_id, user_id): (flow key, flow)
        self._open_flows: dict[tuple[int, int], tuple[object, SubmissionFlowView]] = {}
        # Guilds whose earlier prompts got their Attack! button this run
        self._attack_buttons_added: set[int] = set()

        # Web admin panel (started in cog_load when configured)
        self._web_admin = None

        self.bot.logger.info(f'✔ Artfight cog loaded')

    def _calculate_scheduled_times(self, guild_id: int) -> ScheduledTimes | None:
        """
        Calculate the warning, scores, and prompt times for a guild.
        Returns None if prompt time is not configured.
        """
        prompt_time = self.artfight_repo.get_next_prompt_hour(guild_id)
        if prompt_time is None:
            return None

        # datetime objects to do time maths
        # Using a dummy date, only care about the time part of it tho
        dummy_date = datetime.date(2000, 1, 1)
        prompt_dt = datetime.datetime.combine(dummy_date, prompt_time)
        
        warning_dt = prompt_dt - datetime.timedelta(minutes=30)
        scores_dt = prompt_dt - datetime.timedelta(minutes=5)
        
        return ScheduledTimes(
            warning_time=warning_dt.time(),
            scores_time=scores_dt.time(),
            prompt_time=prompt_time
        )

    def _update_scheduled_times_for_guild(self, guild_id: int):
        times = self._calculate_scheduled_times(guild_id)
        if times:
            self._scheduled_times[guild_id] = times
            self.bot.logger.debug(f'Updated scheduled times for guild {guild_id}: warning={times.warning_time}, scores={times.scores_time}, prompt={times.prompt_time}')
        elif guild_id in self._scheduled_times:
            del self._scheduled_times[guild_id]

    async def cog_load(self):
        """Called when the cog is loaded. Starts the daily artfight check task and registers persistent views."""
        # Register persistent join buttons view
        self.bot.add_view(self._join_view)
        self.bot.add_dynamic_items(JoinButton, AttackButton)
        self.daily_artfight_check.start()
        self._start_web_admin()

    async def cog_unload(self):
        """Called when the cog is unloaded. Stops all tasks."""
        self.daily_artfight_check.cancel()
        if self.prompt_minute_check.is_running():
            self.prompt_minute_check.cancel()
        if self._web_admin is not None:
            self._web_admin.stop()
            self._web_admin = None

    def _start_web_admin(self):
        """
        Start the web admin panel and register the artfight plugin.
        Imports stay lazy so bots without the web dependencies keep running,
        and a disabled or failing panel never blocks the cog.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :return: None
        """
        try:
            from modules.web_admin import WebAdminServer, WebAdminSettings
            from modules.artfight_web import build_artfight_plugin
        except ImportError as e:
            self.bot.logger.warning(f'Web admin dependencies unavailable, panel not started: {e}')
            return

        try:
            settings = WebAdminSettings.load(self.bot.config.is_test_bot)
            if not settings.enabled:
                self.bot.logger.info(f'Web admin panel disabled: {settings.disabled_reason}')
                return

            def notify_config_changed(guild_id: int):
                """Wake the cog's scheduler after a web side configuration change."""
                asyncio.run_coroutine_threadsafe(
                    self.on_artfight_configuration_changed(guild_id),
                    self.bot.loop
                )

            self._web_admin = WebAdminServer(self.bot, settings)
            self._web_admin.register(build_artfight_plugin(self.artfight_repo, notify_config_changed, WebActions(self)))
            self._web_admin.start()
        except Exception as e:
            self._web_admin = None
            self.bot.logger.error(f'Failed to start the web admin panel, artfight continues without it: {e}')

    @tasks.loop(hours=24)
    async def daily_artfight_check(self):
        """
        Runs once every 24 hours to check if any artfight is active or starting within 24h.
        If so, ensures the minute-check loop is running.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        """
        await self._evaluate_artfight_activity()

    @daily_artfight_check.before_loop
    async def before_daily_artfight_check(self):
        """Wait until the bot is ready before starting the task."""
        await self.bot.wait_until_ready()
        await self._evaluate_artfight_activity()

    async def _evaluate_artfight_activity(self):
        """
        Evaluates all guilds to determine if any artfight is active or starting within 24 hours.
        Starts or stops the minute-check loop accordingly.
        This method can be called externally when configuration changes.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        """
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        current_date_utc = now_utc.date()
        tomorrow_utc = current_date_utc + datetime.timedelta(days=1)

        self._active_guilds.clear()

        for guild in self.bot.guilds:
            try:
                if self._is_artfight_active_or_imminent(guild.id, current_date_utc, tomorrow_utc):
                    self._active_guilds.add(guild.id)
            except Exception as e:
                self.bot.logger.error(f'Error evaluating artfight activity for guild {guild.id}: {e}')

        for guild_id in self._active_guilds:
            self._update_scheduled_times_for_guild(guild_id)

        if self._active_guilds:
            if not self.prompt_minute_check.is_running():
                self.prompt_minute_check.start()
                self.bot.logger.info(f'Started prompt minute check for {len(self._active_guilds)} guild(s)')
        else:
            if self.prompt_minute_check.is_running():
                self.prompt_minute_check.cancel()
                self.bot.logger.info('Stopped prompt minute check - no active artfights')

    def _is_artfight_active_or_imminent(
        self,
        guild_id: int,
        current_date: datetime.date,
        tomorrow: datetime.date
    ) -> bool:
        """
        Checks if an artfight is currently active or will start within the next 24 hours.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild_id: The guild ID to check
        :param current_date: Current UTC date
        :param tomorrow: Tomorrow's UTC date
        :return: True if artfight is active or starting within 24h
        """
        start_date = self.artfight_repo.get_start_date(guild_id)
        end_date = self.artfight_repo.get_end_date(guild_id)

        if start_date is None or end_date is None:
            return False

        # Active: current date is within the artfight period
        if start_date <= current_date <= end_date:
            return True

        # Imminent: artfight starts today or tomorrow (within 24h window)
        if current_date <= start_date <= tomorrow:
            return True

        return False

    async def on_artfight_configuration_changed(self, guild_id: int):
        """
        Should be called when artfight configuration is changed for a guild.
        Re-evaluates whether the minute loop should be running and updates scheduled times.
        
        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        
        :param guild_id: The guild whose configuration changed
        """
        self.bot.logger.debug(f'Artfight configuration changed for guild {guild_id}, re-evaluating activity')
        start_date = self.artfight_repo.get_start_date(guild_id)
        today = datetime.datetime.now(datetime.timezone.utc).date()
        self._artfight_end_handled.pop(guild_id, None)
        if start_date is None or start_date >= today:
            # a run that has not started yet: day 1 syncs members again
            for state in (self._initial_sync_done, self._post_buffer_sync_done, self._artfight_start_time, self._minute_counter):
                state.pop(guild_id, None)
        self._update_scheduled_times_for_guild(guild_id)
        await self._evaluate_artfight_activity()

    async def remove_artfight_roles(self, guild_id: int, user_ids: list[int], team_role_id: int | None) -> dict:
        """
        Take the team role and the artfight role from members who are no
        longer in the artfight (removed on the web panel, alone or with
        their team).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param guild_id: The guild
        :param user_ids: The members
        :param team_role_id: Their team's role
        :return: {'removed', 'failed', 'missing'} member counts
        """
        guild = self.bot.get_guild(guild_id)
        result = {'removed': 0, 'failed': 0, 'missing': 0}
        if guild is None:
            result['failed'] = len(user_ids)
            return result
        artfight_role_id = self.artfight_repo.get_artfight_role(guild_id)
        roles = [role for role in (guild.get_role(team_role_id) if team_role_id else None,
                                   guild.get_role(artfight_role_id) if artfight_role_id else None) if role is not None]
        for user_id in user_ids:
            member = guild.get_member(int(user_id))
            if member is None:
                result['missing'] += 1
                continue
            held = [role for role in roles if role in member.roles]
            if not held:
                continue
            try:
                await member.remove_roles(*held, reason='Removed from artfight on the web panel')
                result['removed'] += 1
            except discord.HTTPException as e:
                result['failed'] += 1
                self.bot.logger.warning(f'Could not remove artfight roles from {user_id} in guild {guild_id}: {e}')
        return result

    async def update_submission_posts(self, guild_id: int, sid: int) -> dict:
        """
        Show a submission's points as they are now on its post and its
        thread copy (after a change on the web panel).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param guild_id: The guild
        :param sid: The submission id
        :return: {'edited', 'failed'} counts
        """
        guild = self.bot.get_guild(guild_id)
        entries = [entry for _, _, _, entry in self.artfight_repo.iter_submission_entries(guild_id) if entry.get('sid') == sid]
        result = {'edited': 0, 'failed': 0}
        if guild is None or not entries:
            return result
        total = sum(int(entry.get('points', 0) or 0) for entry in entries)
        posts = entries[0].get('posts') or {}
        points_name = self.artfight_repo.get_points_name(guild_id)
        targets = [(posts.get('channel_id'), posts.get('message_id')), (posts.get('thread_id'), posts.get('thread_message_id'))]
        for channel_id, message_id in targets:
            if not channel_id or not message_id:
                continue
            channel = guild.get_channel_or_thread(channel_id)
            try:
                if channel is None:
                    channel = await guild.fetch_channel(channel_id)
                message = await channel.fetch_message(message_id)
                if not message.embeds:
                    continue
                embed = message.embeds[0]
                score_field = False
                for index, field in enumerate(embed.fields):
                    if field.name == 'Score':       # posts from before the score moved to the footer
                        embed.set_field_at(index, name='Score', value=f'**{total}** {points_name}', inline=field.inline)
                        score_field = True
                footer = embed.footer.text or ''
                if not score_field:
                    footer = footer_with_score(footer, total, points_name)
                if 'changed by an admin' not in footer:
                    footer = f'{footer}{FOOTER_SEPARATOR}Points changed by an admin' if footer else 'Points changed by an admin'
                embed.set_footer(text=footer)
                await message.edit(embed=limits.embed(embed))
                result['edited'] += 1
            except (discord.HTTPException, AttributeError) as e:
                result['failed'] += 1
                self.bot.logger.warning(f'Could not update submission #{sid} in guild {guild_id}: {e}')
        return result

    async def delete_submission_posts(self, guild_id: int, posts: list[dict]) -> dict:
        """
        Delete a removed submission's post and thread copy.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param guild_id: The guild
        :param posts: The stored posts ({'channel_id', 'message_id', 'thread_id', 'thread_message_id'})
        :return: {'deleted', 'failed'} counts
        """
        guild = self.bot.get_guild(guild_id)
        result = {'deleted': 0, 'failed': 0}
        if guild is None:
            return result
        seen = set()
        for post in posts:
            for channel_id, message_id in ((post.get('channel_id'), post.get('message_id')), (post.get('thread_id'), post.get('thread_message_id'))):
                if not channel_id or not message_id or message_id in seen:
                    continue
                seen.add(message_id)
                try:
                    channel = guild.get_channel_or_thread(channel_id) or await guild.fetch_channel(channel_id)
                    await (await channel.fetch_message(message_id)).delete()
                    result['deleted'] += 1
                except discord.NotFound:
                    pass
                except (discord.HTTPException, AttributeError) as e:
                    result['failed'] += 1
                    self.bot.logger.warning(f'Could not delete a submission post in guild {guild_id}: {e}')
        return result

    async def refresh_image_urls(self, urls: list[str]) -> dict:
        """
        Fresh links for Discord images. Attachment links are signed and
        expire after about a day; Discord renews them on request. Nothing
        is downloaded, the panel shows the images straight from Discord.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param urls: Stored attachment links
        :return: {stored link: fresh link}
        """
        from discord.http import Route
        fresh = {}
        wanted = [url for url in dict.fromkeys(urls) if 'discordapp' in url]
        for start in range(0, len(wanted), 50):
            batch = wanted[start:start + 50]
            try:
                data = await self.bot.http.request(Route('POST', '/attachments/refresh-urls'), json={'attachment_urls': batch})
            except discord.HTTPException as e:
                self.bot.logger.warning(f'Could not refresh image links: {e}')
                continue
            for item in (data or {}).get('refreshed_urls', []):
                if item.get('original') and item.get('refreshed'):
                    fresh[item['original']] = item['refreshed']
        return fresh

    async def update_join_message(self, guild: discord.Guild, force: bool = False) -> bool:
        """
        Put the join message on its current phase (team buttons before the
        start, a random team button after it, closed from the closing day,
        ended at the final results). Edits only when the phase changed.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param guild: The guild
        :param force: Edit even when the phase did not change
        :return: True when the message was edited
        """
        phase = join_phase(self.artfight_repo, guild.id)
        settings = self.artfight_repo.get_join_settings(guild.id)
        stored = self.artfight_repo.get_join_message(guild.id)
        if phase is None or stored is None or (phase == settings['phase'] and not force):
            return False
        channel = guild.get_channel(stored[0])
        if channel is None:
            self.artfight_repo.clear_join_message(guild.id)
            return False
        try:
            message = await channel.fetch_message(stored[1])
        except discord.NotFound:
            self.artfight_repo.clear_join_message(guild.id)
            return False
        except discord.HTTPException:
            return False
        embed, view, phase = build_join_message(self.artfight_repo, guild, phase)
        try:
            await message.edit(embed=embed, view=view)
        except discord.HTTPException as e:
            self.bot.logger.error(f'Could not update the join message in guild {guild.id}: {e}')
            return False
        self.artfight_repo.set_join_settings(guild.id, phase=phase)
        self.bot.logger.info(f'Join message in guild {guild.id} is now on phase {phase}')
        return True

    async def rename_team(self, guild_id: int, old_name: str, new_name: str) -> dict:
        """
        Rename a team, unless one of its members is submitting right now:
        their submission would be saved under the old name. The check and
        the rename happen without an await in between, on the loop that
        also starts submissions and joins, so nothing slips in between.
        Afterwards the join message gets its buttons rebuilt.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1

        :param guild_id: The guild
        :param old_name: The current team name
        :param new_name: The new team name
        :return: {'status': 'busy', 'submitting': n} or {'status': 'renamed', 'join': 'updated'|'skipped'|'failed'}
        :raise ValueError: When the repository refuses the rename
        """
        busy = sum(1 for _user_id, team in self._submitting.get(guild_id, {}).values() if team == old_name)
        if busy:
            return {'status': 'busy', 'submitting': busy}
        self.artfight_repo.rename_team(guild_id, old_name, new_name)
        return {'status': 'renamed', 'join': await self.refresh_join_message(guild_id)}

    async def refresh_join_message(self, guild_id: int) -> str:
        """
        Rebuild the join message's buttons in place: after a team was
        renamed its old button carries a team name that no longer exists.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1

        :param guild_id: The guild
        :return: 'updated', 'skipped' (no join message or no dates, nothing to edit) or 'failed'
        """
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return 'failed'
        if self.artfight_repo.get_join_message(guild_id) is None or join_phase(self.artfight_repo, guild_id) is None:
            return 'skipped'
        if await self.update_join_message(guild, force=True):
            return 'updated'
        # the message was deleted on Discord meanwhile: nothing left to fix
        return 'skipped' if self.artfight_repo.get_join_message(guild_id) is None else 'failed'

    async def post_join_message(self, guild_id: int, channel_id: int) -> str:
        """
        Post the join message for its current phase, or update it when it
        already lives in that channel. A join message in another channel is
        removed.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0

        :param guild_id: The guild
        :param channel_id: The channel to post in
        :return: 'posted' or 'updated'
        :raise RuntimeError: With a reason in words when Discord refuses
        """
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if channel is None:
            raise RuntimeError('That channel does not exist anymore')

        embed, view, phase = build_join_message(self.artfight_repo, guild)

        existing = self.artfight_repo.get_join_message(guild_id)
        if existing is not None:
            old_channel = guild.get_channel(existing[0])
            old_message = None
            if old_channel is not None:
                try:
                    old_message = await old_channel.fetch_message(existing[1])
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    old_message = None
            if old_message is not None and existing[0] == channel_id:
                try:
                    await old_message.edit(embed=embed, view=view)
                    self.artfight_repo.set_join_settings(guild_id, phase=phase)
                    return 'updated'
                except discord.HTTPException as e:
                    raise RuntimeError(f'Discord refused the edit: {e}')
            if old_message is not None:
                try:
                    await old_message.delete()
                except (discord.Forbidden, discord.HTTPException):
                    pass

        try:
            sent = await channel.send(embed=embed, view=view)
        except discord.Forbidden:
            raise RuntimeError(f'Bot is not allowed to post in #{channel.name}')
        except discord.HTTPException as e:
            raise RuntimeError(f'Discord refused the message: {e}')
        self.artfight_repo.set_join_message(guild_id, channel.id, sent.id)
        self.artfight_repo.set_join_settings(guild_id, phase=phase)
        return 'posted'

    @tasks.loop(minutes=1)
    async def prompt_minute_check(self):
        """
        Runs every minute when artfight is active/imminent.
        Handles:
        - Sending daily prompts at the configured time
        - Member sync on artfight start (day 1)
        - Grace period buffer - sync members 5 minutes after start
        - Hourly unregistered member checks
        
        Uses UTC time to ensure consistency regardless of server timezone.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        """
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        current_date_utc = now_utc.date()

        for guild_id in self._active_guilds.copy():
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                continue

            try:
                await self._process_guild_minute_tick(guild, now_utc, current_date_utc)
            except Exception as e:
                self.bot.logger.error(f'Error in minute tick for guild {guild_id}: {e}')

    @prompt_minute_check.before_loop
    async def before_prompt_minute_check(self):
        """Wait until the bot is ready before starting the task."""
        await self.bot.wait_until_ready()

    async def _process_guild_minute_tick(
        self,
        guild: discord.Guild,
        now_utc: datetime.datetime,
        current_date_utc: datetime.date
    ):
        """
        Process all minute-based checks for a single guild.
        Handles: artfight end, warning message, scores message, prompt message, member sync.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild: The Discord guild to process
        :param now_utc: Current UTC datetime
        :param current_date_utc: Current UTC date
        """
        # Keep the join message on the right phase (team choice, random team, closed, ended)
        await self.update_join_message(guild)

        # Prompts posted before the Attack! button existed get it, once per run of the bot
        if guild.id not in self._attack_buttons_added:
            self._attack_buttons_added.add(guild.id)
            self.bot.loop.create_task(self._add_attack_buttons(guild))
        
        # Send daily messages (warning, scores, prompt)
        await self._check_and_send_daily_messages(guild, now_utc, current_date_utc)
        
        if guild.id in self._artfight_start_time:
            await self._handle_member_sync_timing(guild, now_utc)

    async def _check_and_send_daily_messages(
        self,
        guild: discord.Guild,
        now_utc: datetime.datetime,
        current_date_utc: datetime.date
    ):
        """
        Check and send the daily messages: warning (30min before), scores (5min before), yap & prompt.
        Skips warning and scores on day 1.
        On last day: still sends warning (without grace period reminder).
        At prompt hour on last day: sends final scores + fancy leaderboard stats instead of new prompt.

        Last docstring edit: -FoxyHunter V4.5.0
        Last method edit: -FoxyHunter V4.5.0
        
        :param guild: The Discord guild
        :param now_utc: Current UTC datetime
        :param current_date_utc: Current UTC date
        """
        start_date = self.artfight_repo.get_start_date(guild.id)
        end_date = self.artfight_repo.get_end_date(guild.id)

        self.bot.logger.debug(f'[HOF DEBUG] start_date={start_date}, end_date={end_date}, current_date_utc={current_date_utc}')

        if start_date is None or end_date is None:
            self.bot.logger.debug('[HOF DEBUG] start_date or end_date is None, returning')
            return

        # Check if artfight is active today
        if not (start_date <= current_date_utc <= end_date):
            self.bot.logger.debug(f'[HOF DEBUG] Not in date range, returning')
            return

        scheduled = self._scheduled_times.get(guild.id)
        if scheduled is None:
            self.bot.logger.debug('[HOF DEBUG] scheduled is None, returning')
            return

        prompts_channel_id = self.artfight_repo.get_prompts_channel(guild.id)
        if prompts_channel_id is None:
            self.bot.logger.debug('[HOF DEBUG] prompts_channel_id is None, returning')
            return

        prompts_channel = guild.get_channel(prompts_channel_id)
        if prompts_channel is None:
            self.bot.logger.debug('[HOF DEBUG] prompts_channel is None, returning')
            return

        current_time = now_utc.time()
        artfight_day = (current_date_utc - start_date).days + 1
        is_day_one = artfight_day == 1
        is_last_day = current_date_utc == end_date
        artfight_role_id = self.artfight_repo.get_artfight_role(guild.id)

        self.bot.logger.debug(f'[HOF DEBUG] current_time={current_time}, prompt_time={scheduled.prompt_time}, is_last_day={is_last_day}, artfight_day={artfight_day}')

        def time_passed(target_time: datetime.time) -> bool:
            return current_time >= target_time

        # Day 1: Skip warning and scores, only send prompt
        if not is_day_one:
            # 30 minutes before: Send warning (including on last day)
            if (not self.artfight_repo.has_sent_message(guild.id, artfight_day, 'warning') and 
                time_passed(scheduled.warning_time) and 
                not time_passed(scheduled.scores_time)):
                # Build full datetime for Discord timestamp
                prompt_datetime = datetime.datetime.combine(
                    current_date_utc, 
                    scheduled.prompt_time, 
                    tzinfo=datetime.timezone.utc
                )
                await self._send_warning_message(prompts_channel, artfight_role_id, prompt_datetime, is_last_day)
                self.artfight_repo.mark_message_sent(guild.id, artfight_day, 'warning')

            # 5 minutes before: Send scores (but NOT on last day)
            if (not is_last_day and
                not self.artfight_repo.has_sent_message(guild.id, artfight_day, 'status') and 
                time_passed(scheduled.scores_time) and 
                not time_passed(scheduled.prompt_time)):
                await self._send_scores_message(prompts_channel, guild.id, artfight_role_id)
                self.artfight_repo.mark_message_sent(guild.id, artfight_day, 'status')

        # At prompt time
        if time_passed(scheduled.prompt_time):
            self.bot.logger.debug(f'[HOF DEBUG] Prompt time passed! is_last_day={is_last_day}')
            
            if is_last_day:
                # Last day: Send final scores and fancy leaderboard
                has_sent = self.artfight_repo.has_sent_message(guild.id, artfight_day, 'hall_of_fame')
                self.bot.logger.debug(f'[HOF DEBUG] is_last_day=True, has_sent_hall_of_fame={has_sent}')
                if not has_sent:
                    self.bot.logger.debug('[HOF DEBUG] Sending Hall of Fame!')
                    await self._send_final_results(prompts_channel, guild, artfight_role_id)
                    self.artfight_repo.mark_message_sent(guild.id, artfight_day, 'hall_of_fame')
            else:
                # Normal day: Send yap message + prompt
                if not self.artfight_repo.has_sent_message(guild.id, artfight_day, 'yap'):
                    await self._send_yap_message(prompts_channel, guild, artfight_day, artfight_role_id)
                    self.artfight_repo.mark_message_sent(guild.id, artfight_day, 'yap')
                
                if not self.artfight_repo.has_sent_message(guild.id, artfight_day, 'prompt'):
                    await self._send_prompt_message(prompts_channel, guild, artfight_day, artfight_role_id)
                    self.artfight_repo.mark_message_sent(guild.id, artfight_day, 'prompt')
                    if artfight_day == 2:
                        # the members who joined on day 1, for the hall of fame
                        members = sum(len(self.artfight_repo.get_team_members(guild.id, team) or {})
                                      for team in self.artfight_repo.get_teams(guild.id))
                        self.artfight_repo.set_member_count(guild.id, 'first_day', members)
            
            # Day 1: trigger member sync (only once per day, use prompt as trigger since it's last)
            if is_day_one and not self._initial_sync_done.get(guild.id, False):
                self._artfight_start_time[guild.id] = now_utc
                self._initial_sync_done[guild.id] = False
                self._post_buffer_sync_done[guild.id] = False
                self._minute_counter[guild.id] = 0
                
                await self._sync_team_members_from_roles(guild)
                self._initial_sync_done[guild.id] = True
                self.bot.logger.info(f'Performed initial member sync for guild {guild.id}')

    async def _send_warning_message(
        self,
        channel: discord.TextChannel,
        artfight_role_id: int | None,
        prompt_datetime: datetime.datetime | None = None,
        is_last_day: bool = False
    ):
        try:
            rules = scoring.rules_for(self.artfight_repo, channel.guild.id)
            message = build_warning_message(
                artfight_role_id, prompt_datetime, is_last_day,
                rules['grace_minutes'], rules['grace_multiplier']
            )
            await channel.send(message)
            self.bot.logger.info(f'Sent warning message in guild {channel.guild.id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send warning message: {e}')

    async def _send_scores_message(
        self,
        channel: discord.TextChannel,
        guild_id: int,
        artfight_role_id: int | None
    ):
        try:
            for message in build_scores_messages(self.artfight_repo, guild_id, artfight_role_id):
                await channel.send(message)
            self.bot.logger.info(f'Sent scores message in guild {guild_id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send scores message: {e}')

    async def _send_yap_message(
        self,
        channel: discord.TextChannel,
        guild: discord.Guild,
        artfight_day: int,
        artfight_role_id: int | None
    ):
        """Send the yap message with ping."""
        try:
            yap_message = self.artfight_repo.get_yap_message(guild.id, artfight_day)
            yap_content = build_yap_with_ping(yap_message, artfight_role_id, artfight_day)
            await channel.send(yap_content)
            self.bot.logger.info(f'Sent day {artfight_day} yap message for guild {guild.id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send yap message: {e}')

    async def _send_prompt_message(
        self,
        channel: discord.TextChannel,
        guild: discord.Guild,
        artfight_day: int,
        artfight_role_id: int | None
    ):
        """Send the prompt embed (no ping), with the Attack! button for that day."""
        try:
            artfight_role = guild.get_role(artfight_role_id) if artfight_role_id else None
            prompt = self.artfight_repo.get_prompt(guild.id, artfight_day)
            prompt_embed = build_prompt_embed(prompt, artfight_day, artfight_role)
            start_date = self.artfight_repo.get_start_date(guild.id)
            await channel.send(embed=prompt_embed, view=build_attack_view(start_date, artfight_day))
            self.bot.logger.info(f'Sent day {artfight_day} prompt for guild {guild.id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send prompt message: {e}')

    async def _add_attack_buttons(self, guild: discord.Guild):
        """
        Give the prompts of the running artfight that were posted before
        prompts had an Attack! button their button. Only the bot's own
        prompt messages in the prompts channel, posted since the start
        date, are edited and only their buttons change: the embed and the
        saved data stay as they are. Messages that already have a button
        are left alone, so running this again changes nothing.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1

        :param guild: The guild
        :return: None
        """
        start_date = self.artfight_repo.get_start_date(guild.id)
        end_date = self.artfight_repo.get_end_date(guild.id)
        today = datetime.datetime.now(datetime.timezone.utc).date()
        channel = guild.get_channel(self.artfight_repo.get_prompts_channel(guild.id) or 0)
        if start_date is None or end_date is None or not (start_date <= today <= end_date) or channel is None:
            return

        since = datetime.datetime.combine(start_date, datetime.time(0, 0), tzinfo=datetime.timezone.utc)
        added = 0
        try:
            async for message in channel.history(limit=500, after=since):
                if message.author.id != self.bot.user.id:
                    continue
                day = is_prompt_without_button(message)
                if day is None:
                    continue
                try:
                    await message.edit(view=build_attack_view(start_date, day))
                    added += 1
                except discord.HTTPException as e:
                    self.bot.logger.warning(f'Could not add the Attack! button to prompt {day} in guild {guild.id}: {e}')
        except discord.HTTPException as e:
            self.bot.logger.warning(f'Could not read the prompts channel of guild {guild.id} to add Attack! buttons: {e}')
        if added:
            self.bot.logger.info(f'Added the Attack! button to {added} earlier prompt(s) in guild {guild.id}')

    async def _send_final_results(
        self,
        channel: discord.TextChannel,
        guild: discord.Guild,
        artfight_role_id: int | None
    ):
        """
        Send the final scores message and fancy leaderboard at the end of artfight.
        Called at prompt hour on the last day.

        Last docstring edit: -FoxyHunter V4.5.0
        Last method edit: -FoxyHunter V4.5.0
        
        :param channel: The prompts channel
        :param guild: The Discord guild
        :param artfight_role_id: The artfight role ID to ping (or None)
        """
        try:
            # Get artfight role for embed color
            artfight_role = guild.get_role(artfight_role_id) if artfight_role_id else None
            role_color = artfight_role.color if artfight_role else None
            
            # Send final scores message (with ping, announces closure)
            content, final_scores_embed = build_final_scores_message(
                self.artfight_repo, guild.id, artfight_role_id, role_color
            )
            await channel.send(content=content if content else None, embed=final_scores_embed)

            # Send Hall of Fame messages (plain text with markdown, split to fit Discord limit)
            leaderboard_messages = build_fancy_leaderboard_embed(self.artfight_repo, guild, guild.id, artfight_role)
            for msg in leaderboard_messages:
                await channel.send(content=msg)

            self.bot.logger.info(f'Sent final results for guild {guild.id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send final results: {e}')

    async def _check_and_handle_artfight_end(
        self,
        guild: discord.Guild,
        current_date_utc: datetime.date
    ):
        """
        Check if artfight has ended and update the join message accordingly.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild: The Discord guild to check
        :param current_date_utc: Current UTC date
        """
        # Check if we already handled the end for this guild
        if self._artfight_end_handled.get(guild.id, False):
            return

        end_date = self.artfight_repo.get_end_date(guild.id)
        if end_date is None:
            return

        # Check if artfight just ended (we're now past the end date)
        if current_date_utc > end_date:
            self._artfight_end_handled[guild.id] = True
            
            try:
                await update_join_message_for_end(self.artfight_repo, guild)
                self.bot.logger.info(f'Updated join message for artfight end in guild {guild.id}')
            except Exception as e:
                self.bot.logger.error(f'Failed to update join message for artfight end in guild {guild.id}: {e}')

    async def _handle_member_sync_timing(
        self,
        guild: discord.Guild,
        now_utc: datetime.datetime
    ):
        """
        Handle the timing logic for member sync checks:
        - 5 minutes after start: run sync one more time
        - Every hour after: check for unregistered members and warn
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild: The Discord guild
        :param now_utc: Current UTC datetime
        """
        start_time = self._artfight_start_time.get(guild.id)
        if start_time is None:
            return

        minutes_since_start = (now_utc - start_time).total_seconds() / 60

        # 5-minute buffer sync
        if not self._post_buffer_sync_done.get(guild.id, False) and minutes_since_start >= 5:
            await self._sync_team_members_from_roles(guild)
            self._post_buffer_sync_done[guild.id] = True
            self._minute_counter[guild.id] = 0  # Reset counter for hourly checks
            self.bot.logger.info(f'Performed post-buffer member sync for guild {guild.id}')
            return

        # Hourly checks (only after the 5-minute buffer sync is done)
        if self._post_buffer_sync_done.get(guild.id, False):
            self._minute_counter[guild.id] = self._minute_counter.get(guild.id, 0) + 1
            
            if self._minute_counter[guild.id] >= 60:
                self._minute_counter[guild.id] = 0
                await self._check_and_warn_unregistered_members(guild)

    async def _sync_team_members_from_roles(self, guild: discord.Guild):
        """
        Syncs all members who have artfight team roles.
        Adds any member with a team role to the artfight data.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild: The Discord guild to sync
        """
        teams = self.artfight_repo.get_teams(guild.id)
        
        if not teams:
            self.bot.logger.warning(f'No teams configured for guild {guild.id}, skipping member sync')
            return

        synced_count = 0
        
        for team_name, role_id in teams.items():
            role = guild.get_role(role_id)
            if role is None:
                self.bot.logger.warning(f'Could not find role {role_id} for team {team_name} in guild {guild.id}')
                continue

            for member in role.members:
                # Check if member is already registered
                existing_member = self.artfight_repo.get_team_member(guild.id, team_name, member.id)
                if existing_member is None:
                    try:
                        self.artfight_repo.add_team_member(guild.id, team_name, member.id)
                        synced_count += 1
                    except Exception as e:
                        self.bot.logger.error(f'Failed to sync member {member.id} to team {team_name}: {e}')

        if synced_count > 0:
            self.bot.logger.info(f'Synced {synced_count} members from roles for guild {guild.id}')

    async def _check_and_warn_unregistered_members(self, guild: discord.Guild):
        """
        Checks for members who have artfight team roles but are not registered in the bot.
        If found, sends a warning to the warn_log channel asking what to do.
        
        Last docstring edit: -FoxyHunter V4.4.0
        Last method edit: -FoxyHunter V4.4.0
        
        :param guild: The Discord guild to check
        """
        teams = self.artfight_repo.get_teams(guild.id)
        
        if not teams:
            return

        unregistered_members: dict[str, list[discord.Member]] = {}
        
        for team_name, role_id in teams.items():
            role = guild.get_role(role_id)
            if role is None:
                continue

            unregistered_in_team = []
            for member in role.members:
                existing_member = self.artfight_repo.get_team_member(guild.id, team_name, member.id)
                if existing_member is None:
                    unregistered_in_team.append(member)

            if unregistered_in_team:
                unregistered_members[team_name] = unregistered_in_team

        if not unregistered_members:
            return

        warn_log_channel_id = None
        if 'servers_settings_repo' in self.bot.repositories:
            warn_log_channel_id = self.bot.repositories['servers_settings_repo'].get_guild_channel(
                str(guild.id), 'warn_log'
            )

        if warn_log_channel_id is None:
            self.bot.logger.warning(
                f'No warn_log channel configured for guild {guild.id}, '
                f'cannot report {sum(len(m) for m in unregistered_members.values())} unregistered members'
            )
            return

        warn_log_channel = guild.get_channel(warn_log_channel_id)
        if warn_log_channel is None:
            self.bot.logger.warning(f'Could not find warn_log channel {warn_log_channel_id} in guild {guild.id}')
            return

        embed = build_unregistered_members_embed(guild, unregistered_members)
        view = UnregisteredMembersView(
            self.artfight_repo,
            guild,
            unregistered_members
        )

        try:
            message = await warn_log_channel.send(embed=embed, view=view)
            view.message = message
            self.bot.logger.info(
                f'Sent unregistered members warning for guild {guild.id}: '
                f'{sum(len(m) for m in unregistered_members.values())} members'
            )
        except discord.Forbidden:
            self.bot.logger.error(f'Missing permissions to send message in warn_log channel for guild {guild.id}')
        except discord.HTTPException as e:
            self.bot.logger.error(f'Failed to send unregistered members warning for guild {guild.id}: {e}')

    @commands.hybrid_command(brief="Join an ongoing artfight, your team is picked for you")
    @commands.guild_only()
    async def join(self, ctx: commands.Context):
        """
        Joins a user to an Artfight team. The bot automatically assigns
        the user to the team with the least members. If teams are equal
        in size, it picks the team with the least points. If still equal,
        it picks randomly. Follows the join message: closed from the
        closing day.
        
        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        
        :param ctx: The command context
        """
        # Defer response first, repo operations may take longer than the initial
        # max response time before discord sees the interaction or slash command as failed.
        await ctx.defer()

        phase = join_phase(self.artfight_repo, ctx.guild.id)
        if phase is None:
            await ctx.reply('Artfight is not scheduled for this server.')
            return
        if phase == 'ended':
            await ctx.reply('Artfight has already ended.')
            return
        if phase == 'closed':
            await ctx.reply('Joining is closed, you can no longer join a team.')
            return
        if not self.artfight_repo.get_teams(ctx.guild.id):
            await ctx.reply('Artfight teams are not configured yet.')
            return
        if registered_team(self.artfight_repo, ctx.guild.id, ctx.author.id) is not None:
            await ctx.reply('You are already on a team!')
            return

        joined, text = await join_member(self.artfight_repo, ctx.guild, ctx.author)
        await ctx.reply(text)

    async def _get_prompt_choices(self, guild_id: int) -> list[app_commands.Choice[int]]:
        """
        Build prompt choices for the submit command autocomplete.
        Shows current day as (Current) and previous days as (Late).
        Does not show future prompts.
        Includes a "No Prompt" option for unrelated art submissions.
        
        Last docstring edit: -FoxyHunter V4.5.0
        Last method edit: -FoxyHunter V5.2.0
        """
        start_date = self.artfight_repo.get_start_date(guild_id)
        if start_date is None:
            return []
        
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        prompt_time = self.artfight_repo.get_next_prompt_hour(guild_id)
        
        # Calculate current day based on when prompts drop, not calendar date
        current_day = get_current_artfight_day(start_date, prompt_time, now_utc)
        
        rules = scoring.rules_for(self.artfight_repo, guild_id)
        is_within_grace = scoring.within_grace(rules, prompt_time, now_utc)
        late_note = '(Late)' if rules['late_multiplier'] == 0 else f"(Late, {scoring.percent(rules['late_multiplier'])})"
        
        prompts = self.artfight_repo.get_prompts(guild_id) or {}
        choices = []
        
        for day in range(current_day, 0, -1):  # Current day down to day 1
            day_str = str(day)
            prompt_text = prompts.get(day_str, f"Day {day}")
            
            # Truncate prompt text if too long
            display_prompt = prompt_text[:60] + "..." if len(prompt_text) > 60 else prompt_text
            
            if day == current_day:
                label = f"(Current) Day {day}: {display_prompt}"
            elif day == current_day - 1 and is_within_grace:
                label = f"(Grace Period, {scoring.percent(rules['grace_multiplier'])}) Day {day}: {display_prompt}"
            else:
                label = f"{late_note} Day {day}: {display_prompt}"
            
            # Discord choice names limited to 100 chars
            choices.append(app_commands.Choice(name=label[:100], value=day))
        
        # Add "No Prompt" option for unrelated art (value 0), kept inside Discord's 25 choices
        unrelated = rules['unrelated_multiplier']
        unrelated_note = '(No Points)' if unrelated == 0 else f'({scoring.percent(unrelated)} points)'
        choices = choices[:24]
        choices.append(app_commands.Choice(name=f"{unrelated_note} Unrelated art - not for any prompt", value=0))
        
        return choices

    @commands.hybrid_command(brief="Submit artwork to artfight")
    @commands.guild_only()
    @app_commands.describe(
        prompt_day="Which prompt is this submission for? Defaults to today's prompt."
    )
    async def submit(self, ctx: commands.Context, prompt_day: Optional[int] = None):
        """
        Submit artwork to artfight. The submission process continues in DMs.
        
        You'll be guided through selecting collaborators (if any), uploading your art,
        and providing details about your submission.
        
        Last docstring edit: -FoxyHunter V4.5.0
        Last method edit: -FoxyHunter V5.2.1
        
        :param ctx: The command context
        :param prompt_day: Which prompt day this submission is for (defaults to current)
        """
        await ctx.defer(ephemeral=True)

        async def respond(text: str, view: View | None = None):
            extra = {'view': view} if view is not None else {}
            await ctx.reply(limits.content(text), ephemeral=True, **extra)

        await self.start_submission(ctx.guild, ctx.author, prompt_day, respond)

    async def start_submission(self, guild: discord.Guild, member: discord.Member, prompt_day: int | None,
                               respond, run_start: datetime.date | None = None):
        """
        Start a member's submission: the checks, the DM and the whole DM
        flow. Shared by /artfight submit and the Attack! button under a
        prompt; the caller has deferred and gives a respond coroutine that
        answers it only visible to the member.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1

        :param guild: The guild
        :param member: The submitting member
        :param prompt_day: The prompt day (0 for unrelated art), None for the current day
        :param respond: async (text, view=None) answering the member ephemerally
        :param run_start: The start date of the artfight the Attack! button belongs to
        :return: None
        """
        # Check if artfight is configured and running
        start_date = self.artfight_repo.get_start_date(guild.id)
        end_date = self.artfight_repo.get_end_date(guild.id)
        
        if start_date is None or end_date is None:
            await respond("Artfight is not configured for this server.")
            return
        if run_start is not None and run_start != start_date:
            await respond("This prompt belongs to an earlier artfight, it can no longer be attacked.")
            return
        
        current_date_utc = datetime.datetime.now(datetime.timezone.utc).date()
        
        if not (start_date <= current_date_utc <= end_date):
            await respond("Artfight is not currently running.")
            return
        
        # Calculate current artfight day (based on when prompts drop, not calendar date)
        prompt_time = self.artfight_repo.get_next_prompt_hour(guild.id)
        current_day = get_current_artfight_day(start_date, prompt_time)
        
        # Validate prompt_day if provided (0 = no prompt/unrelated art)
        if prompt_day is not None:
            if prompt_day < 0 or prompt_day > current_day:
                await respond(f"Invalid prompt day. Must be between 0 and {current_day} (current day).")
                return
        else:
            prompt_day = current_day  # Default to current day
        
        # Check if user is on a team
        submitter_team = get_user_team(self.artfight_repo, guild.id, member.id)
        if submitter_team is None:
            await respond("You must be on a team to submit. Use the join button or `/artfight join` first.")
            return
        
        # One open submission per member: two flows would both read the same DM.
        # Checked and registered with no await in between, so a double click
        # cannot start two; a team rename (also on this loop) sees the flow too.
        if any(user_id == member.id for user_id, _team in self._submitting.get(guild.id, {}).values()):
            open_flow = self._open_flows.get((guild.id, member.id))
            open_day = open_flow[1].data.prompt_day if open_flow else None
            what = 'unrelated art' if prompt_day == 0 else f'Day {prompt_day}'
            await respond(
                "You already have a submission open in your DMs"
                + (f" (for {'unrelated art' if open_day == 0 else f'Day {open_day}'})" if open_day is not None else "")
                + f". Finish it there, or press **Start over** to close it (nothing of it gets posted) and submit for {what} instead.",
                view=self._start_over_view(guild, member, prompt_day, run_start)
            )
            return
        flow_key = object()
        self._submitting.setdefault(guild.id, {})[flow_key] = (member.id, submitter_team)
        try:
            # Check for submissions channel
            submissions_channel_id = self.artfight_repo.get_submissions_channel(guild.id)
            if submissions_channel_id is None:
                await respond("Submissions channel is not configured. Please contact an admin.")
                return
        
            submissions_channel = guild.get_channel(submissions_channel_id)
            if submissions_channel is None:
                await respond("Could not find the submissions channel. Please contact an admin.")
                return
        
            # Determine submission status for display (the server's scoring rules)
            rules = scoring.rules_for(self.artfight_repo, guild.id)
            kind = scoring.prompt_kind(prompt_day, current_day, scoring.within_grace(rules, prompt_time))
            multiplier = scoring.prompt_multiplier(rules, kind)
            if kind == 'unrelated':
                prompt_status = "(Unrelated Art, no points)" if multiplier == 0 else f"(Unrelated Art, {scoring.percent(multiplier)} points)"
            elif kind == 'late':
                prompt_status = "(Late, no points)" if multiplier == 0 else f"(Late, {scoring.percent(multiplier)} points)"
            elif kind == 'grace':
                prompt_status = f"(Grace Period, {scoring.percent(multiplier)} points)"
            else:
                prompt_status = "(Current)"
        
            # Build the DM intro message: what is submitted and how the flow works
            if prompt_day == 0:
                points_note = "no points" if multiplier == 0 else f"{scoring.percent(multiplier)} points"
                what = f"Submitting: **Unrelated art** (no prompt, {points_note})"
            else:
                what = f"Submitting for: **Day {prompt_day}** {prompt_status}"
            dm_intro = (
                f"## Let's submit your art!\n{what}\n"
                f"You'll be asked a couple of short questions, answer these honestly.\n"
                f"You will be able to review your submission before anything is actually posted.\n"
                f"-# Take your time, this stays open as long as you keep going (it closes after "
                f"{SubmissionFlowView.IDLE_MINUTES} minutes without an answer). Type `back` or use Go Back to change an answer.\n••────────꒰ঌ•✦•໒꒱────────••"
            )
        
            # Try to create DM
            try:
                dm_channel = await member.create_dm()
                await dm_channel.send(dm_intro)
            except discord.Forbidden:
                await respond("I can't DM you! Please enable DMs from server members and try again.")
                return
        
            await respond("Check your DMs to continue with your submission!")
        
            # Create and start the submission flow (prompt_day already determined)
            flow = SubmissionFlowView(
                artfight_repo=self.artfight_repo,
                guild=guild,
                submitter=member,
                submitter_team=submitter_team,
                prompt_day=prompt_day,
                dm_channel=dm_channel,
                submissions_channel=submissions_channel
            )
        
            self._open_flows[(guild.id, member.id)] = (flow_key, flow)

            # Start the flow - will ask for collaborators first
            await flow.start()
        
            # Set up message listener for the DM flow
            def check(message: discord.Message) -> bool:
                # a closed flow (Start over) leaves the next messages to the new one
                return (
                    not flow.is_finished() and
                    message.author.id == member.id and
                    message.channel.id == dm_channel.id
                )
        
            # One idle clock for the whole flow: every message and button press
            # resets it, a reminder comes before it runs out, and the step
            # buttons never time out on their own.
            idle_limit = SubmissionFlowView.IDLE_MINUTES * 60
            warning_at = idle_limit - SubmissionFlowView.IDLE_WARNING * 60
            try:
                while not flow.is_finished():
                    idle = flow.idle_seconds()
                    if idle >= idle_limit:
                        flow.stop()
                        await dm_channel.send(
                            "⌛ Your submission closed after "
                            f"{SubmissionFlowView.IDLE_MINUTES} minutes without an answer, nothing was posted. "
                            "Start again with the Attack! button under a prompt or `/artfight submit` whenever you're ready."
                        )
                        return
                    if idle >= warning_at and not flow.idle_warned:
                        await flow.warn_idle()
                    if flow.expects_message():
                        try:
                            message = await self.bot.wait_for('message', check=check, timeout=min(30, max(1, idle_limit - idle)))
                        except (TimeoutError, asyncio.TimeoutError):
                            continue
                        flow.touch()
                        await flow.handle_message(message)
                    else:
                        await asyncio.sleep(1)
                    
            except Exception as e:
                self.bot.logger.error(f"Error in submit flow for user {member.id}: {e}")
                flow.stop()
                await dm_channel.send(limits.content(f"Something went wrong, nothing was posted: {e}"))
        finally:
            self._submitting.get(guild.id, {}).pop(flow_key, None)
            if self._open_flows.get((guild.id, member.id), (None,))[0] is flow_key:
                del self._open_flows[(guild.id, member.id)]

    def _start_over_view(self, guild: discord.Guild, member: discord.Member, prompt_day: int | None,
                         run_start: datetime.date | None) -> View:
        """The Start over button: closes the member's open submission and starts the new one."""
        view = View(timeout=300)
        button = Button(label="Start over", style=discord.ButtonStyle.danger)

        async def start_over(interaction: discord.Interaction):
            if interaction.user.id != member.id:
                await interaction.response.send_message("This is not your submission.", ephemeral=True)
                return
            await interaction.response.edit_message(content="Closing your open submission...", view=None)

            async def respond(text: str, view: View | None = None):
                extra = {'view': view} if view is not None else {}
                await interaction.followup.send(limits.content(text), ephemeral=True, **extra)

            if not await self._close_open_submission(guild.id, member.id):
                await respond("Your other submission is still starting, try again in a moment.")
                return
            await self.start_submission(guild, member, prompt_day, respond, run_start)

        button.callback = start_over
        view.add_item(button)
        return view

    async def _close_open_submission(self, guild_id: int, user_id: int) -> bool:
        """
        Close a member's open submission flow, nothing of it is posted.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1

        :param guild_id: The guild
        :param user_id: The member
        :return: True when it is closed (or there was none), False when it is still starting
        """
        submitting = self._submitting.get(guild_id, {})
        entry = self._open_flows.pop((guild_id, user_id), None)
        if entry is None:
            return not any(uid == user_id for uid, _team in submitting.values())
        flow_key, flow = entry
        flow.stop()
        submitting.pop(flow_key, None)
        try:
            await flow.dm_channel.send("🫷 This submission was closed because you started a new one, nothing of it was posted.")
        except discord.HTTPException:
            pass
        return True

    @submit.autocomplete('prompt_day')
    async def prompt_day_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str
    ) -> list[app_commands.Choice[int]]:
        """Autocomplete for the prompt_day parameter."""
        return await self._get_prompt_choices(interaction.guild_id)

    @commands.hybrid_command(name='scores', brief="Show the team scores (admins)")
    @commands.guild_only()
    async def scores(self, ctx: commands.Context):
        """
        Shows the scores for the teams. Admin only.
        Non-admins get a polite rejection (with a 1% chance of gaslighting).
        
        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.1
        
        :param ctx: The command context
        """
        # Check permissions
        if not ctx.author.guild_permissions.manage_roles:
            # 1% chance of gaslighting with dog image
            if randint(1, 100) == 1:
                import os
                dog_image_path = os.path.join(
                    os.path.dirname(__file__), 
                    'artfight_ui', 
                    'dog-eyes.png'
                )
                try:
                    await ctx.reply(
                        "Why do you want to know?",
                        file=discord.File(dog_image_path)
                    )
                except FileNotFoundError:
                    await ctx.reply("Why do you want to know?")
            else:
                await ctx.reply("This command is only for admins.")
            return
        
        # Get teams from repo
        teams = self.artfight_repo.get_teams(ctx.guild.id)
        if not teams:
            await ctx.reply("No teams are configured for this server.")
            return
        
        points_name = self.artfight_repo.get_points_name(ctx.guild.id)
        
        # Build team data with scores
        team_data = []
        for team_name, role_id in teams.items():
            role = ctx.guild.get_role(role_id)
            if role is None:
                continue
            score = self.artfight_repo.get_team_score(ctx.guild.id, team_name) or 0
            team_data.append({
                'name': team_name,
                'role': role,
                'score': score
            })
        
        if not team_data:
            await ctx.reply("Could not find any team roles.")
            return
        
        # Sort by score descending
        team_data.sort(key=lambda t: t['score'], reverse=True)
        
        # Build the embed
        score_embed = discord.Embed(title='Team Scores')
        
        # Check for tie
        scores_tied = len(set(t['score'] for t in team_data)) == 1
        
        if scores_tied:
            # Randomly pick which team's color to use
            score_embed.color = team_data[randint(0, len(team_data) - 1)]['role'].color
            score_embed.set_footer(text='Points are tied!')
        else:
            # Use leading team's color
            score_embed.color = team_data[0]['role'].color
            lead = team_data[0]['score'] - team_data[1]['score']
            score_embed.set_footer(text=f"{team_data[0]['role'].name} is {lead:,} {points_name} ahead!")
        
        # Add fields for each team (Discord allows 25 fields per embed)
        for i, team in enumerate(team_data[:25]):
            prefix = "🥇" if i == 0 and not scores_tied else "🥈" if i == 1 else ""
            score_embed.add_field(
                name=f"{prefix} {team['role'].name}",
                value=f"**{team['score']:,}** {points_name}",
                inline=True
            )
        
        await ctx.reply(embed=limits.embed(score_embed))

    @commands.hybrid_command(name='list_players', brief="List all artfight players with their stats")
    @commands.guild_only()
    async def list_players(self, ctx: commands.Context):
        """
        List all artfight players with their attack counts and scores.
        Players are sorted by number of submissions (descending), with score as a tiebreaker.
        
        Last docstring edit: -FoxyHunter V4.5.0
        Last method edit: -FoxyHunter V4.5.0
        
        :param ctx: The command context
        """
        teams = self.artfight_repo.get_teams(ctx.guild.id)
        if not teams:
            await ctx.reply("No teams are configured for this server.", ephemeral=True)
            return
        
        points_name = self.artfight_repo.get_points_name(ctx.guild.id)
        
        # Collect all players from all teams
        players: list[dict] = []
        for team_name in teams.keys():
            members = self.artfight_repo.get_team_members(ctx.guild.id, team_name)
            if not members:
                continue
            
            for user_id, member_data in members.items():
                submissions = member_data.get('submissions', {})
                points = member_data.get('points', 0)
                players.append({
                    'user_id': int(user_id),
                    'submission_count': len(submissions),
                    'points': points
                })
        
        if not players:
            await ctx.reply("No players are registered in artfight yet.", ephemeral=True)
            return
        
        # Sort by submission count (descending), then by points (descending) as tiebreaker
        players.sort(key=lambda p: (p['submission_count'], p['points']), reverse=True)
        
        # Build player lines with mentions
        header = f"🎨 **Artfight Players** — {len(players)} registered\n\n"
        lines = []
        for i, player in enumerate(players, start=1):
            lines.append(
                f"**{i}.** <@{player['user_id']}> — "
                f"{player['submission_count']} attack(s), "
                f"{player['points']:,} {points_name}"
            )
        
        # Split into multiple messages (keep short for markdown to render)
        max_len = 1000
        messages = []
        current_msg = header
        
        for line in lines:
            # +1 for the newline
            if len(current_msg) + len(line) + 1 > max_len:
                messages.append(current_msg)
                current_msg = ""
            current_msg += line + "\n"
        
        if current_msg:
            messages.append(current_msg)
        
        # Send first message as reply, rest as follow-ups
        first_msg = messages.pop(0) if messages else header
        await ctx.reply(first_msg, allowed_mentions=discord.AllowedMentions.none())
        for msg in messages:
            await ctx.channel.send(msg, allowed_mentions=discord.AllowedMentions.none())
