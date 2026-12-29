"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Database — accepts a standard postgresql:// URL and auto-converts for async
    database_url: str = "postgresql://rubinscout:rubinscout@localhost:5432/rubinscout"

    # ALeRCE (enrichment layer: light curves and ML classifications)
    alerce_api_url: str = "https://api.alerce.online"
    alerce_kafka_bootstrap: str = ""
    alerce_kafka_username: str = ""
    alerce_kafka_password: str = ""
    alerce_kafka_group_id: str = "rubin-scout-consumer"

    # TNS (primary discovery feed: IAU Transient Name Server)
    # ALL credentials come from environment variables. Never hardcode.
    # User credentials (for CSV downloads, works after account approval):
    tns_user_id: int = 0
    tns_user_name: str = ""
    # Bot credentials (for API searches, created inside TNS account):
    tns_api_key: str = ""
    tns_bot_id: int = 0
    tns_bot_name: str = ""

    # Pitt-Google
    pittgoogle_project_id: str = "ardent-cycling-243415"

    # App
    app_env: str = "development"
    app_port: int = 8000
    app_host: str = "0.0.0.0"
    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    log_level: str = "INFO"

    # How many reverse proxies sit between the internet and this app, i.e. how
    # many right-most X-Forwarded-For entries were added by infrastructure we
    # trust. 0 (the default) ignores X-Forwarded-For entirely and keys rate
    # limits on the socket peer -- spoof-proof, but behind a proxy every visitor
    # then looks like the proxy. Set it only after checking, with
    # GET /api/health/client-ip, what your host actually sends. See
    # app.security.client_ip.
    trusted_proxy_hops: int = 0

    # Chat assistant (POST /api/ask) spend controls. ASK_ENABLED=false switches the
    # model path off; ASK_DAILY_LIMIT caps accepted questions per UTC day. The
    # counter is in memory: it resets on restart (see app/ask_limits.py).
    ask_enabled: bool = True
    ask_daily_limit: int = 300

    # Ingestion
    ingestion_interval_seconds: int = 900
    ingestion_lookback_days: int = 30
    min_classification_probability: float = 0.5

    # Rubin ingestion pauses while the database is at or above this size, so one
    # busy night cannot fill the 500 MB Supabase free plan and take the whole site
    # down. Counted in MiB, as Supabase does. Supabase adds up every database on
    # the server and this measures only ours, so its figure is slightly higher.
    lsst_storage_limit_mb: int = 420

    # SIMBAD TAP host for the cross-match step and the planner:
    # simbad.cds.unistra.fr or simbad.harvard.edu; whichever is NOT chosen
    # here is the fallback when the chosen one stops answering.
    simbad_server: str = "simbad.cds.unistra.fr"

    # Notifications
    slack_webhook_url: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    notification_from_email: str = "alerts@rubinscout.dev"

    # Security
    # Admin API key for write endpoints (seed, subscriptions).
    # Generate with: python -c "import secrets; print(secrets.token_urlsafe(32))"
    # Leave empty in development to allow unrestricted access.
    admin_api_key: str = ""

    @property
    def async_database_url(self) -> str:
        """Convert standard postgresql:// to asyncpg driver URL."""
        url = self.database_url
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url

    @property
    def sync_database_url(self) -> str:
        """Ensure standard postgresql:// for sync connections."""
        url = self.database_url
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        if "+asyncpg" in url:
            url = url.replace("+asyncpg", "")
        return url

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",")]

    @property
    def has_tns_user(self) -> bool:
        """Check if TNS user credentials are configured."""
        return self.tns_user_id > 0 and bool(self.tns_user_name)

    @property
    def has_tns_bot(self) -> bool:
        """Check if TNS bot credentials are configured."""
        return self.tns_bot_id > 0 and bool(self.tns_bot_name) and bool(self.tns_api_key)

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


@lru_cache
def get_settings() -> Settings:
    return Settings()
