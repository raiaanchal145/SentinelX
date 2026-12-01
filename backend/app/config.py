from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "dev" (default, local/college-project use) or anything else (e.g.
    # "production", "staging") -- controls whether the hardcoded
    # secret_key default below is allowed. See _require_secret_key_in_non_dev.
    env: str = "dev"

    database_url: str = (
        "postgresql+asyncpg://sentinelx:sentinelx_dev_pw@postgres:5432/sentinelx"
    )

    # Used to sign login tokens. Fine as a default for a college project running
    # only on localhost -- if this were a real product, every teammate would set
    # their own random value in their own .env instead. Outside ENV=dev this
    # default is refused at startup; see _require_secret_key_in_non_dev.
    secret_key: str = "sentinelx-dev-secret-change-me"
    access_token_expire_minutes: int = 60 * 12  # 12 hours

    # SMTP settings for sending email-verification codes at registration.
    # Left blank by default -- set these in backend/.env (see SMTP_USER /
    # SMTP_PASSWORD). When blank, the backend just prints the code to the
    # server console instead of emailing it, so registration still works
    # during local development before SMTP is configured.
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_name: str = "SentinelX"

    # Base URL of the deployed frontend -- used to build the link inside
    # invitation emails ({frontend_url}/accept-invite?token=...). The dev
    # default matches Vite's default port, same as CORS in app/main.py.
    # The dev launcher's share mode (npm run dev:share) overrides this for
    # one session only (LAN IP or tunnel URL) so emailed invitation links
    # open from other devices -- see README "Sharing the dev environment".
    frontend_url: str = "http://localhost:5173"

    # Comma-separated extra CORS origins for dev sharing ONLY, e.g.
    # "http://192.168.1.20:5173,https://random-name.trycloudflare.com".
    # Set by the dev launcher (npm run dev:share) for that session alone;
    # never set it permanently and never use "*" -- main.py only applies
    # these when ENV=dev and always keeps the localhost origin allowed.
    dev_share_origins: str = ""

    # Redis used by the background worker (docs/DECISIONS.md -- Arq over
    # RQ). The docker-compose default matches the launcher's container;
    # the worker and the API's enqueue pool both connect here, and the
    # worker prints a clear startup error if this is unreachable.
    redis_url: str = "redis://localhost:6379/0"

    # Event ingestion (P07, docs/API_CONTRACT.md "Event ingestion").
    # Fixed-window per-key rate limit, enforced in Redis (one bucket per
    # api_keys.id per calendar minute).
    events_rate_limit_per_minute: int = 600
    # Ingestion request limits: a batch is at most 500 events and the
    # whole request body at most 1 MiB (checked before parsing).
    events_max_batch_size: int = 500
    events_max_request_bytes: int = 1_048_576

    # Evidence uploads (P15, docs/API_CONTRACT.md "Evidence"). Files
    # live OUTSIDE the web root under a per-organization directory (the
    # path never derives from the uploaded filename); override both in
    # backend/.env for a real deployment.
    evidence_storage_dir: str = "data/evidence"
    evidence_max_upload_mb: int = 10

    # AI analysis (AI SOC Analyst milestone). The provider is called
    # with plain httpx against the OpenAI chat-completions schema -- no
    # SDK (docs/DECISIONS.md, provider decision). A blank openai_api_key
    # means AI is UNAVAILABLE: every triage falls back to the
    # deterministic rule-based summary and nothing ever calls the
    # network. Tests always use the fake provider and never read these.
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_request_timeout_seconds: float = 30.0
    ai_max_retries: int = 2  # after the first attempt fails w/ 429/5xx/timeout
    ai_max_output_tokens: int = 800
    # Cost caps applied when the organization has no explicit cap set
    # (organization_settings.ai_*_cost_cap_usd IS NULL). Deliberately
    # modest: a missing cap must never mean "spend freely".
    ai_default_daily_cost_cap_usd: float = 2.0
    ai_default_monthly_cost_cap_usd: float = 10.0
    # Character budget for the untrusted-data block built from alert
    # events/logs -- truncation keeps one alert from eating the context
    # window (and the budget) with a log flood.
    ai_data_block_max_chars: int = 12_000


DEFAULT_SECRET_KEY = "sentinelx-dev-secret-change-me"
MIN_SECRET_KEY_LENGTH = 32


def _require_secret_key_in_non_dev(settings: "Settings") -> None:
    """
    The hardcoded secret_key default above is only safe on localhost, where
    ENV defaults to "dev". Anywhere else (ENV=production, staging, ...) a
    real SECRET_KEY must be set in the environment/.env, or every login
    token this server issues could be forged by anyone who reads this
    source file. Fails fast at import time rather than silently signing
    tokens with a public default.

    S9: also refuses a custom-but-weak key (shorter than
    MIN_SECRET_KEY_LENGTH) -- swapping the well-known default for a short
    guessable string would otherwise satisfy the old check while still
    being brute-forceable.
    """
    if settings.env.lower() == "dev":
        return
    if (
        not settings.secret_key
        or settings.secret_key == DEFAULT_SECRET_KEY
        or len(settings.secret_key) < MIN_SECRET_KEY_LENGTH
    ):
        raise RuntimeError(
            "SECRET_KEY must be set to a real, private value of at least "
            f"{MIN_SECRET_KEY_LENGTH} characters when ENV is not 'dev' "
            "(current ENV=" + repr(settings.env) + "). Set SECRET_KEY in the "
            "environment or backend/.env before starting the server."
        )


def _require_https_frontend_url_in_prod(settings: "Settings") -> None:
    """
    FRONTEND_URL is embedded in emailed links (invitation accept,
    password reset) -- see app/invite_service.build_invite_link and
    CONVENTIONS.md "Configuration and URLs". Serving those over plain
    HTTP in a real deployment would send session-bearing tokens (an
    invite/reset token in the query string) across the network in the
    clear. Only checked for ENV=="prod" specifically (not every non-dev
    value like "staging"), matching the S9 prompt's own wording -- a
    staging environment behind a dev-only HTTP tunnel is a judgment call
    left to whoever runs one, not something this guard should block.
    """
    if settings.env.lower() != "prod":
        return
    if settings.frontend_url.lower().startswith("http://"):
        raise RuntimeError(
            "FRONTEND_URL must be an https:// URL when ENV=prod (current "
            "FRONTEND_URL=" + repr(settings.frontend_url) + "). Emailed "
            "invite/reset links must never carry their tokens over plain "
            "HTTP outside local development."
        )


settings = Settings()
_require_secret_key_in_non_dev(settings)
_require_https_frontend_url_in_prod(settings)
