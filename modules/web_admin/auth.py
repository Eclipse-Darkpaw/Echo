"""
Discord OAuth login, session handling and the guild access model.

The panel never trusts OAuth data beyond identity: after login, which
guilds a user may manage is decided by the bot's own member cache (admin
or manage-guild permissions) plus the per guild granted-user list from
the WebAdminRepo. In dev mode (--test-bot or --dev-web) only guardians
get access, and only to servers they share with the bot. Member level
access to plugin pages is decided by the server (WebAdminServer).

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import secrets

import aiohttp

from dataclasses import dataclass
from fastapi import Request
from typing import Any
from urllib.parse import urlencode

from .audit import audit_log
from .session_store import SessionStore

DISCORD_API = 'https://discord.com/api/v10'
DISCORD_AUTHORIZE_URL = 'https://discord.com/oauth2/authorize'

@dataclass
class DiscordUser:
    id: int
    username: str

class LoginRequired(Exception):
    """Raised by guards when there is no valid login session."""

class AccessDenied(Exception):
    """Raised by guards when the logged in user may not see a guild."""

class CsrfRejected(Exception):
    """Raised when a submitted form carries a wrong or missing CSRF token."""

@dataclass
class GuildInfo:
    id: int
    name: str
    member: Any = None
    icon_url: str | None = None

def guild_icon_url(guild: Any) -> str | None:
    """
    The guild's icon URL when it has one.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param guild: A guild object carrying an optional icon asset
    :return: The icon URL or None
    """
    icon = getattr(guild, 'icon', None)
    return getattr(icon, 'url', None) if icon is not None else None

class DiscordOAuthClient:
    """
    Minimal Discord OAuth2 (identify) client. Reuses aiohttp which ships
    with discord.py, no extra HTTP dependency.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri

    def authorization_url(self, state: str) -> str:
        query = urlencode({
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'response_type': 'code',
            'scope': 'identify',
            'state': state,
        })
        return f'{DISCORD_AUTHORIZE_URL}?{query}'

    async def exchange_code(self, code: str) -> DiscordUser:
        """
        Exchange an authorization code for the user's identity.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param code: The authorization code from the callback request
        :return: The identified Discord user
        :raises RuntimeError: When Discord rejects the exchange or profile fetch
        """
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f'{DISCORD_API}/oauth2/token',
                data={
                    'client_id': self.client_id,
                    'client_secret': self.client_secret,
                    'grant_type': 'authorization_code',
                    'code': code,
                    'redirect_uri': self.redirect_uri,
                }
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f'Discord token exchange failed with status {response.status}')
                token_data = await response.json()

            async with session.get(
                f'{DISCORD_API}/users/@me',
                headers={'Authorization': f"Bearer {token_data['access_token']}"}
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f'Discord profile fetch failed with status {response.status}')
                profile = await response.json()

        return DiscordUser(
            id=int(profile['id']),
            username=profile.get('global_name') or profile.get('username') or str(profile['id'])
        )

def _store(request: Request) -> SessionStore:
    return request.app.state.session_store

def get_session_user(request: Request) -> DiscordUser | None:
    entry = _store(request).get(request.session.get('sid'))
    if entry is None or 'user_id' not in entry:
        return None
    return DiscordUser(id=int(entry['user_id']), username=entry.get('user_name', str(entry['user_id'])))

def set_session_user(request: Request, user: DiscordUser) -> None:
    """
    Store the login and issue a fresh session id. The previous entry is
    deleted first, so any pre-login session (and with it a possibly
    fixed or stolen cookie) cannot ride along into the login.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The callback request
    :param user: The identified Discord user
    :return: None
    """
    store = _store(request)
    store.pop(request.session.get('sid'))
    request.session['sid'] = store.create({
        'user_id': user.id,
        'user_name': user.username,
        'csrf_token': secrets.token_hex(32),
    })

def clear_session_user(request: Request) -> None:
    """
    Log out: delete the server-side entry (revoking a possibly stolen
    cookie immediately) and drop the id from the cookie session.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The logout request
    :return: None
    """
    _store(request).pop(request.session.get('sid'))
    request.session.pop('sid', None)

def ensure_csrf_token(request: Request) -> str:
    """The csrf token of the logged-in session, empty for anonymous users."""
    entry = _store(request).get(request.session.get('sid'))
    return (entry or {}).get('csrf_token', '')

def start_oauth_flow(request: Request) -> str:
    """
    Begin an OAuth login: create a fresh anonymous session entry that
    holds the one-time state parameter.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The login request
    :return: The generated state parameter
    """
    store = _store(request)
    store.pop(request.session.get('sid'))
    state = secrets.token_hex(16)
    request.session['sid'] = store.create({'oauth_state': state})
    return state

def take_oauth_state(request: Request) -> str | None:
    """
    Read and burn the one-time OAuth state of the current session.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The callback request
    :return: The stored state, or None when there is no valid session
    """
    sid = request.session.get('sid')
    state = (_store(request).get(sid) or {}).get('oauth_state')
    _store(request).pop(sid)
    return state

# --- flash messages (one shot, stored with the server side session) ---

def flash(request: Request, kind: str, message: str) -> None:
    """
    Queue a flash message on the session; shown once on the next render.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The request that wants to report an outcome
    :param kind: 'ok' or 'error'
    :param message: The human readable message
    :return: None
    """
    _store(request).update(request.session.get('sid'), flash={'kind': kind, 'message': message})

def take_flash(request: Request) -> dict | None:
    """
    Take the queued flash message off the session, if any.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The rendering request
    :return: {'kind', 'message'} or None
    """
    return _store(request).pop_field(request.session.get('sid'), 'flash')

