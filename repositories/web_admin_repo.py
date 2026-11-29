import os

from .repository import JsonRepository
from config import Paths
from util import (
    FileWatcher,
    modify_json_file
)

class WebAdminRepo(JsonRepository):
    """
    Stores web admin specific data, currently the per guild lists of
    discord user ids which were granted access to that guild's admin pages
    by a guild admin.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    _watched_web_admin_json = None

    def __init__(self):
        os.makedirs(Paths.data_dir, exist_ok=True)

        if self.__class__._watched_web_admin_json is None:
            self.__class__._watched_web_admin_json = FileWatcher(Paths.web_admin)

    def _get(self, *keys: str) -> any:
        return super()._get(self.__class__._watched_web_admin_json, *keys)

    def _set(self, *keys: str, value: any) -> None:
        modify_json_file(
            Paths.web_admin,
            lambda data: super(WebAdminRepo, self)._set(data, *keys, value=value)
        )
        self.__class__._watched_web_admin_json.reload()

    def _remove(self, *keys) -> None:
        modify_json_file(
            Paths.web_admin,
            lambda data: super(WebAdminRepo, self)._remove(data, *keys)
        )
        self.__class__._watched_web_admin_json.reload()

    # granted users

    def get_granted_users(self, guild_id: int | str) -> list[int]:
        """
        The discord user ids granted access to this guild's admin pages.
        Corrupt entries are skipped instead of breaking the access checks.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild to get the granted users for
        :return: The granted user ids
        """
        users = self._get(str(guild_id), 'granted_users')

        if not isinstance(users, list):
            return []

        granted = []
        for user in users:
            try:
                granted.append(int(user))
            except (TypeError, ValueError):
                pass
        return granted

    def is_user_granted(self, guild_id: int | str, user_id: int | str) -> bool:
        return int(user_id) in self.get_granted_users(guild_id)

    def grant_user(self, guild_id: int | str, user_id: int | str):
        users = self.get_granted_users(guild_id)
        if int(user_id) not in users:
            users.append(int(user_id))
            self._set(str(guild_id), 'granted_users', value=users)

    def revoke_user(self, guild_id: int | str, user_id: int | str):
        users = self.get_granted_users(guild_id)
        if int(user_id) in users:
            users.remove(int(user_id))
            self._set(str(guild_id), 'granted_users', value=users)
