from typing import TypedDict
from .artfight_repo import ArtfightRepo
from .repository import Repository, JsonRepository, LogRepository
from .servers_settings_repo import ServersSettingsRepo
from .scam_log_repo import ScamLogRepo
from .truth_dare_repo import TruthOrDareRepo
from .web_admin_repo import WebAdminRepo

__all__ = ['ServersSettingsRepo', 'ArtfightRepo', 'Repository', 'TruthOrDareRepo', 'WebAdminRepo']

class RepositoriesDict(TypedDict, total=True):
    servers_settings_repo: ServersSettingsRepo
    artfight_repo: ArtfightRepo
    scam_log_repo: ScamLogRepo
    truth_or_dare_repo: TruthOrDareRepo
    web_admin_repo: WebAdminRepo
