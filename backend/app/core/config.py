import os
from functools import lru_cache
from typing import List
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    APP_NAME: str = "CollegeBites"
    API_PREFIX: str = "/api/v1"
    COLLEGE_TIMEZONE: str = "Asia/Kolkata"
    PUBLIC_BASE_URL: str = "http://localhost:5173"
    PUBLIC_FRONTEND_URL: str = ""
    API_BASE_URL: str = "http://localhost:8000"

    DATABASE_URL: str = "postgresql+psycopg://postgres@127.0.0.1:5432/collegebites"
    DATABASE_URL_UNPOOLED: str = ""
    TEST_DATABASE_URL: str = "postgresql+psycopg://postgres@127.0.0.1:5432/collegebites_test"
    PAYMENT_PENDING_TIMEOUT_MINUTES: int = 30
    STOCK_RESERVATION_TTL_MINUTES: int = 5
    REFUND_MAX_RETRIES: int = 5
    REFUND_RETRY_BASE_SECONDS: int = 60
    DB_POOL_SIZE: int = 12
    DB_MAX_OVERFLOW: int = 18
    DB_POOL_TIMEOUT: int = 15
    DB_POOL_RECYCLE: int = 1800
    DB_CONNECT_TIMEOUT: int = 10
    DB_STATEMENT_TIMEOUT_MS: int = 30000
    DB_SERVERLESS_POOL_SIZE: int = 2
    DB_SERVERLESS_MAX_OVERFLOW: int = 3
    DB_SERVERLESS_NULLPOOL: bool = False

    REDIS_URL: str = "memory://"
    CACHE_ENABLED: bool = True
    CACHE_L1_MAX_ENTRIES: int = 1024
    CACHE_L1_MAX_TTL_SECONDS: float = 3.0
    REQUEST_TIMEOUT_SECONDS: float = 30.0
    LOG_FORMAT: str = "text"
    UVICORN_WORKERS: int = 4
    ANYIO_THREADPOOL_TOKENS: int = 100

    @model_validator(mode="after")
    def _apply_cloud_env_fallbacks(self) -> "Settings":
        # Map Vercel Marketplace Postgres / Upstash KV / Vercel URL variables when explicit overrides are unset
        cloud_db = os.environ.get("POSTGRES_URL") or os.environ.get("POSTGRES_PRISMA_URL") or os.environ.get("NEON_DATABASE_URL")
        if cloud_db and "127.0.0.1" in self.DATABASE_URL and not os.environ.get("DATABASE_URL"):
            self.DATABASE_URL = cloud_db
        cloud_redis = os.environ.get("KV_URL") or os.environ.get("UPSTASH_REDIS_URL")
        if cloud_redis and self.REDIS_URL == "memory://" and not os.environ.get("REDIS_URL"):
            self.REDIS_URL = cloud_redis
        vercel_host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL") or os.environ.get("VERCEL_URL")
        if vercel_host and "localhost" in self.PUBLIC_BASE_URL and not os.environ.get("PUBLIC_BASE_URL"):
            self.PUBLIC_BASE_URL = f"https://{vercel_host}"
        return self

    @property
    def public_frontend_url(self) -> str:
        explicit = self.PUBLIC_FRONTEND_URL.strip()
        if explicit:
            return explicit.rstrip("/")
        if os.environ.get("PUBLIC_BASE_URL"):
            return os.environ["PUBLIC_BASE_URL"].strip().rstrip("/")
        vercel_prod = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
        if vercel_prod:
            return f"https://{vercel_prod}".rstrip("/")
        return self.PUBLIC_BASE_URL.strip().rstrip("/")

    SECRET_KEY: str = "dev-only-change-me-collegebites-secret-key-at-least-64-characters-long"
    QR_SIGNING_SECRET: str = "dev-only-change-me-collegebites-qr-hmac-secret-at-least-64-characters"
    BACKUP_ENCRYPTION_KEY: str = ""
    CRON_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    PASSWORD_RESET_TOKEN_EXPIRY_MINUTES: int = 30
    PRIVILEGED_MFA_REQUIRED: bool = True
    MFA_CHALLENGE_EXPIRE_MINUTES: int = 5
    MFA_ISSUER: str = "CollegeBites"

    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    RAZORPAY_TEST_MODE: bool = True

    # Custom Dynamic UPI QR Payment System (completely independent of Razorpay)
    CUSTOM_QR_ENABLED: bool = False
    CUSTOM_QR_ENVIRONMENT: str = "sandbox"  # sandbox | live
    CUSTOM_QR_PROVIDER_NAME: str = "unconfigured"
    CUSTOM_QR_MERCHANT_ID: str = ""
    CUSTOM_QR_CLIENT_ID: str = ""
    CUSTOM_QR_CLIENT_SECRET: str = ""
    CUSTOM_QR_API_KEY: str = ""
    CUSTOM_QR_API_SECRET: str = ""
    CUSTOM_QR_WEBHOOK_SECRET: str = ""
    CUSTOM_QR_SIGNING_KEY: str = ""
    CUSTOM_QR_API_BASE_URL: str = ""
    CUSTOM_QR_CREATE_ENDPOINT: str = ""
    CUSTOM_QR_STATUS_ENDPOINT: str = ""
    CUSTOM_QR_REFUND_ENDPOINT: str = ""
    CUSTOM_QR_WEBHOOK_URL: str = ""
    CUSTOM_QR_CURRENCY: str = "INR"
    CUSTOM_QR_COUNTRY: str = "IN"
    CUSTOM_QR_QR_EXPIRY_MINUTES: int = 10
    CUSTOM_QR_HTTP_TIMEOUT_SECONDS: float = 15.0
    CUSTOM_QR_SUPPORTS_REFUNDS: bool = False
    CUSTOM_QR_SUPPORTS_SINGLE_USE: bool = True
    CUSTOM_QR_ALLOW_MOCK: bool = False

    EMAIL_PROVIDER: str = ""
    EMAIL_FAILOVER_ENABLED: bool = True
    EMAIL_OTP_ONLY: bool = True
    BREVO_API_KEY: str = ""
    BREVO_SENDER_EMAIL: str = ""
    BREVO_SENDER_NAME: str = "CollegeBites"
    OTP_SECRET: str = ""
    OTP_EXPIRY_MINUTES: int = 5
    OTP_MAX_ATTEMPTS: int = 5
    OTP_RESEND_COOLDOWN_SECONDS: int = 60
    OTP_MAX_PER_EMAIL_PER_HOUR: int = 6
    OTP_MAX_PER_IP_PER_HOUR: int = 150
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_SECURE: bool = False
    SMTP_FROM_EMAIL: str = "noreply@collegebites.edu"
    RESEND_API_KEY: str = ""
    SENDGRID_API_KEY: str = ""

    @property
    def effective_otp_secret(self) -> str:
        val = (self.OTP_SECRET or "").strip()
        if val:
            return val
        return self.SECRET_KEY

    @property
    def effective_brevo_sender_email(self) -> str:
        return (self.BREVO_SENDER_EMAIL or self.effective_smtp_from or "").strip()

    @property
    def effective_brevo_sender_name(self) -> str:
        return (self.BREVO_SENDER_NAME or "CollegeBites").strip() or "CollegeBites"

    @property
    def effective_smtp_user(self) -> str:
        return (self.SMTP_USER or self.SMTP_USERNAME or "").strip()

    @property
    def effective_smtp_from(self) -> str:
        if self.SMTP_FROM_EMAIL and self.SMTP_FROM_EMAIL != "noreply@collegebites.edu":
            return self.SMTP_FROM_EMAIL.strip()
        if "@" in self.effective_smtp_user:
            return self.effective_smtp_user
        return self.SMTP_FROM_EMAIL
    SMS_PROVIDER: str = "log"
    WHATSAPP_PROVIDER: str = "log"
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_FROM_NUMBER: str = ""
    TWILIO_WHATSAPP_FROM: str = ""
    SMS_WEBHOOK_URL: str = ""

    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_SUBJECT: str = "mailto:admin@collegebites.edu"

    NETWORK_PRINTER_ENABLED: bool = False
    DEFAULT_PRINTER_IP: str = "192.168.1.200"
    DEFAULT_PRINTER_PORT: int = 9100
    PRINT_WORKER_INTERVAL_SECONDS: int = 15

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8081"
    RATE_LIMIT_DEFAULT: str = "600/minute"
    RATE_LIMIT_READ_DEFAULT: str = "1200/minute"
    RATE_LIMIT_AUTH_LOGIN: str = "20/minute"
    RATE_LIMIT_ENABLED: bool = True

    @property
    def cors_origin_list(self) -> List[str]:
        origins = [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]
        for env_key in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL"):
            host = os.environ.get(env_key)
            if host:
                origin = f"https://{host}"
                if origin not in origins:
                    origins.append(origin)
        return origins

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"

    def validate_production_secrets(self) -> None:
        """Fail closed in production if insecure default signing secrets are still configured."""
        if not self.is_production:
            return
        if (
            not self.SECRET_KEY
            or self.SECRET_KEY.startswith("dev-only-")
            or len(self.SECRET_KEY.strip()) < 32
        ):
            raise RuntimeError(
                "SECRET_KEY must be set to a strong non-default secret (>= 32 chars) in production."
            )
        if (
            not self.QR_SIGNING_SECRET
            or self.QR_SIGNING_SECRET.startswith("dev-only-")
            or len(self.QR_SIGNING_SECRET.strip()) < 32
        ):
            raise RuntimeError(
                "QR_SIGNING_SECRET must be set to a strong non-default secret (>= 32 chars) in production."
            )
        if not self.CRON_SECRET or len(self.CRON_SECRET.strip()) < 32:
            raise RuntimeError("CRON_SECRET must be set to a strong secret (>= 32 chars) in production.")
        if not self.RAZORPAY_KEY_ID.strip().startswith("rzp_live_"):
            raise RuntimeError("RAZORPAY_KEY_ID must be a live Razorpay key in production.")
        if not self.RAZORPAY_KEY_SECRET.strip() or not self.RAZORPAY_WEBHOOK_SECRET.strip():
            raise RuntimeError(
                "RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET must be configured in production."
            )
        if self.RAZORPAY_TEST_MODE:
            raise RuntimeError("RAZORPAY_TEST_MODE must be false in production.")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
