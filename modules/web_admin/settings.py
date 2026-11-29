"""
Web admin settings & dev/prod profiles.

The dev profile is tied to the --test-bot flag, or --dev-web for a dev
panel on a normal bot (guardian only access, loopback bind, plain HTTP). The prod profile expects a
reverse proxy in front (separate machine) and requires the OAuth app
credentials plus a session secret to be configured in .env.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import logging
import os
import sys

from dataclasses import dataclass, field

_logger = logging.getLogger('config')

DEV_BIND_HOST = '127.0.0.1'
DEV_BIND_PORT = 8765
PROD_BIND_PORT = 8080
MIN_SECRET_KEY_LENGTH = 32

def _parse_bind_port(default: int) -> tuple[int, str | None]:
    """
    Parse WEB_ADMIN_BIND_PORT, returning the default when unset or invalid.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param default: The port to fall back to
    :return: (port, error) where error describes an invalid env value or is None
    """
    raw = os.getenv('WEB_ADMIN_BIND_PORT', '')
    if not raw:
        return default, None
    try:
        port = int(raw)
    except ValueError:
        return default, f'invalid WEB_ADMIN_BIND_PORT value: {raw!r}, using {default} instead'
    if not 0 < port < 65536:
        return default, f'WEB_ADMIN_BIND_PORT out of range: {port}, using {default} instead'
    return port, None

@dataclass
class WebAdminSettings:
    enabled: bool
    dev_mode: bool
    bind_host: str
    bind_port: int
    public_url: str
    secret_key: str
    oauth_client_id: str
    oauth_client_secret: str
    proxy_ips: list[str] = field(default_factory=list)
    disabled_reason: str = ''

    @classmethod
    def load(cls, is_test_bot: bool) -> 'WebAdminSettings':
        """
        Build the settings from environment variables and the bot's mode.
        In dev mode (--test-bot or --dev-web) the panel binds loopback and
        assumes no reverse proxy. In prod mode a fully configured public URL, session
        secret and OAuth app are required, otherwise the panel stays off.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param is_test_bot: Whether the bot runs with --test-bot set
        :return: The resolved settings
        """
        dev_mode = is_test_bot or '--dev-web' in sys.argv

        if dev_mode:
            bind_port, port_warning = _parse_bind_port(DEV_BIND_PORT)
            if port_warning:
                _logger.warning(port_warning)
            return cls(
                enabled=True,
                dev_mode=True,
                bind_host=DEV_BIND_HOST,
                bind_port=bind_port,
                public_url=os.getenv(
                    'WEB_ADMIN_PUBLIC_URL', f'http://{DEV_BIND_HOST}:{bind_port}'
                ).rstrip('/'),
                secret_key=os.getenv('WEB_ADMIN_SECRET_KEY', 'echo-dev-session-key'),
                oauth_client_id=os.getenv('WEB_ADMIN_CLIENT_ID', ''),
                oauth_client_secret=os.getenv('WEB_ADMIN_CLIENT_SECRET', ''),
                proxy_ips=[],
            )

        missing = [
            name for name, value in {
                'WEB_ADMIN_SECRET_KEY': os.getenv('WEB_ADMIN_SECRET_KEY', ''),
                'WEB_ADMIN_CLIENT_ID': os.getenv('WEB_ADMIN_CLIENT_ID', ''),
                'WEB_ADMIN_CLIENT_SECRET': os.getenv('WEB_ADMIN_CLIENT_SECRET', ''),
                'WEB_ADMIN_PUBLIC_URL': os.getenv('WEB_ADMIN_PUBLIC_URL', ''),
            }.items() if not value
        ]

        if missing:
            return cls(
                enabled=False,
                dev_mode=False,
                bind_host='',
                bind_port=0,
                public_url='',
                secret_key='',
                oauth_client_id='',
                oauth_client_secret='',
                disabled_reason=(
                    f'Not configured, missing env vars: {", ".join(missing)}. '
                    f'Web admin stays disabled.'
                )
            )

        secret_key = os.getenv('WEB_ADMIN_SECRET_KEY', '')
        if len(secret_key) < MIN_SECRET_KEY_LENGTH:
            return cls(
                enabled=False,
                dev_mode=False,
                bind_host='',
                bind_port=0,
                public_url='',
                secret_key='',
                oauth_client_id='',
                oauth_client_secret='',
                disabled_reason=(
                    f'WEB_ADMIN_SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} '
                    f'characters (cookie signing depends on its entropy). '
                    f'Web admin stays disabled.'
                )
            )

        bind_port, port_warning = _parse_bind_port(PROD_BIND_PORT)
        if port_warning:
            _logger.warning(port_warning)

        return cls(
            enabled=True,
            dev_mode=False,
            bind_host=os.getenv('WEB_ADMIN_BIND_HOST', '127.0.0.1'),
            bind_port=bind_port,
            public_url=os.getenv('WEB_ADMIN_PUBLIC_URL', '').rstrip('/'),
            secret_key=os.getenv('WEB_ADMIN_SECRET_KEY', ''),
            oauth_client_id=os.getenv('WEB_ADMIN_CLIENT_ID', ''),
            oauth_client_secret=os.getenv('WEB_ADMIN_CLIENT_SECRET', ''),
            proxy_ips=[
                ip.strip() for ip in os.getenv('WEB_ADMIN_PROXY_IP', '').split(',') if ip.strip()
            ],
        )

    @property
    def session_secure(self) -> bool:
        """Secure cookies only make sense over HTTPS (prod behind the proxy)."""
        return self.public_url.startswith('https://')

    @property
    def redirect_uri(self) -> str:
        return f'{self.public_url}/auth/callback'
