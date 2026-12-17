"""Where Happy AI keeps its files. Everything is overridable by environment variable so tests never touch real data."""
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB_NAMES = ("messages.db", "agent_state.db", "whatsapp.db")


def store_dir() -> str:
    """Directory holding the three SQLite databases. Default: the existing bridge store (unchanged until the
    separately approved relocation)."""
    return os.environ.get("HAPPYAI_STORE") or os.path.join(REPO_ROOT, "whatsapp-bridge", "store")


def backup_root() -> str:
    """Backups live outside the repository and outside OneDrive-synced folders."""
    override = os.environ.get("HAPPYAI_BACKUPS")
    if override:
        return override
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".happyai")
    return os.path.join(base, "HappyAI", "backups")
