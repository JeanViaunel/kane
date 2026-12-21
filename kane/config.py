"""Settings, read once from environment variables. See .env.example for every variable."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field

# Values that are published in this repository (old defaults and the .env.example placeholders): never real secrets.
PLACEHOLDER_SECRETS = frozenset({"dev-only-secret-change-me", "change-me-to-a-long-random-string",
                                 "dev-verify-token", "pick-any-random-string", "test-secret"})
MIN_SECRET_CHARS = 32
# Stands in for a missing APP_SECRET so nothing is ever signed with a known value. It changes at every start,
# and outside development the app refuses to start without a real one (startup_problems).
_EPHEMERAL_SECRET = secrets.token_hex(32)


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    v = os.environ.get(name)
    return float(v) if v else default


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", "postgresql://kane@localhost:5432/kane"))
    public_base_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/"))
    # KANE_DEV=true is for a laptop: it lets the app start without a real APP_SECRET. Never set it on a server.
    dev_mode: bool = field(default_factory=lambda: _bool("KANE_DEV", False))
    # Signs the data links, the admin session and the delete records. No default: see startup_problems().
    app_secret: str = field(default_factory=lambda: os.environ.get("APP_SECRET") or _EPHEMERAL_SECRET)

    # WhatsApp Cloud API (Meta)
    # Empty = Meta's webhook check (GET) is refused. The webhook itself (POST) always needs WHATSAPP_APP_SECRET.
    wa_verify_token: str = field(default_factory=lambda: os.environ.get("WHATSAPP_VERIFY_TOKEN", ""))
    wa_app_secret: str = field(default_factory=lambda: os.environ.get("WHATSAPP_APP_SECRET", ""))
    wa_access_token: str = field(default_factory=lambda: os.environ.get("WHATSAPP_ACCESS_TOKEN", ""))
    wa_phone_number_id: str = field(default_factory=lambda: os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""))
    wa_graph_version: str = field(default_factory=lambda: os.environ.get("WHATSAPP_GRAPH_VERSION", "v23.0"))
    # log = store and print outbound messages, never call Meta (default, safe for dev and tests)
    # live = send through the Cloud API
    wa_send_mode: str = field(default_factory=lambda: os.environ.get("WHATSAPP_SEND_MODE", "log"))
    # Comma-separated E.164 numbers allowed to use the service. Empty = nobody, * = everyone (same rule as Telegram).
    # For the pilot, list the 20 sellers so a stranger who finds the number gets a polite "not yet".
    allowed_numbers: str = field(default_factory=lambda: os.environ.get("ALLOWED_NUMBERS", ""))

    # Telegram bot (optional). Empty token = off. Allowed ids: comma-separated, empty = nobody, * = everyone.
    telegram_bot_token: str = field(default_factory=lambda: os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    allowed_telegram_ids: str = field(default_factory=lambda: os.environ.get("ALLOWED_TELEGRAM_IDS", ""))

    # SMS through Twilio (optional). Off until all three are set. ALLOWED_NUMBERS applies here too.
    twilio_account_sid: str = field(default_factory=lambda: os.environ.get("TWILIO_ACCOUNT_SID", ""))
    twilio_auth_token: str = field(default_factory=lambda: os.environ.get("TWILIO_AUTH_TOKEN", ""))
    twilio_from_number: str = field(default_factory=lambda: os.environ.get("TWILIO_FROM_NUMBER", ""))
    # Replies a model writes freely (small talk, DeepSeek mode). Off on WhatsApp: its business rules do not allow
    # open chat with a model, and a ban there takes the channel down. Other channels are not affected.
    smalltalk_on_whatsapp: bool = field(default_factory=lambda: _bool("SMALLTALK_ON_WHATSAPP", False))
    # The commit the running image was built from (set by deploy/common/update.sh through the Dockerfile).
    commit: str = field(default_factory=lambda: os.environ.get("KANE_COMMIT", "") or "unknown")
    # Known names and phone numbers are replaced by stand-ins in what goes to the model provider. See kane/masking.py.
    mask_names: bool = field(default_factory=lambda: _bool("MASK_NAMES", True))
    # SMS sender numbers can be forged. Off unless switched on, even with the Twilio values set. See kane/smscode.py.
    sms_enabled: bool = field(default_factory=lambda: _bool("SMS_ENABLED", False))
    sms_poll_seconds: float = field(default_factory=lambda: _float("SMS_POLL_SECONDS", 5.0))
    sms_part_cost_usd: float = field(default_factory=lambda: _float("SMS_PART_COST_USD", 0.0))

    # Chat page at /test, home network only (testpage.py)
    test_page_enabled: bool = field(default_factory=lambda: _bool("TEST_PAGE_ENABLED", False))

    # Parser (§9, §15.1)
    parser_mode: str = field(default_factory=lambda: os.environ.get("PARSER_MODE", "claude"))  # claude | deepseek | rules
    parser_model: str = field(default_factory=lambda: os.environ.get("PARSER_MODEL", "claude-haiku-5-5"))
    parser_escalation_model: str = field(default_factory=lambda: os.environ.get("PARSER_ESCALATION_MODEL", "claude-sonnet-5-5"))
    parser_effort: str = field(default_factory=lambda: os.environ.get("PARSER_EFFORT", "low"))
    anthropic_api_key: str = field(default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY", ""))
    deepseek_api_key: str = field(default_factory=lambda: os.environ.get("DEEPSEEK_API_KEY", ""))
    deepseek_model: str = field(default_factory=lambda: os.environ.get("DEEPSEEK_MODEL") or "deepseek-flash")
    deepseek_escalation_model: str = field(default_factory=lambda: os.environ.get("DEEPSEEK_ESCALATION_MODEL") or "deepseek-v4-pro")
    deepseek_effort: str = field(default_factory=lambda: os.environ.get("DEEPSEEK_EFFORT") or "low")  # none | low | high | max

    # Voice notes (§4.3). Empty key = voice notes get a polite "please type it" reply.
    assemblyai_api_key: str = field(default_factory=lambda: os.environ.get("ASSEMBLYAI_API_KEY", ""))
    assemblyai_speech_model: str = field(default_factory=lambda: os.environ.get("ASSEMBLYAI_SPEECH_MODEL", ""))
    # Empty = let the service detect the language of each note.
    assemblyai_language_code: str = field(default_factory=lambda: os.environ.get("ASSEMBLYAI_LANGUAGE_CODE", "").strip())

    # Guardrails: past this much model spend in a Haiti day, the built-in rules parser takes over until midnight
    # there, and the operator gets an alert. With the defaults this limit (1 USD) is reached long before
    # DAILY_SPEND_CAP_USD (10 USD) below; set it to 0 to keep only the cap.
    daily_llm_budget_usd: float = field(default_factory=lambda: _float("DAILY_LLM_BUDGET_USD", 1.0))
    max_message_chars: int = field(default_factory=lambda: int(os.environ.get("MAX_MESSAGE_CHARS") or 800))

    # Voice notes in Kreyòl, French and English through OpenAI. Goes before AssemblyAI and DeepSeek when set.
    openai_api_key: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    openai_transcribe_model: str = field(default_factory=lambda: os.environ.get("OPENAI_TRANSCRIBE_MODEL", "gpt-transcribe"))

    # Voice notes in English through DeepSeek's speech API (needs DEEPSEEK_API_KEY). It doesn't know Kreyòl.
    deepseek_voice: bool = field(default_factory=lambda: _bool("DEEPSEEK_VOICE", False))

    # Money
    usd_htg_rate: float = field(default_factory=lambda: _float("USD_HTG_RATE", 131.0))
    wa_reply_cost_usd: float = field(default_factory=lambda: _float("WHATSAPP_REPLY_COST_USD", 0.0113))
    wa_free_replies_per_month: int = field(default_factory=lambda: int(os.environ.get("WHATSAPP_FREE_REPLIES_PER_MONTH", "1000")))

    # Behaviour
    scheduler_enabled: bool = field(default_factory=lambda: _bool("SCHEDULER_ENABLED", True))
    quiet_offer_enabled: bool = field(default_factory=lambda: _bool("QUIET_OFFER_ENABLED", False))  # §23.1: everyone stays in confirm
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.environ.get("RATE_LIMIT_PER_MINUTE", "30")))
    rate_limit_per_day: int = field(default_factory=lambda: int(os.environ.get("RATE_LIMIT_PER_DAY", "500")))
    export_link_hours: int = field(default_factory=lambda: int(os.environ.get("EXPORT_LINK_HOURS", "24")))
    # How long the backups keep a deleted notebook, in days: what the privacy page and the delete question tell
    # sellers. It must match KEEP_DAILY / KEEP_WEEKLY / KEEP_MONTHLY in /opt/kane/backup.env (the defaults there,
    # 14 daily + 8 weekly + 6 monthly, reach back about 190 days). 0 = there are no backups.
    backup_retention_days: int = field(default_factory=lambda: int(os.environ.get("BACKUP_RETENTION_DAYS") or 190))

    # Sign-up (access.py). allowlist = ALLOWED_NUMBERS / ALLOWED_TELEGRAM_IDS only (an empty list = nobody);
    # invite = listed people plus anyone with a valid invite code; open = anyone, up to SIGNUP_DAILY_CAP new a day.
    # The admin page can change both; its choice wins over these defaults.
    signup_mode: str = field(default_factory=lambda: os.environ.get("SIGNUP_MODE", "allowlist"))
    signup_daily_cap: int = field(default_factory=lambda: int(os.environ.get("SIGNUP_DAILY_CAP", "20")))
    # For the share links shown with each invite code. Digits only, with country code (wa.me), and the bot's username.
    whatsapp_display_number: str = field(default_factory=lambda: os.environ.get("WHATSAPP_DISPLAY_NUMBER", ""))
    telegram_bot_username: str = field(default_factory=lambda: os.environ.get("TELEGRAM_BOT_USERNAME", "").lstrip("@"))

    # Monitoring (metrics.py, ops.py). Alerts, the daily digest and the ops commands go to this Telegram chat
    # (send /id to the bot to get it). Empty = alerts are only written to the log.
    ops_telegram_chat_id: str = field(default_factory=lambda: os.environ.get("OPS_TELEGRAM_CHAT_ID", ""))
    ops_timezone: str = field(default_factory=lambda: os.environ.get("OPS_TIMEZONE", "Asia/Taipei"))
    ops_digest_time: str = field(default_factory=lambda: os.environ.get("OPS_DIGEST_TIME", "08:00"))
    metrics_timezone: str = field(default_factory=lambda: os.environ.get("METRICS_TIMEZONE", "America/Port-au-Prince"))
    # Dead-man check (healthchecks.io or similar): pinged every 5 minutes while the scheduler works.
    heartbeat_url: str = field(default_factory=lambda: os.environ.get("HEARTBEAT_URL", ""))
    # Model spend guards, in US dollars per day. Past the seller cap that seller uses the rules parser until
    # midnight in Haiti; past the global cap everyone does, and you get an alert.
    daily_spend_cap_usd: float = field(default_factory=lambda: _float("DAILY_SPEND_CAP_USD", 10.0))
    seller_daily_spend_cap_usd: float = field(default_factory=lambda: _float("SELLER_DAILY_SPEND_CAP_USD", 0.5))
    admin_session_hours: int = field(default_factory=lambda: int(os.environ.get("ADMIN_SESSION_HOURS", "12")))

    @property
    def allowed(self) -> set[str]:
        return {n.strip() for n in self.allowed_numbers.split(",") if n.strip()}

    @property
    def allowed_telegram(self) -> set[str]:
        return {n.strip() for n in self.allowed_telegram_ids.split(",") if n.strip()}


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def startup_problems(s: Settings | None = None) -> list[str]:
    """Why the app must not start with these settings. Empty list = fine. Checked when the server starts."""
    s = s or get_settings()
    problems: list[str] = []
    if s.dev_mode:
        return problems
    secret = os.environ.get("APP_SECRET", "")
    if len(secret) < MIN_SECRET_CHARS or secret in PLACEHOLDER_SECRETS:
        problems.append(f"APP_SECRET must be a random string of at least {MIN_SECRET_CHARS} characters "
                        "(deploy/common/make-env.sh writes one; for a laptop set KANE_DEV=true instead)")
    if s.wa_verify_token in PLACEHOLDER_SECRETS:
        problems.append("WHATSAPP_VERIFY_TOKEN is a placeholder from the examples: use a random string or leave it empty")
    if s.wa_send_mode == "live" and not s.wa_app_secret:
        problems.append("WHATSAPP_SEND_MODE=live needs WHATSAPP_APP_SECRET, or every webhook call is refused")
    return problems


def reset_settings() -> None:
    """Tests change environment variables and call this."""
    global _settings
    _settings = None
