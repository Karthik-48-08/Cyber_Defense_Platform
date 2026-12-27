from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # NOTE: pydantic-settings reads .env relative to CWD at import time.
    # These defaults are the source of truth if .env is missing/stale (gotcha #8).
    SERVICE_NAME: str = "threat-intel-service"
    SERVICE_PORT: int = 8009

    DATABASE_URL: str = "postgresql+asyncpg://aegis:aegis_dev_password@localhost:5432/aegis"
    REDIS_URL: str = "redis://localhost:6379"

    # AlienVault OTX
    OTX_API_KEY: str = ""  # set in .env — free tier key from otx.alienvault.com
    OTX_BASE_URL: str = "https://otx.alienvault.com/api/v1"

    # abuse.ch — Feodo Tracker stays keyless; URLhaus now requires a free Auth-Key
    # (get one at https://auth.abuse.ch/)
    ABUSECH_FEODO_URL: str = "https://feodotracker.abuse.ch/downloads/ipblocklist.json"
    ABUSECH_URLHAUS_URL: str = "https://urlhaus-api.abuse.ch/v1/urls/recent/"
    ABUSECH_AUTH_KEY: str = "34394b20c4ca641d737a5b85a24361a7ee8299df0d2d547e"

    # Polling / caching
    POLL_INTERVAL_SECONDS: int = 3600
    CACHE_TTL_SECONDS: int = 900

    GATEWAY_URL: str = "http://localhost:8000"
    DETECTION_ENGINE_URL: str = "http://localhost:8004"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()