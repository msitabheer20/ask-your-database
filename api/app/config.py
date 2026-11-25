from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # The app only ever uses the read-only role.
    database_url: str = "postgresql://ayd_ro:ayd_ro@localhost:5455/ayd"
    # Owner role, for introspection and seeding. Never used to run generated SQL.
    admin_database_url: str = "postgresql://ayd:ayd@localhost:5455/ayd"

    google_api_key: str = ""
    openai_api_key: str = ""

    # Which provider drafts the candidates: "openai" or "gemini".
    drafter: str = "openai"
    # Overridable because model names change faster than this code does.
    gemini_model: str = "gemini-2.5-flash"
    openai_model: str = "gpt-5.4-mini"
    # How many candidates to draft per question. Odd, so a clean majority is
    # possible; 5 is enough for a 3-2 split to be visible without paying for
    # ten round trips.
    candidates: int = 5
    # Low temperature writes the same query five times, which proves nothing.
    # The candidates have to be drafted independently enough to disagree.
    candidate_temperature: float = 0.8
    request_timeout_seconds: float = 30.0

    # How much of the vote the winning answer needs. Raise it to show fewer
    # numbers and refuse more often.
    confidence_threshold: float = 0.6
    # Refuse rather than answering with verified=false, for the case where a
    # wrong number costs much more than no number.
    strict: bool = False
    # Ask which measure instead of guessing when a question ranks without
    # naming one. Off is a measurement switch, not a mode to run in.
    clarify: bool = True

    # Hard ceiling on what a generated query is allowed to return.
    max_rows: int = 5000
    # Plan-cost ceiling. Real queries here cost 400-1800; an accidental cross
    # join costs 6,000,000. 50k leaves room to grow without letting that run.
    max_cost: float = 50_000


settings = Settings()
