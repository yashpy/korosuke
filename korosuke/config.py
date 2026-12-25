from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="KOROSUKE_", extra="ignore")

    agent_name: str = "Korosuke"
    wake_aliases: str = ""  # comma separated extra spellings
    ollama_url: str = "http://localhost:11434"
    llm_model: str = "qwen2.5:7b"
    embed_model: str = "nomic-embed-text"
    llm_timeout: float = 60.0
    home: Path = Path.home() / ".korosuke"

    semantic_weight: float = 0.6
    intent_threshold: float = 0.55
    intent_margin: float = 0.05

    dry_run: bool = False

    # voice (step 2)
    stt_model: str = "base.en"  # tiny.en | base.en | small.en (bigger = more accurate, slower)
    tts_voice: str = ""  # macOS voice name, e.g. Samantha; empty = system default
    tts_rate: int = 190
    speak: bool = True
    ptt_key: str = "alt_r"  # talk key: alt_r (right Option), cmd_r, ctrl_r, f5 ...
    listen_mode: str = "continuous"  # continuous = always listening for "Korosuke …" | key = only on tap/click
    require_wake_word: bool = False  # False = clear commands ("open whatsapp …") work without saying "Korosuke"
    follow_up_seconds: float = 8.0  # after the wake word or an answer, talk without saying the name again
    talk_mode: str = "toggle"  # toggle = tap to start, tap to stop | hold = hold while speaking
    input_device: str = "auto"  # auto = MacBook mic | default = system input | or part of a mic's name
    auto_stop_silence: float = 1.5  # seconds of quiet that end a recording (0 = only the key/menu stops it)

    # email (step 3)
    email_app: str = "auto"  # auto | outlook | mail | outlook_web | gmail_web
    user_name: str = ""  # signature; empty = no name added
    use_mac_contacts: bool = True  # look names up in Contacts.app (asks permission once)
    confirm_timeout: float = 300.0  # seconds a draft waits for "send" before it is dropped

    # whatsapp / clipboard
    whatsapp_auto_send: bool = True  # send by itself after a short "say cancel to stop" pause (saved contacts only)
    auto_send_delay: float = 3.0  # seconds you have to say "cancel"
    default_country_code: str = ""  # e.g. 1 (US) or 91 (India): added to numbers saved without +
    snippets_dir: Path = Path.home() / "Documents" / "Korosuke" / "snippets"

    # gmail (step 4)
    unread_per_account: int = 15
    use_apple_mail: bool = True  # read unread mail from Mail.app accounts (no Google Cloud needed)

    @property
    def google_dir(self) -> Path:
        return self.home / "google"

    @property
    def wake_alias_list(self) -> list[str]:
        return [a.strip() for a in self.wake_aliases.split(",") if a.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