# --- access model ---

def user_shares_any_server(bot: Any, user_id: int) -> bool:
    """Whether the user is a (cached) member of any of the bot's guilds."""
    return any(guild.get_member(user_id) is not None for guild in bot.guilds)

def user_can_access_guild(
    bot: Any,
    guild_id: int,
    user_id: int,
    web_admin_repo: Any,
    dev_mode: bool,
    guardians: list[str]
) -> bool:
    """
    Decides whether the given user may manage the guild's admin pages.
    Prod: admin/manage-guild permission or a granted-user entry.
    Dev: guardians only, and only guilds the bot shares with them.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param bot: The hosting bot instance (duck typed)
    :param guild_id: The guild to check access for
    :param user_id: The Discord user ID requesting access
    :param web_admin_repo: Repository holding the granted-user lists
    :param dev_mode: Whether the panel runs in guardian-only dev mode
    :param guardians: The guardian user IDs from the environment
    :return: True if access is granted
    """
    guild = bot.get_guild(guild_id)
    if guild is None:
        return False

    member = guild.get_member(user_id)
    if member is None:
        return False

    if dev_mode:
        return str(user_id) in {str(guardian) for guardian in guardians}

    permissions = getattr(member, 'guild_permissions', None)
    if permissions is not None and (
        getattr(permissions, 'administrator', False)
        or getattr(permissions, 'manage_guild', False)
    ):
        return True

    return web_admin_repo.is_user_granted(guild_id, user_id)

def access_reason(
    bot: Any,
    guild_id: int,
    user_id: int,
    web_admin_repo: Any,
    dev_mode: bool,
    guardians: list[str]
) -> str:
    """
    Why the user may manage the guild, in words, for the server home.
    Assumes access was already granted (user_can_access_guild).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param bot: The hosting bot instance (duck typed)
    :param guild_id: The guild
    :param user_id: The Discord user ID
    :param web_admin_repo: Repository holding the granted-user lists
    :param dev_mode: Whether the panel runs in guardian-only dev mode
    :param guardians: The guardian user IDs from the environment
    :return: A short reason such as 'Administrator'
    """
    if dev_mode and str(user_id) in {str(guardian) for guardian in guardians}:
        return 'Guardian (dev mode)'
    guild = bot.get_guild(guild_id)
    member = guild.get_member(user_id) if guild is not None else None
    permissions = getattr(member, 'guild_permissions', None)
    if getattr(permissions, 'administrator', False):
        return 'Administrator'
    if getattr(permissions, 'manage_guild', False):
        return 'Manage Server permission'
    if web_admin_repo.is_user_granted(guild_id, user_id):
        return 'Granted by a server admin'
    return 'Allowed'

def accessible_guilds(
    bot: Any,
    user_id: int,
    web_admin_repo: Any,
    dev_mode: bool,
    guardians: list[str]
) -> list[GuildInfo]:
    """
    All guilds of the hosting bot the user is allowed to manage.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param bot: The hosting bot instance (duck typed)
    :param user_id: The Discord user ID
    :param web_admin_repo: Repository holding the granted-user lists
    :param dev_mode: Whether the panel runs in guardian-only dev mode
    :param guardians: The guardian user IDs from the environment
    :return: The guilds the user may manage, sorted by name
    """
    if dev_mode and str(user_id) not in {str(guardian) for guardian in guardians}:
        return []
    if dev_mode and not user_shares_any_server(bot, user_id):
        return []

    guilds = [
        GuildInfo(
            id=guild.id, name=guild.name, member=guild.get_member(user_id),
            icon_url=guild_icon_url(guild)
        )
        for guild in bot.guilds
        if user_can_access_guild(bot, guild.id, user_id, web_admin_repo, dev_mode, guardians)
    ]
    return sorted(guilds, key=lambda guild: guild.name.lower())

# --- route guards ---

def require_user(request: Request) -> DiscordUser:
    """FastAPI dependency: a valid login session or redirect to /auth/login."""
    user = get_session_user(request)
    if user is None:
        raise LoginRequired()
    return user

async def require_csrf(request: Request) -> None:
    """FastAPI dependency for POST forms: the csrf_token form field must match the session."""
    form = await request.form()
    submitted = form.get('csrf_token', '')
    expected = ensure_csrf_token(request)
    if not expected or not submitted or not secrets.compare_digest(str(submitted), expected):
        raise CsrfRejected()

def make_guild_guard(bot: Any, web_admin_repo: Any, dev_mode: bool, guardians: list[str]):
    """
    Builds the FastAPI dependency guarding a guild scoped route: the user
    must be logged in and have admin access to the guild. The owning
    plugin's relevance is not checked here, irrelevant plugins are only
    left out of the navigation and the server home.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param bot: The hosting bot instance (duck typed)
    :param web_admin_repo: Repository holding the granted-user lists
    :param dev_mode: Whether the panel runs in guardian-only dev mode
    :param guardians: The guardian user IDs from the environment
    :return: A FastAPI dependency enforcing guild access
    """
    def guard(guild_id: int, request: Request) -> GuildInfo:
        user = require_user(request)
        guild = bot.get_guild(guild_id)
        if guild is None or not user_can_access_guild(
            bot, guild_id, user.id, web_admin_repo, dev_mode, guardians
        ):
            raise AccessDenied()
        info = GuildInfo(
            id=guild.id, name=guild.name, member=guild.get_member(user.id),
            icon_url=guild_icon_url(guild)
        )
        request.state.guild_info = info
        return info

    return guard

def record_login(user: DiscordUser) -> None:
    audit_log('login', user.id, user.username)

def record_logout(user: DiscordUser) -> None:
    audit_log('logout', user.id, user.username)
