from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    database_url: str
    jwt_secret: str
    access_token_minutes: int = 15
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "Snip <no-reply@snip.local>"
    otp_minutes: int = 10
    otp_max_attempts: int = 5
    otp_resend_seconds: int = 30
    app_url: str = "http://localhost:5173"   # links in emails point here

settings = Settings()