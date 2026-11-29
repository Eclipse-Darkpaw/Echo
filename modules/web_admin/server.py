"""
The web admin panel server (host role).

Runs uvicorn inside a daemon thread of the hosting bot process. Owns the
public surface: OAuth login, sessions, the guild access gate and the
plugin registry. Plugin routers are mounted under /guild/{guild_id}/{slug}
with the access guard enforced centrally, so a plugin can never
accidentally skip authorization. The multi bot spawn-or-hook layer
(election, local sockets) will extend this module in a later phase.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import os
import threading

import secrets
import uvicorn

from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader
from pathlib import Path
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlparse

from repositories import WebAdminRepo

from .auth import (
    access_reason,
    AccessDenied,
    accessible_guilds,
    clear_session_user,
    CsrfRejected,
    DiscordOAuthClient,
    ensure_csrf_token,
    get_session_user,
    GuildInfo,
    LoginRequired,
    make_guild_guard,
    record_login,
    record_logout,
    require_csrf,
    set_session_user,
    start_oauth_flow,
    take_flash,
    take_oauth_state,
    user_can_access_guild,
    guild_icon_url
)
from .markdown import discord_markdown
from .plugins import PluginRegistry, WebPlugin
from .session_store import SessionStore

_MODULE_DIR = Path(__file__).parent
_TEMPLATES_DIR = _MODULE_DIR / 'templates'
_STATIC_DIR = _MODULE_DIR / 'static'

# Strict by default: no external anything except Discord's CDN for
# guild icons, avatars and submission images (shown straight from
# Discord). Scripts and stylesheets only come from this origin (core
# /static plus plugin assets); inline handlers/styles are banned on
# purpose so injected markup has nothing to execute with.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: https://cdn.discordapp.com https://media.discordapp.net; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

def current_guild(request: Request):
    """
    The access-checked GuildInfo for a guild scoped route. Only valid
    inside plugin routes: the server's guild guard stores it on the
    request after verifying the logged in user may manage the guild.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param request: The incoming request
    :return: The GuildInfo for the current route
    """
    return request.state.guild_info

class WebAdminServer:
    """
    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, bot, settings, web_admin_repo: WebAdminRepo | None = None):
        self.bot = bot
        self.settings = settings
        self.web_admin_repo = web_admin_repo or WebAdminRepo()
        self.registry = PluginRegistry()
        self.logger = bot.logger

        self.templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
        self.templates.env.filters['dmarkdown'] = discord_markdown
        self.app = self._build_app()

        self._uvicorn_server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    # --- public API ---

    def register(self, plugin: WebPlugin) -> None:
        """
        Register a plugin before the server is started. The plugin's
        routes are mounted under /guild/{guild_id}/{slug} with the guild
        access guard applied to every one of them.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param plugin: The plugin to mount
        :return: None
        """
        if self._thread is not None:
            raise RuntimeError('Plugins must be registered before WebAdminServer.start()')

        self.registry.register(plugin)
        self._reload_template_loaders()

        if plugin.static_dir:
            # a prefix of its own: a mount under /static would be shadowed
            # by the core /static mount, which Starlette matches first
            self.app.mount(
                f'/plugin-static/{plugin.slug}',
                StaticFiles(directory=plugin.static_dir),
                name=f'plugin-static-{plugin.slug}'
            )

        guard = make_guild_guard(
            self.bot, self.web_admin_repo, self.settings.dev_mode, self.bot.config.guardians
        )
        self.app.include_router(
            plugin.router,
            prefix=f'/guild/{{guild_id}}/{plugin.slug}',
            dependencies=[Depends(guard)]
        )
        if plugin.member_router is not None:
            self.app.include_router(
                plugin.member_router,
                prefix=f'/guild/{{guild_id}}/{plugin.slug}',
                dependencies=[Depends(self._member_guard(plugin))]
            )

    def unregister(self, slug: str) -> None:
        """
        Remove a plugin's routes and templates. Only meaningful before
        the server has started (routes cannot be un-mounted safely at
        runtime); after stop() the plugin list persists for the next run.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param slug: The slug of the plugin to remove
        :return: None
        """
        self.registry.unregister(slug)
        self._reload_template_loaders()
        prefixes = (f'/guild/{{guild_id}}/{slug}', f'/plugin-static/{slug}')
        # Not every route object is guaranteed to carry a path, treat a
        # missing one as '' before filtering.
        self.app.router.routes = [
            route for route in self.app.router.routes
            if not (getattr(route, 'path', '') or '').startswith(prefixes)
        ]

    def start(self) -> bool:
        """
        Start uvicorn in a daemon thread and serve the panel.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :return: True when the server was started
        """
        if self._thread is not None:
            self.logger.warning('Web admin server already running, ignoring start()')
            return False

        if not self.settings.enabled:
            self.logger.warning(f'Web admin disabled: {self.settings.disabled_reason}')
            return False

        if not self.settings.dev_mode and self.settings.bind_host in ('127.0.0.1', '::1', 'localhost'):
            self.logger.warning(
                'Web admin binds loopback in prod mode; with the reverse proxy on a '
                'separate machine set WEB_ADMIN_BIND_HOST to a reachable address'
            )

        forwarded_allow_ips = ','.join(self.settings.proxy_ips) if self.settings.proxy_ips else '127.0.0.1'

        config = uvicorn.Config(
            self.app,
            host=self.settings.bind_host,
            port=self.settings.bind_port,
            log_level='warning',
            proxy_headers=True,
            forwarded_allow_ips=forwarded_allow_ips,
            server_header=False,
            lifespan='off'
        )
        self._uvicorn_server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._uvicorn_server.run,
            name=f'web-admin-{self.bot.name}',
            daemon=True
        )
        self._thread.start()

        mode = 'dev (guardians only)' if self.settings.dev_mode else 'prod'
        self.logger.info(
            f'Web admin panel online at {self.settings.public_url} '
            f'(binding {self.settings.bind_host}:{self.settings.bind_port}, {mode})'
        )
        return True

    def stop(self) -> None:
        """Signal uvicorn to exit and wait briefly for the thread."""
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
            self._uvicorn_server = None
            self.logger.info('Web admin panel stopped')

    # --- member access (pages members may open, not only admins) ---

    def _member_guard(self, plugin: WebPlugin):
        """
        The guard of a plugin's member pages: admins pass, and so do members
        this plugin lets in (prod only, dev mode stays guardians only).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param plugin: The plugin
        :return: A FastAPI dependency
        """
        def guard(guild_id: int, request: Request) -> GuildInfo:
            user = get_session_user(request)
            if user is None:
                raise LoginRequired()
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                raise AccessDenied()
            level = self.access_level(guild_id, user.id, plugin)
            if level is None:
                raise AccessDenied()
            info = GuildInfo(id=guild.id, name=guild.name, member=guild.get_member(user.id), icon_url=guild_icon_url(guild))
            request.state.guild_info = info
            request.state.access_level = level
            return info
        return guard

    def access_level(self, guild_id: int, user_id: int, plugin: WebPlugin | None = None) -> str | None:
        """
        How far the user may go in a guild: 'admin', 'member' (only member
        pages, prod only) or None. With a plugin, member access has to
        come from that plugin; without one, any relevant plugin counts.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild_id: The guild
        :param user_id: The user
        :param plugin: Optional plugin whose member pages are being opened
        :return: 'admin', 'member' or None
        """
        if user_can_access_guild(self.bot, guild_id, user_id, self.web_admin_repo,
                                 self.settings.dev_mode, self.bot.config.guardians):
            return 'admin'
        if self.settings.dev_mode:
            return None
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(user_id) if guild is not None else None
        if member is None:
            return None
        for candidate in self.registry.relevant_for_guild(guild_id):
            if plugin is not None and candidate.slug != plugin.slug:
                continue
            if candidate.member_router is not None and candidate.member_access is not None:
                try:
                    if candidate.member_access(guild_id, member):
                        return 'member'
                except Exception as exc:
                    self.logger.warning(f'Web admin: {candidate.slug} member access check failed: {exc}')
        return None

    def visible_guilds(self, user_id: int) -> list[dict]:
        """Every guild the user may open, admin or member, sorted by name."""
        admin = {guild.id for guild in accessible_guilds(self.bot, user_id, self.web_admin_repo,
                                                         self.settings.dev_mode, self.bot.config.guardians)}
        out = []
        for guild in self.bot.guilds:
            level = 'admin' if guild.id in admin else (None if self.settings.dev_mode else self.access_level(guild.id, user_id))
            if level:
                out.append({'id': guild.id, 'name': guild.name, 'icon_url': guild_icon_url(guild), 'level': level})
        return sorted(out, key=lambda entry: entry['name'].lower())

    # --- internals ---

    def _reload_template_loaders(self) -> None:
        loaders = [FileSystemLoader(str(_TEMPLATES_DIR))]
        for plugin in self.registry.plugins:
            if plugin.templates_dir:
                loaders.append(FileSystemLoader(plugin.templates_dir))
        self.templates.env.loader = ChoiceLoader(loaders)

    def _build_app(self) -> FastAPI:
        app = FastAPI(
            title='Echo Web Admin',
            docs_url=None,
            redoc_url=None,
            openapi_url=None
        )

        public_hostname = urlparse(self.settings.public_url).hostname or self.settings.bind_host
        if self.settings.dev_mode:
            # Dev is reached directly on loopback, the browser may use
            # either the ip or localhost.
            allowed_hosts = {public_hostname, '127.0.0.1', 'localhost'}
        else:
            # Prod is only reached through the reverse proxy: accept just
            # the public hostname (plus optional extras if the proxy
            # rewrites Host). Direct-by-ip access is rejected outright.
            allowed_hosts = {public_hostname}
        allowed_hosts.update(
            host.strip() for host in os.getenv('WEB_ADMIN_EXTRA_HOSTS', '').split(',') if host.strip()
        )
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(allowed_hosts))

        @app.middleware('http')
        async def security_headers(request: Request, call_next):
            response = await call_next(request)
            response.headers['Content-Security-Policy'] = CONTENT_SECURITY_POLICY
            response.headers['X-Content-Type-Options'] = 'nosniff'
            response.headers['Referrer-Policy'] = 'no-referrer'
            response.headers['X-Frame-Options'] = 'DENY'
            if response.headers.get('content-type', '').startswith('text/html'):
                # Authenticated admin pages must never be cached by the
                # browser or any intermediate proxy.
                response.headers['Cache-Control'] = 'no-store'
            return response
        # The cookie session is signed but not encrypted; deliberately it
        # only ever contains a random opaque session id. The actual
        # session content (user id, display name, csrf token) lives in
        # the server-side SessionStore, so a leaked cookie reveals
        # nothing and logging out revokes a stolen cookie immediately.
        # The __Host- prefix (prod/https only) forbids the cookie from
        # being set by any other path or domain.
        session_cookie_name = (
            '__Host-echo_admin_session' if self.settings.session_secure else 'echo_admin_session'
        )
        app.add_middleware(
            SessionMiddleware,
            secret_key=self.settings.secret_key,
            session_cookie=session_cookie_name,
            same_site='lax',
            https_only=self.settings.session_secure,
            max_age=7 * 24 * 3600
        )

        app.state.bot = self.bot
        app.state.web_admin = self
        app.state.settings = self.settings
        app.state.web_admin_repo = self.web_admin_repo
        app.state.templates = self.templates
        app.state.session_store = SessionStore()
        app.state.oauth_client = DiscordOAuthClient(
            self.settings.oauth_client_id,
            self.settings.oauth_client_secret,
            self.settings.redirect_uri
        )

        self._add_exception_handlers(app)
        self._add_core_routes(app)

        app.mount('/static', StaticFiles(directory=str(_STATIC_DIR)), name='static')
        return app

    def _add_exception_handlers(self, app: FastAPI) -> None:
        @app.exception_handler(LoginRequired)
        async def login_required_handler(request: Request, exc: LoginRequired):
            return RedirectResponse('/auth/login', status_code=303)

        @app.exception_handler(AccessDenied)
        async def access_denied_handler(request: Request, exc: AccessDenied):
            user = get_session_user(request)
            if user is None:
                return RedirectResponse('/auth/login', status_code=303)
            return self.render(
                request, 'error.html', status_code=403,
                error_title='Access denied',
                error_message='You do not have admin access to this server.'
            )

        @app.exception_handler(CsrfRejected)
        async def csrf_rejected_handler(request: Request, exc: CsrfRejected):
            return self.render(
                request, 'error.html', status_code=400,
                error_title='Request rejected',
                error_message='The form token was missing or invalid. Please go back and try again.'
            )

    def _add_core_routes(self, app: FastAPI) -> None:

        @app.get('/healthz', include_in_schema=False)
        def healthz():
            return {'status': 'ok', 'bot': self.bot.name}

        @app.get('/auth/login', include_in_schema=False)
        async def auth_login(request: Request):
            user = get_session_user(request)
            if user is not None:
                return RedirectResponse('/', status_code=303)

            if not self.settings.oauth_client_id:
                return self.render(
                    request, 'error.html', status_code=503,
                    error_title='Web admin not configured',
                    error_message='The WEB_ADMIN_CLIENT_ID env variable is not set, Discord login is unavailable.'
                )

            state = start_oauth_flow(request)
            authorize_url = app.state.oauth_client.authorization_url(state)
            return RedirectResponse(authorize_url, status_code=303)

        @app.get('/auth/callback', include_in_schema=False)
        async def auth_callback(request: Request, code: str = '', state: str = '', error: str = ''):
            if error:
                return self.render(
                    request, 'error.html', status_code=400,
                    error_title='Login failed',
                    error_message=f'Discord reported: {error[:200]}'
                )

            expected_state = take_oauth_state(request)
            if not code or not state or expected_state is None or not secrets.compare_digest(state, expected_state):
                return self.render(
                    request, 'error.html', status_code=400,
                    error_title='Login failed',
                    error_message='The login request did not match the initiated flow (invalid state).'
                )

            try:
                user = await app.state.oauth_client.exchange_code(code)
            except Exception as exc:
                self.logger.error(f'Web admin OAuth exchange failed: {exc}')
                return self.render(
                    request, 'error.html', status_code=502,
                    error_title='Login failed',
                    error_message='Exchanging the login code with Discord failed, please try again.'
                )

            set_session_user(request, user)
            record_login(user)
            return RedirectResponse('/', status_code=303)

        @app.post('/auth/logout', include_in_schema=False, dependencies=[Depends(require_csrf)])
        def auth_logout(request: Request):
            user = get_session_user(request)
            if user is not None:
                record_logout(user)
                clear_session_user(request)
            return RedirectResponse('/auth/login', status_code=303)

        @app.get('/', include_in_schema=False)
        def dashboard(request: Request):
            """
            The server picker: after login users choose a server first,
            module specific information only appears inside a server.
            """
            user = get_session_user(request)
            if user is None:
                raise LoginRequired()

            servers = [
                {
                    'id': guild['id'],
                    'name': guild['name'],
                    'icon_url': guild['icon_url'],
                    'hue': guild['id'] % 12,
                    'monogram': guild['name'][:1].upper(),
                    'viewer': guild['level'] == 'member',
                }
                for guild in self.visible_guilds(user.id)
            ]

            return self.render(
                request,
                'server_picker.html' if servers else 'no_access.html',
                page_title='Servers',
                servers=servers
            )

        @app.get('/guild/{guild_id}', include_in_schema=False)
        def guild_landing(request: Request, guild_id: int):
            """
            The server home: the server at a glance and every app (plugin)
            the panel offers there, set up or not, with its status.
            """
            user = get_session_user(request)
            if user is None:
                raise LoginRequired()

            level = self.access_level(guild_id, user.id)
            if level is None:
                raise AccessDenied()

            guild = self.bot.get_guild(guild_id)
            request.state.guild_info = GuildInfo(
                id=guild.id, name=guild.name,
                icon_url=guild_icon_url(guild)
            )
            request.state.access_level = level

            apps = []
            for plugin in self.registry.relevant_for_guild(guild_id):
                set_up = plugin.is_set_up(guild_id)
                if level != 'admin' and (not set_up or not plugin.member_nav_items):
                    continue
                summary = {}
                if set_up and plugin.guild_summary and level == 'admin':
                    try:
                        summary = plugin.guild_summary(guild_id, guild) or {}
                    except Exception as exc:
                        self.logger.warning(f'Web admin: {plugin.slug} summary failed for guild {guild_id}: {exc}')
                apps.append({
                    'name': plugin.name,
                    'slug': plugin.slug,
                    'href': f'/guild/{guild_id}/{plugin.slug}',
                    'description': plugin.description,
                    'icon_url': plugin.icon_url,
                    'set_up': set_up,
                    'summary': summary,
                    'pages': [
                        {'label': item['label'], 'href': f"/guild/{guild_id}/{plugin.slug}{item['path']}"}
                        for item in (plugin.nav_items if level == 'admin' else plugin.member_nav_items)
                    ] if set_up else [],
                    'href_member': f"/guild/{guild_id}/{plugin.slug}{plugin.member_nav_items[0]['path']}" if plugin.member_nav_items else None,
                })

            return self.render(
                request, 'guild_landing.html',
                page_title=guild.name,
                guild=self._server_facts(guild, user.id) if level == 'admin' else None,
                apps=apps,
                access_level=level
            )

    def _server_facts(self, guild, user_id: int) -> dict:
        """
        Generic facts about a server for its home page: size, the
        visitor's access and how the bot itself stands there.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param guild: The guild (duck typed)
        :param user_id: The visitor
        :return: A dict for guild_landing.html
        """
        me = getattr(guild, 'me', None)
        permissions = getattr(me, 'guild_permissions', None) if me is not None else None
        top_role = getattr(me, 'top_role', None) if me is not None else None
        bot_permissions = []
        if permissions is not None:
            administrator = bool(getattr(permissions, 'administrator', False))
            for flag, label in (
                ('administrator', 'Administrator'),
                ('manage_roles', 'Manage Roles'),
                ('send_messages', 'Send Messages'),
                ('embed_links', 'Embed Links'),
                ('mention_everyone', 'Mention All Roles'),
            ):
                bot_permissions.append({
                    'label': label,
                    'ok': administrator or bool(getattr(permissions, flag, False)),
                })

        return {
            'id': guild.id,
            'name': guild.name,
            'icon_url': guild_icon_url(guild),
            'members': getattr(guild, 'member_count', None),
            'channels': len(getattr(guild, 'text_channels', None) or []),
            'roles': max(0, len(getattr(guild, 'roles', None) or []) - 1),
            'access': access_reason(
                self.bot, guild.id, user_id, self.web_admin_repo,
                self.settings.dev_mode, self.bot.config.guardians
            ),
            'bot_role': getattr(top_role, 'name', None) if top_role is not None and getattr(top_role, 'name', '') != '@everyone' else None,
            'bot_permissions': bot_permissions,
        }

    # --- rendering ---

    def render(self, request: Request, template: str, status_code: int = 200, **context):
        """
        Render a template with the shared base context (user, nav, csrf).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param request: The incoming request
        :param template: The template name
        :param status_code: HTTP status code for the response
        :param context: Template specific context
        :return: An HTMLResponse
        """
        user = get_session_user(request)
        nav_guilds = []
        if user is not None:
            nav_guilds = [GuildInfo(id=g['id'], name=g['name'], icon_url=g['icon_url']) for g in self.visible_guilds(user.id)]

        current_guild = getattr(request.state, 'guild_info', None)
        access = getattr(request.state, 'access_level', 'admin')
        path = request.url.path.rstrip('/') or '/'
        sidebar_modules, crumbs = self._navigation(path, current_guild, access)
        # a page below a nav page (one submission of the gallery) names itself, so the
        # nav page turns into a link and the back orb returns to it
        sub_crumb = context.pop('sub_crumb', None)
        if sub_crumb and crumbs[-1]['href'] != path:
            crumbs.append({'label': sub_crumb, 'href': path})

        base_context = {
            'user': user,
            'dev_mode': self.settings.dev_mode,
            'bot_name': getattr(self.bot, 'name', 'Echo'),
            'asset_version': getattr(self.bot, 'version_num', None) or '1',
            'nav_guilds': nav_guilds,
            'csrf_token': ensure_csrf_token(request),
            'current_guild': current_guild,
            'current_guild_hue': current_guild.id % 12 if current_guild else 0,
            'sidebar_modules': sidebar_modules,
            'crumbs': crumbs,
            'home_active': current_guild is not None and path == f'/guild/{current_guild.id}',
            'back_href': crumbs[-2]['href'] if len(crumbs) > 1 else None,
            'flash': take_flash(request),
            'access_level': access,
        }
        base_context.update(context)

        return self.templates.TemplateResponse(
            name=template,
            request=request,
            context=base_context,
            status_code=status_code
        )

    def _navigation(self, path: str, current_guild, access: str = 'admin') -> tuple[list[dict], list[dict]]:
        """
        The navigation pane entries (each module with its pages) and the
        address bar breadcrumbs for the current page.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param path: The request path without a trailing slash
        :param current_guild: The access checked GuildInfo, or None outside a server
        :return: (modules, crumbs); crumbs are [{'label', 'href'}], the last one is the current page
        """
        crumbs = [{'label': 'Servers', 'href': '/'}]
        modules = []
        if current_guild is None:
            return modules, crumbs

        guild_root = f'/guild/{current_guild.id}'
        crumbs.append({'label': current_guild.name, 'href': guild_root})

        for plugin in self.registry.relevant_for_guild(current_guild.id):
            module_path = f'{guild_root}/{plugin.slug}'
            active = path == module_path or path.startswith(f'{module_path}/')
            set_up = plugin.is_set_up(current_guild.id)

            pages = []
            items = plugin.nav_items if access == 'admin' else plugin.member_nav_items
            if access != 'admin' and (not set_up or not items):
                continue
            if set_up:
                for item in items:
                    href = module_path + item['path']
                    # a page's sub pages (a submission of the gallery) keep it marked
                    active_page = path == href or (bool(item['path']) and path.startswith(href + '/'))
                    pages.append({'label': item['label'], 'href': href, 'active': active_page,
                                  'danger': bool(item.get('danger'))})

            # members land on their first page, the module root is for admins
            root = module_path if access == 'admin' else module_path + items[0]['path']
            modules.append({
                'name': plugin.name, 'slug': plugin.slug, 'href': root,
                'active': active, 'set_up': set_up, 'pages': pages,
            })

            if active:
                crumbs.append({'label': plugin.name, 'href': root})
                # the root page (Overview, or a member's first page) is the module crumb itself
                page = next((p for p in pages if p['active'] and p['href'] != root), None)
                if page is not None:
                    crumbs.append({'label': page['label'], 'href': page['href']})

        return modules, crumbs
