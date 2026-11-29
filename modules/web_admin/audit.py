"""
Append-only audit trail for the web admin panel.

Every login and every mutation performed through the panel is recorded
(who, what, when) in logs/web_admin.log using the lock protected
add-to-file helper shared with the rest of the codebase.

Last docstring edit: -FoxyHunter V5.2.0
Last method edit: -FoxyHunter V5.2.0
"""
import datetime

from config import Paths
from util import add_to_file

def audit_log(action: str, user_id: int | str, user_name: str, details: str = ''):
    """
    Append an audit entry to the web admin log.

    Last docstring edit: -FoxyHunter V5.2.0
    Last method edit: -FoxyHunter V5.2.0
    :param action: Short action identifier, e.g. 'login', 'config.update'
    :param user_id: The Discord user ID performing the action
    :param user_name: The user's display name at the time of the action
    :param details: Free form details about the action
    :return: None
    """
    timestamp = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
    entry = f'{timestamp} | {action:<18} | {user_name} ({user_id}) | {details}\n'

    try:
        add_to_file(file_path=Paths.web_admin_log, content=entry)
    except Exception:
        # The audit trail must never break the operation it is recording.
        pass
