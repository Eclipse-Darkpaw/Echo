import datetime
import json
import os
from .repository import JsonRepository
from config import Paths
from util import (
    FileWatcher,
    modify_json_file
)

class ArtfightRepo(JsonRepository):
    _watched_artfight_json = None

    def __init__(self):
        os.makedirs(Paths.data_dir, exist_ok=True)

        if self.__class__._watched_artfight_json is None:
            self.__class__._watched_artfight_json = FileWatcher(Paths.artfight)
        
        self.forbidden_team_names = ['teams']
    
    def _get(self, *keys: str) -> any:
        return super()._get(self.__class__._watched_artfight_json, *keys)
    
    def _set(self, *keys: str, value: any) -> None:
        modify_json_file(
            Paths.artfight,
            lambda data: super(ArtfightRepo, self)._set(data, *keys, value=value)
        )
        # read-your-writes: the directory watcher reloads asynchronously,
        # refresh now so the next read in this process sees the write
        self.__class__._watched_artfight_json.reload()

    def _remove(self, *keys) -> None:
        modify_json_file(
            Paths.artfight,
            lambda data: super(ArtfightRepo, self)._remove(data, *keys)
        )
        self.__class__._watched_artfight_json.reload()

    def _ensure_allowed_team_name(self, team_name: str) -> None:
        if team_name in self.forbidden_team_names:
            raise ValueError(f'Team name cannot be in: {self.forbidden_team_names}')
        
    def ensure_guild_entry(self, guild_id: int | str) -> bool:
        guild_id = str(guild_id)
        if self._get(guild_id) is None:
            self._set(guild_id, value={'teams': {}, 'prompts': {}})
            return False
        return True

    def has_guild_entry(self, guild_id: int | str) -> bool:
        """
        Whether any artfight data exists for the guild (read-only check).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild ID to check
        :return: True when an artfight entry exists
        """
        return self._get(str(guild_id)) is not None
    

    # general artfight settings

    def get_artfight_role(self, guild_id: int | str) -> int | None:
        return self._get(str(guild_id), 'artfight_role')
    
    def set_artfight_role(self, guild_id: int | str, role_id: int | str):
        self._set(str(guild_id), 'artfight_role', value=int(role_id))

    def get_points_name(self, guild_id: int | str) -> str:
        return self._get(str(guild_id), 'points_name') or 'points'
    
    def set_points_name(self, guild_id: int | str, name: str):
        self._set(str(guild_id), 'points_name', value=name)

    # join message persistence

    def get_join_message(self, guild_id: int | str) -> tuple[int, int] | None:
        """Returns (channel_id, message_id) or None if not set."""
        channel_id = self._get(str(guild_id), 'join_message_channel_id')
        message_id = self._get(str(guild_id), 'join_message_id')
        if channel_id is not None and message_id is not None:
            return (channel_id, message_id)
        return None
    
    def set_join_message(self, guild_id: int | str, channel_id: int | str, message_id: int | str):
        self._set(str(guild_id), 'join_message_channel_id', value=int(channel_id))
        self._set(str(guild_id), 'join_message_id', value=int(message_id))

    def get_join_message_text(self, guild_id: int | str) -> str | None:
        """
        The text last posted above the join button from the web panel.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: The text, or None when it was never posted from the panel
        """
        text = self._get(str(guild_id), 'join_message_text')
        return text if isinstance(text, str) else None

    def set_join_message_text(self, guild_id: int | str, text: str):
        """
        Remember the join message text (the message itself lives on Discord).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param text: The text above the join button
        :return: None
        """
        self._set(str(guild_id), 'join_message_text', value=text)

    def clear_join_message(self, guild_id: int | str):
        self._set(str(guild_id), 'join_message_channel_id', value=None)
        self._set(str(guild_id), 'join_message_id', value=None)

    # channels

    def get_submissions_channel(self, guild_id: int | str) -> int | None:
        return self._get(str(guild_id), 'submissions_channel')
    
    def get_prompts_channel(self, guild_id: int | str) -> int | None:
        return self._get(str(guild_id), 'prompts_channel')
    
    def set_submissions_channel(self, guild_id: int | str, channel_id: str | int):
        return self._set(str(guild_id), 'submissions_channel', value=int(channel_id))
    
    def set_prompts_channel(self, guild_id: int | str, channel_id: str | int):
        return self._set(str(guild_id), 'prompts_channel', value=int(channel_id))

    # dates

    def get_start_date(self, guild_id: int | str) -> datetime.date | None:
        try:
            date_string = self._get(str(guild_id), 'start_date')
            return datetime.date.fromisoformat(date_string) if date_string is not None else None
        except ValueError:
            return None

    def get_end_date(self, guild_id: int | str) -> datetime.date | None:
        try:
            date_string = self._get(str(guild_id), 'end_date')
            return datetime.date.fromisoformat(date_string) if date_string is not None else None
        except ValueError:
            return None

    def get_next_prompt_hour(self, guild_id: int | str) -> datetime.time | None:
        try:
            time_string = self._get(str(guild_id), 'next_prompt_hour')
            return datetime.time.fromisoformat(time_string) if time_string is not None else None
        except ValueError:
            return None

    def get_duration_in_days(self, guild_id: int | str) -> int | None:
        start_date = self.get_start_date(guild_id)
        end_date = self.get_end_date(guild_id)

        if start_date is None or end_date is None:
            return None
        
        return (end_date - start_date).days + 1

    def set_start_date(self, guild_id: int | str, date: datetime.date):
        self._set(str(guild_id), 'start_date', value=date.isoformat())

    def set_end_date(self, guild_id: int | str, date: datetime.date):
        self._set(str(guild_id), 'end_date', value=date.isoformat())

    def set_next_prompt_hour(self, guild_id: int | str, time: datetime.time):
        self._set(str(guild_id), 'next_prompt_hour', value=time.isoformat())

    def clear_start_date(self, guild_id: int | str):
        """Remove the start date, unscheduling the artfight."""
        self._remove(str(guild_id), 'start_date')

    def clear_end_date(self, guild_id: int | str):
        """Remove the end date, unscheduling the artfight."""
        self._remove(str(guild_id), 'end_date')

    def clear_next_prompt_hour(self, guild_id: int | str):
        """Remove the configured prompt hour."""
        self._remove(str(guild_id), 'next_prompt_hour')

    def clear_artfight_role(self, guild_id: int | str):
        """Remove the configured artfight role."""
        self._remove(str(guild_id), 'artfight_role')

    def clear_prompts_channel(self, guild_id: int | str):
        """Remove the configured prompts channel."""
        self._remove(str(guild_id), 'prompts_channel')

    def clear_submissions_channel(self, guild_id: int | str):
        """Remove the configured submissions channel."""
        self._remove(str(guild_id), 'submissions_channel')

    # prompts

    def get_prompts(self, guild_id: int | str) -> dict[str, str] | None:
        return self._get(str(guild_id), 'prompts')

    def get_prompt(self, guild_id: int | str, day_of_artfight: int) -> str | None:
        return self._get(str(guild_id), 'prompts', str(day_of_artfight))

    def add_prompt(self, guild_id: int | str, day_of_artfight: int | str, prompt):
        artfight_days = self.get_duration_in_days(guild_id)

        if artfight_days is None:
            raise ValueError('Artfight start_date & end_date must be set before being able to add prompts, others the duration cannot be validated')
        elif day_of_artfight <= 0:
            raise ValueError('The "day of artfight" for which the prompt is, cannot be lower than 1')
        elif day_of_artfight > artfight_days:
            raise ValueError(f'The "day of artfight", for which the prompt is, cannot be more than the amount of days in the artfight; {artfight_days}')
        
        self._set(str(guild_id), 'prompts', str(day_of_artfight), value=prompt)


    def remove_prompt(self, guild_id: int | str, day_of_artfight: int | str):
        self._remove(str(guild_id), 'prompts', str(day_of_artfight))

    # yap messages

    def get_yap_messages(self, guild_id: int | str) -> dict[str, str] | None:
        return self._get(str(guild_id), 'yap_messages')

    def get_yap_message(self, guild_id: int | str, day_of_artfight: int) -> str | None:
        return self._get(str(guild_id), 'yap_messages', str(day_of_artfight))

    def add_yap_message(self, guild_id: int | str, day_of_artfight: int | str, yap_message: str):
        artfight_days = self.get_duration_in_days(guild_id)

        if artfight_days is None:
            raise ValueError('Artfight start_date & end_date must be set before being able to add yap messages, others the duration cannot be validated')
        elif day_of_artfight <= 0:
            raise ValueError('The "day of artfight" for which the yap message is, cannot be lower than 1')
        elif day_of_artfight > artfight_days:
            raise ValueError(f'The "day of artfight", for which the yap message is, cannot be more than the amount of days in the artfight; {artfight_days}')
        
        self._set(str(guild_id), 'yap_messages', str(day_of_artfight), value=yap_message)

    def remove_yap_message(self, guild_id: int | str, day_of_artfight: int | str):
        self._remove(str(guild_id), 'yap_messages', str(day_of_artfight))

    # sent messages tracking (to prevent duplicate sends on bot restart)

    def has_sent_message(self, guild_id: int | str, day: int, message_type: str) -> bool:
        """
        Check if a specific message type has been sent for a given day.
        
        :param guild_id: The guild ID
        :param day: The day of artfight (1-indexed)
        :param message_type: One of 'warning', 'status', 'yap', 'prompt', 'hall_of_fame'
        :return: True if message was already sent, False otherwise
        """
        return self._get(str(guild_id), 'sent_messages', str(day), message_type) is True

    def mark_message_sent(self, guild_id: int | str, day: int, message_type: str):
        """
        Mark a specific message type as sent for a given day.
        
        :param guild_id: The guild ID
        :param day: The day of artfight (1-indexed)
        :param message_type: One of 'warning', 'status', 'yap', 'prompt', 'hall_of_fame'
        """
        self._set(str(guild_id), 'sent_messages', str(day), message_type, value=True)

    def clear_sent_messages(self, guild_id: int | str):
        """
        Clear all sent message tracking for a guild.
        Typically called when archiving/resetting artfight.
        """
        self._remove(str(guild_id), 'sent_messages')

    # teams

    def get_teams(self, guild_id: int | str) -> dict[str, int]:
        teams = self._get(str(guild_id), 'teams')

        if teams is None:
            return {}
        
        return {
            team_name: teams[team_name].get('role')
            for team_name in teams.keys()
            if team_name not in self.forbidden_team_names
        }
    
    def add_team(self, guild_id: int | str, name: str, role_id: int | str):
        self._ensure_allowed_team_name(name)
        self.set_team_role(guild_id, name, role_id=role_id)
        self.set_team_score(guild_id, name, 0)

    def remove_team(self, guild_id: int | str, name: str):
        self._ensure_allowed_team_name(name)
        self._remove(str(guild_id), 'teams', name)

    def rename_team(self, guild_id: int | str, old_name: str, new_name: str):
        """
        Rename a team in one write, keeping its role, score, members,
        submissions and its place in the team order.

        Last docstring edit: -FoxyHunter V5.2.1
        Last method edit: -FoxyHunter V5.2.1
        :param guild_id: The guild
        :param old_name: The current team name
        :param new_name: The new team name
        :return: None
        :raise ValueError: When the team does not exist or the new name is taken or forbidden
        """
        self._ensure_allowed_team_name(new_name)
        teams = self._get(str(guild_id), 'teams')
        if not isinstance(teams, dict) or old_name not in teams:
            raise ValueError(f'There is no team called "{old_name}"')
        if new_name != old_name and new_name in teams:
            raise ValueError(f'There already is a team called "{new_name}"')

        def rename(data: dict):
            # never raise in here: modify_json_file has already emptied the file when this runs
            guild = data.get(str(guild_id))
            current = guild.get('teams') if isinstance(guild, dict) else None
            if not isinstance(current, dict) or old_name not in current or (new_name != old_name and new_name in current):
                return
            renamed = {(new_name if name == old_name else name): value for name, value in current.items()}
            current.clear()
            current.update(renamed)

        modify_json_file(Paths.artfight, rename)
        self.__class__._watched_artfight_json.reload()

    # team roles

    def get_team_role(self, guild_id: int | str, team_name: str) -> int | None:
        return self._get(str(guild_id), 'teams', team_name, 'role')

    def get_team_of_role_id(self, guild_id: int | str, role_id: int | str) -> str | None:
        teams = self._get(str(guild_id), 'teams')

        if not isinstance(teams, dict):
            return None
        
        for team_name, data in teams.items():
            if isinstance(data, dict) and data.get('role') == int(role_id):
                return team_name
        return None
    
    def set_team_role(self, guild_id: int | str, team_name: str, role_id: int | str):
        self._ensure_allowed_team_name(team_name)
        self._set(str(guild_id),'teams', team_name, 'role', value=int(role_id))

    # team score
    
    def get_team_score(self, guild_id: int | str, team_name: str) -> int | None:
        return self._get(str(guild_id), 'teams', team_name, 'score')
    
    def set_team_score(self, guild_id: int | str, team_name: str, score: int):
        self._ensure_allowed_team_name(team_name)
        self._set(str(guild_id), 'teams', team_name, 'score', value=score)

    def add_to_team_score(self, guild_id: int | str, team_name: str, score: int):
        current = self.get_team_score(guild_id, team_name) or 0
        self.set_team_score(str(guild_id), team_name, score=max(0, current + score))

    def subtract_from_team_score(self, guild_id: int | str, team_name: str, score: int):
        current = self.get_team_score(guild_id, team_name) or 0
        self.set_team_score(str(guild_id), team_name, score=max(0, current - score))

    # team members
    
    def get_team_members(self, guild_id: int | str, team_name: str) -> dict[str, dict[str, int | dict[str, dict[str, int | str | list]]]] | None:
        return self._get(str(guild_id), 'teams', team_name, 'members')
    
    def get_team_member(self, guild_id: int | str, team_name: str, user_id: int | str) -> dict[str, int | dict[str, dict[str, int | str]]] | None:
        return self._get(str(guild_id), 'teams', team_name, 'members', str(user_id))
    
    def add_team_member(self, guild_id: int | str, team_name: str, user_id: int | str):
        """
        Register a member on a team, with the moment they joined.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param team_name: The team
        :param user_id: The member
        :return: None
        """
        self._ensure_allowed_team_name(team_name)
        joined = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
        self._set(str(guild_id), 'teams', team_name, 'members', str(user_id), value={'points': 0, 'submissions': {}, 'joined': joined})

    def remove_team_member(self, guild_id: int | str, team_name: str, user_id: int | str, keep_points: bool = True) -> int:
        """
        Remove a member from a team's data. By default their points stay
        on the team score; with keep_points=False the member's points are
        taken off the team score as well.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param team_name: The member's team
        :param user_id: The member
        :param keep_points: Leave the member's points on the team score
        :return: The points taken off the team score (0 when kept)
        """
        self._ensure_allowed_team_name(team_name)
        removed = 0
        if not keep_points:
            try:
                removed = max(0, int(self.get_team_member_points(guild_id, team_name, user_id) or 0))
            except (TypeError, ValueError):
                removed = 0
            if removed:
                self.subtract_from_team_score(guild_id, team_name, removed)
        self._remove(str(guild_id), 'teams', team_name, 'members', str(user_id))
        return removed

    # team member data
    
    def get_team_member_points(self, guild_id: int | str, team_name: str, user_id: int | str) -> int | None:
        return self._get(str(guild_id), 'teams', team_name, 'members', str(user_id), 'points')
    
    def get_team_member_submissions(self, guild_id: int | str, team_name: str, user_id: int | str) -> dict[str, dict[str, int | str]] | None:
        return self._get(str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions')
    
    def get_team_member_submission(self, guild_id: int | str, team_name: str, user_id: int | str, submission_url: str) -> dict | None:
        return self._get(str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions', submission_url)
    
    def set_team_member_points(self, guild_id: int | str, team_name: str, user_id: int | str, points: int):
        self._ensure_allowed_team_name(team_name)
        self._set(str(guild_id), 'teams', team_name, 'members', str(user_id), 'points', value=points)

    def add_to_team_member_points(self, guild_id: int | str, team_name: str, user_id: int | str, points: int):
        current = self.get_team_member_points(guild_id, team_name, user_id) or 0
        self.set_team_member_points(
            guild_id, team_name, user_id,
            points=max(0, current + points)
        )
        self.add_to_team_score(guild_id, team_name, points)

    def subtract_from_team_member_points(self, guild_id: int | str, team_name: str, user_id: int | str, points: int):
        current = self.get_team_member_points(guild_id, team_name, user_id) or 0
        self.set_team_member_points(
            guild_id, team_name, user_id,
            points=max(0, current - points)
        )
        self.subtract_from_team_score(guild_id, team_name, points)
    
    def add_team_member_submission(
        self,
        guild_id: int | str,
        team_name: str,
        user_id: int | str,
        submission_url: str,
        points: int,
        title: str,
        prompt_day: int,
        victims: list[int | str],
        collaborators: list[int | str] | None = None
    ):
        """
        Add a submission for a team member.
        
        :param guild_id: The guild ID
        :param team_name: The team name
        :param user_id: The submitting user's ID
        :param submission_url: The URL of the submitted image
        :param points: The points earned for this submission
        :param title: The title of the piece
        :param prompt_day: Which day's prompt this submission is for
        :param victims: List of user IDs whose characters were attacked
        :param collaborators: List of user IDs who collaborated (None if solo)
        """
        self._ensure_allowed_team_name(team_name)
        self._set(
            str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions', submission_url,
            value={
                'points': points,
                'datetime': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
                'title': title,
                'prompt_day': prompt_day,
                'victims': [str(v) for v in victims],
                'collaborators': [str(c) for c in collaborators] if collaborators else []
            }
        )
        self.add_to_team_member_points(guild_id, team_name, user_id, points)

    def modify_submission_points(
        self,
        guild_id: int | str,
        team_name: str,
        user_id: int | str,
        submission_url: str,
        point_delta: int
    ) -> int | None:
        """
        Modify the points for a specific submission by adding/subtracting a delta.
        Also updates the member's total points and team score.
        
        :param guild_id: The guild ID
        :param team_name: The team name
        :param user_id: The user ID
        :param submission_url: The submission URL (unique identifier)
        :param point_delta: The amount to add (positive) or subtract (negative)
        :return: The new submission points value, or None if submission not found
        """
        self._ensure_allowed_team_name(team_name)
        submission = self.get_team_member_submission(guild_id, team_name, user_id, submission_url)
        if submission is None:
            return None
        
        old_points = submission.get('points', 0)
        new_points = max(0, old_points + point_delta)  # Don't allow negative submission points
        
        # Update submission points
        self._set(
            str(guild_id), 'teams', team_name, 'members', str(user_id), 
            'submissions', submission_url, 'points',
            value=new_points
        )
        
        # Update member points and team score
        actual_delta = new_points - old_points
        if actual_delta > 0:
            self.add_to_team_member_points(guild_id, team_name, user_id, actual_delta)
        elif actual_delta < 0:
            self.subtract_from_team_member_points(guild_id, team_name, user_id, abs(actual_delta))
        
        return new_points

    def remove_team_member_submission(self, guild_id: int | str, team_name: str, user_id: int | str, submission_url: str):
        self._ensure_allowed_team_name(team_name)
        submission = self.get_team_member_submission(guild_id, team_name, user_id, submission_url)
        if submission:
            self.subtract_from_team_member_points(
                guild_id, team_name, user_id,
                submission.get('points', 0)
            )
        self._remove(str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions', submission_url)

    # submission ids and where submissions were posted

    def next_submission_id(self, guild_id: int | str) -> int:
        """
        A new short submission id (1, 2, 3, ...), unique in the server.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: The id
        """
        counter = self._get(str(guild_id), 'submission_counter')
        current = counter if isinstance(counter, int) else 0
        highest = max([current] + [entry.get('sid', 0) for _, _, _, entry in self.iter_submission_entries(guild_id)
                                   if isinstance(entry.get('sid'), int)])
        self._set(str(guild_id), 'submission_counter', value=highest + 1)
        return highest + 1

    def iter_submission_entries(self, guild_id: int | str):
        """
        Every stored submission entry: (team name, user id, image url, entry).
        A collab has one entry per artist under the same image url.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: A generator of tuples
        """
        teams = self._get(str(guild_id), 'teams')
        if not isinstance(teams, dict):
            return
        for team_name, team in teams.items():
            if team_name in self.forbidden_team_names or not isinstance(team, dict):
                continue
            for user_id, member in (team.get('members') or {}).items():
                if not isinstance(member, dict):
                    continue
                for url, entry in (member.get('submissions') or {}).items():
                    if isinstance(entry, dict):
                        yield team_name, user_id, url, entry

    def ensure_submission_ids(self, guild_id: int | str) -> int:
        """
        Give older submissions (from before ids existed) a short id, oldest
        first; every entry of a collab gets the same id.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: How many pieces got an id
        """
        entries = list(self.iter_submission_entries(guild_id))
        missing = sorted({url for _, _, url, entry in entries if not isinstance(entry.get('sid'), int)},
                         key=lambda url: min(str(e.get('datetime', '')) for _, _, u, e in entries if u == url))
        if not missing:
            return 0
        known = {url: entry['sid'] for _, _, url, entry in entries if isinstance(entry.get('sid'), int)}
        counter = max([0] + list(known.values()) + [self._get(str(guild_id), 'submission_counter') or 0])
        for url in missing:
            counter = known.get(url) or counter + 1
            known[url] = counter
        for team_name, user_id, url, entry in entries:
            if url in missing:
                self._set(str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions', url, 'sid', value=known[url])
        self._set(str(guild_id), 'submission_counter', value=counter)
        return len(missing)

    def set_submission_fields(self, guild_id: int | str, team_name: str, user_id: int | str, submission_url: str, **fields):
        """
        Set extra fields on a stored submission entry (its id, where it was posted).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param team_name: The team
        :param user_id: The artist
        :param submission_url: The image url (the entry key)
        :param fields: Field values
        :return: None
        """
        self._ensure_allowed_team_name(team_name)
        for key, value in fields.items():
            self._set(str(guild_id), 'teams', team_name, 'members', str(user_id), 'submissions', submission_url, key, value=value)

    # the submissions thread

    def get_submission_thread(self, guild_id: int | str) -> dict:
        """
        The submissions thread settings: {'enabled', 'name', 'notify', 'thread_id'}.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        stored = self._get(str(guild_id), 'submission_thread')
        settings = {'enabled': False, 'name': 'Submissions', 'notify': False, 'thread_id': None}
        if isinstance(stored, dict):
            settings.update({key: stored[key] for key in settings if key in stored})
        return settings

    def set_submission_thread(self, guild_id: int | str, **settings):
        """
        Change the submissions thread settings.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        current = self.get_submission_thread(guild_id)
        current.update(settings)
        self._set(str(guild_id), 'submission_thread', value=current)

    # the join message phases

    def get_join_settings(self, guild_id: int | str) -> dict:
        """
        The join message settings: {'close_day', 'texts': {phase: text}, 'phase'}.
        close_day 0 means joining stays open until the end.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        stored = self._get(str(guild_id), 'join_settings')
        stored = stored if isinstance(stored, dict) else {}
        texts = stored.get('texts') if isinstance(stored.get('texts'), dict) else {}
        legacy = self.get_join_message_text(guild_id)
        if legacy and 'before' not in texts:
            texts = dict(texts, before=legacy)
        close_day = stored.get('close_day')
        return {
            'close_day': close_day if isinstance(close_day, int) and close_day >= 0 else 0,
            'texts': {key: value for key, value in texts.items() if isinstance(value, str)},
            'phase': stored.get('phase') if isinstance(stored.get('phase'), str) else None,
        }

    def set_join_settings(self, guild_id: int | str, **settings):
        """
        Change the join message settings.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        """
        current = self.get_join_settings(guild_id)
        current.update(settings)
        self._set(str(guild_id), 'join_settings', value=current)

    def start_new_run(self, guild_id: int | str):
        """
        New dates after the previous artfight ended: its day by day state goes
        (messages marked as sent, the day 1 member count, the join message
        phase), so the new artfight posts again from day 1.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: None
        """
        self.clear_sent_messages(guild_id)
        if self._get(str(guild_id), 'member_counts') is not None:
            self._remove(str(guild_id), 'member_counts')
        if self._get(str(guild_id), 'join_settings') is not None:
            self.set_join_settings(guild_id, phase=None)

    # member counts for the hall of fame

    def get_member_counts(self, guild_id: int | str) -> dict:
        """Recorded member counts, for example {'first_day': 12}."""
        counts = self._get(str(guild_id), 'member_counts')
        return dict(counts) if isinstance(counts, dict) else {}

    def set_member_count(self, guild_id: int | str, key: str, count: int):
        """Record a member count (the cog records 'first_day' when the day 2 prompt goes out)."""
        self._set(str(guild_id), 'member_counts', key, value=int(count))

    # result message templates (server preferences, they survive archiving)

    def get_message_templates(self, guild_id: int | str) -> dict[str, str]:
        """
        The server's own result message templates, only the ones that
        differ from the defaults.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: {template key: text}
        """
        templates = self._get(str(guild_id), 'message_templates')
        return {k: v for k, v in templates.items() if isinstance(v, str)} if isinstance(templates, dict) else {}

    def set_message_templates(self, guild_id: int | str, templates: dict[str, str]):
        """
        Replace the server's result message templates; an empty dict goes
        back to the defaults.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param templates: {template key: text}, only non default values
        :return: None
        """
        if templates:
            self._set(str(guild_id), 'message_templates', value=dict(templates))
        elif self._get(str(guild_id), 'message_templates') is not None:
            self._remove(str(guild_id), 'message_templates')

    # scoring rules (server preferences, they survive archiving)

    def get_scoring_rules(self, guild_id: int | str) -> dict:
        """
        The server's scoring rules, only what differs from the defaults.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: {rule: value}
        """
        rules = self._get(str(guild_id), 'scoring')
        return dict(rules) if isinstance(rules, dict) else {}

    def set_scoring_rules(self, guild_id: int | str, rules: dict):
        """
        Replace the server's scoring rules; an empty dict goes back to the
        defaults.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param rules: {rule: value}, only non default values
        :return: None
        """
        if rules:
            self._set(str(guild_id), 'scoring', value=dict(rules))
        elif self._get(str(guild_id), 'scoring') is not None:
            self._remove(str(guild_id), 'scoring')

    # Archiving

    def archive_artfight(self, guild_id: int | str) -> str:
        """
        Write the server's artfight data to the archive and start over
        with a clean, still set up entry (no teams, prompts, dates,
        channels or roles), keeping the result message templates and the
        scoring rules. An earlier archive with the same name is never
        overwritten.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :return: The path of the archive file
        """
        artfight_start_date = self.get_start_date(guild_id)
        artfight_end_date = self.get_end_date(guild_id)

        if artfight_start_date is None or artfight_end_date is None:
            archive_name = datetime.datetime.now(datetime.timezone.utc).isoformat().replace(':', "-")
        else:
            archive_name = f'{artfight_start_date.isoformat()}_{artfight_end_date.isoformat()}'

        archive_dir = f'{Paths.artfight_archive_dir}/{str(guild_id)}'
        os.makedirs(archive_dir, exist_ok=True)

        archive_file_path = f'{archive_dir}/{archive_name}.json'
        suffix = 2
        while os.path.exists(archive_file_path):
            archive_file_path = f'{archive_dir}/{archive_name}_{suffix}.json'
            suffix += 1

        with open(archive_file_path, 'x', encoding="utf-8") as archive_file:
            # FileWatcher has no .get(), read through the repository lookup
            json.dump(self._get(str(guild_id)) or {}, archive_file, indent=4)

        # the result message templates and scoring rules are server preferences, not run data
        fresh = {'teams': {}, 'prompts': {}}
        templates = self.get_message_templates(guild_id)
        scoring = self.get_scoring_rules(guild_id)
        if templates:
            fresh['message_templates'] = templates
        if scoring:
            fresh['scoring'] = scoring
        self._set(str(guild_id), value=fresh)

        return archive_file_path