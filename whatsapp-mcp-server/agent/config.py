import os
import tomllib
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


@dataclass
class Config:
    messages_db: str = os.path.join(ROOT, "whatsapp-bridge", "store", "messages.db")
    state_db: str = os.path.join(ROOT, "whatsapp-bridge", "store", "agent_state.db")
    bridge_url: str = "http://127.0.0.1:8080"
    ollama_url: str = "http://127.0.0.1:11434"
    cloud_base_url: str = ""  # optional OpenAI-compatible endpoint, e.g. https://api.groq.com/openai/v1
    cloud_model: str = ""  # e.g. llama-3.3-70b-versatile
    cloud_api_key: str = ""  # keep in config.toml only (git-ignored); empty = local model only
    model: str = ""  # set once a model is installed and benchmarked
    poll_seconds: float = 1.0
    retry_wait_seconds: int = 10  # between model retries
    context_messages: int = 12
    context_max_chars: int = 3000
    max_attempts: int = 4
    cooldown_seconds: int = 600  # after a manual reply in a chat
    rate_limit_per_hour: int = 12  # bot sends per chat per hour (loop / spam guard)
    dashboard_port: int = 18765
    lock_port: int = 18766
    token_file: str = os.path.join(ROOT, "whatsapp-bridge", "store", "agent_token.txt")
    bot_name: str = "Happy Bot"
    owner_name: str = "Himanshu sir"
    self_reminders: bool = True  # send reminders to your own WhatsApp chat
    quiet_hours: list = field(default_factory=list)  # e.g. [23, 7]


def load(path: str | None = None) -> Config:
    cfg = Config()
    path = path or os.environ.get("WHATSAPP_AGENT_CONFIG") or os.path.join(os.path.dirname(HERE), "config.toml")
    if os.path.exists(path):
        with open(path, "rb") as f:
            for k, v in tomllib.load(f).items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
    return cfg
