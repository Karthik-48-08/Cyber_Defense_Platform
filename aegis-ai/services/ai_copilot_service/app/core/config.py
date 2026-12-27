from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://aegis:aegis_dev_password@localhost:5432/aegis"

    DETECTION_ENGINE_URL: str = "http://localhost:8004"
    THREAT_INTEL_URL: str = "http://localhost:8009"
    AGENT_ORCHESTRATOR_URL: str = "http://localhost:8005"
    THREAT_DEFENSE_URL: str = "http://localhost:8006"
    TIMELINE_GRAPH_URL: str = "http://localhost:8007"
    ASSET_DISCOVERY_URL: str = "http://localhost:8001"

    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.2"
    LLM_ENABLED: bool = True
    LLM_TIMEOUT_SECONDS: int = 30

    MAX_ALERTS_CONTEXT: int = 20
    MAX_INCIDENTS_CONTEXT: int = 10
    MAX_HISTORY_MESSAGES: int = 20

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
