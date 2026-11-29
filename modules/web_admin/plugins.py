"""
Plugin registration API for the web admin panel.

A cog/module that wants admin pages builds a WebPlugin and registers it
with the WebAdminServer. The server mounts the plugin's router under
/guild/{guild_id}/{slug}, enforces the guild access gate before any
plugin route runs (admin access for the router, member access for the
optional member router) and merges the plugin's templates into the
Jinja environment. Whether the process hosts the public panel or serves its
plugins over a local socket (multi bot hook-in, later phase) stays an
implementation detail of the web admin itself.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import re

from dataclasses import dataclass, field
from fastapi import APIRouter
from typing import Callable

SLUG_PATTERN = re.compile(r'^[a-z][a-z0-9_-]{0,31}$')

@dataclass
class WebPlugin:
    """
    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    name: str                                     # Display name, e.g. 'Artfight'
    slug: str                                     # URL slug, e.g. 'artfight'
    router: APIRouter                             # Plugin routes, mounted under /guild/{guild_id}/{slug}
    templates_dir: str                            # Extra Jinja2 template directory
    guild_is_relevant: Callable[[int], bool]      # (guild_id) -> plugin applies to this guild
    nav_items: list[dict[str, str]] = field(default_factory=list)  # [{'label', 'path'}] relative to the plugin root
    guild_summary: Callable[[int, object], dict] | None = None      # (guild_id, guild) -> {'headline', 'tone', 'alerts', ...}
    guild_is_set_up: Callable[[int], bool] | None = None            # (guild_id) -> configured there; None means always
    static_dir: str | None = None                 # Plugin assets, served under /plugin-static/{slug}/
    description: str = ''                         # One line for the server home, what the app does
    icon: str | None = None                       # Icon file inside static_dir for the server home
    member_router: APIRouter | None = None        # Pages members may open too, not only admins
    member_nav_items: list[dict[str, str]] = field(default_factory=list)  # Their nav entries
    member_access: Callable[[int, object], bool] | None = None        # (guild_id, member) -> may open the member pages

    @property
    def icon_url(self) -> str | None:
        """The served URL of the plugin's icon, if it ships one."""
        return f'/plugin-static/{self.slug}/{self.icon}' if self.icon and self.static_dir else None

    def __post_init__(self):
        if not SLUG_PATTERN.match(self.slug):
            raise ValueError(f'Invalid plugin slug: {self.slug!r} (lowercase letters, digits, - and _ only)')

    def is_set_up(self, guild_id: int) -> bool:
        """
        Whether the plugin has been set up in the guild. Plugins that are
        available everywhere but need a first time setup (artfight) show
        their pages only once this is true.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild to check
        :return: True when set up, or when the plugin has no setup step
        """
        return self.guild_is_set_up is None or bool(self.guild_is_set_up(guild_id))


class PluginRegistry:
    """
    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self):
        self._plugins: dict[str, WebPlugin] = {}

    def register(self, plugin: WebPlugin) -> None:
        """
        Register a plugin, replacing any earlier plugin with the same slug.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param plugin: The plugin to register
        :return: None
        """
        self._plugins[plugin.slug] = plugin

    def unregister(self, slug: str) -> None:
        """
        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param slug: The slug of the plugin to remove
        :return: None
        """
        self._plugins.pop(slug, None)

    def get(self, slug: str) -> WebPlugin | None:
        return self._plugins.get(slug)

    @property
    def plugins(self) -> list[WebPlugin]:
        return list(self._plugins.values())

    def relevant_for_guild(self, guild_id: int) -> list[WebPlugin]:
        """
        List plugins that apply to the given guild. A plugin's relevance
        check is expected to be cheap (repo lookups, no Discord calls).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild ID to check
        :return: Relevant plugins
        """
        return [plugin for plugin in self._plugins.values() if plugin.guild_is_relevant(guild_id)]
