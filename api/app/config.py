from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # The app only ever uses the read-only role.
    database_url: str = "postgresql://ayd_ro:ayd_ro@localhost:5455/ayd"
    # Owner role, for introspection and seeding. Never used to run generated SQL.
    admin_database_url: str = "postgresql://ayd:ayd@localhost:5455/ayd"

    google_api_key: str = ""
    openai_api_key: str = ""

    # Hard ceiling on what a generated query is allowed to return.
    max_rows: int = 5000
    # Plan-cost ceiling. Real queries here cost 400-1800; an accidental cross
    # join costs 6,000,000. 50k leaves room to grow without letting that run.
    max_cost: float = 50_000


settings = Settings()
