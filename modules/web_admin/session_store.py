"""
Server-side session store for the web admin panel.

The browser cookie only ever carries a random opaque session id inside
the signed cookie session; the actual session content (user id, display
name, csrf token, oauth state) lives in this process's memory. Compared
to storing the content in the cookie itself this adds:

* Confidentiality: a leaked cookie value reveals nothing about you.
* Revocation: logging out deletes the server side entry, so a cookie
  stolen before logout stops working immediately.
* Server enforced expiry: entries expire here regardless of the cookie,
  and no session survives a bot restart (you simply log in again).

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import secrets
import threading
import time

SESSION_TTL_SECONDS = 7 * 24 * 3600

class SessionStore:
    """
    Thread-safe in-memory session store with lazy expiry and a sweep
    on every newly created session (logins are rare, keeping the store
    clean does not need a background timer).

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    """
    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS):
        self._ttl = ttl_seconds
        self._sessions: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, data: dict | None = None) -> str:
        """
        Create a fresh session entry and return its random id.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param data: Initial session content
        :return: The new session id (256 bits of entropy, url safe)
        """
        self._sweep()

        session_id = secrets.token_urlsafe(32)
        entry = dict(data or {})
        entry['expires_at'] = time.monotonic() + self._ttl

        with self._lock:
            self._sessions[session_id] = entry
        return session_id

    def get(self, session_id: str | None) -> dict | None:
        """
        Return the session content for the id, or None when the id is
        unknown or the entry has expired.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param session_id: The session id from the cookie session
        :return: A copy of the session content, or None
        """
        if not session_id:
            return None

        with self._lock:
            entry = self._sessions.get(session_id)

            if entry is None:
                return None
            if entry['expires_at'] < time.monotonic():
                del self._sessions[session_id]
                return None

            return dict(entry)

    def pop(self, session_id: str | None) -> None:
        """
        Delete the session entry. Used on logout (revocation) and when
        rotating the id at login.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param session_id: The session id to remove
        :return: None
        """
        if not session_id:
            return

        with self._lock:
            self._sessions.pop(session_id, None)

    def update(self, session_id: str | None, **fields) -> None:
        """
        Merge fields into the session entry (no-op for unknown ids).

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param session_id: The session id to update
        :param fields: The fields to merge into the session content
        :return: None
        """
        if not session_id:
            return

        with self._lock:
            entry = self._sessions.get(session_id)
            if entry is not None:
                entry.update(fields)

    def pop_field(self, session_id: str | None, key: str):
        """
        Atomically remove and return one field of the session entry.

        Last docstring edit: -FoxyHunter V5.2.0
        Last method edit: -FoxyHunter V5.2.0
        :param session_id: The session id to read from
        :param key: The field to take out of the session content
        :return: The removed value, or None when absent
        """
        if not session_id:
            return None

        with self._lock:
            entry = self._sessions.get(session_id)
            if entry is None:
                return None
            return entry.pop(key, None)

    def _sweep(self) -> None:
        """Remove expired entries; runs whenever a new session is created."""
        now = time.monotonic()

        with self._lock:
            expired = [
                session_id for session_id, entry in self._sessions.items()
                if entry['expires_at'] < now
            ]
            for session_id in expired:
                del self._sessions[session_id]
