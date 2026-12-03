from app.auth import create_access_token, decode_access_token, hash_password, verify_password
from app.config import Settings


def test_standard_postgres_url_uses_psycopg3_driver():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:password@db.example/app?sslmode=require",
    )
    assert settings.database_url == "postgresql+psycopg://user:password@db.example/app?sslmode=require"


def test_password_hash_round_trip():
    stored = hash_password("secret")
    assert verify_password("secret", stored)
    assert not verify_password("wrong", stored)


def test_jwt_contains_identity_and_role():
    claims = decode_access_token(create_access_token("suraj", "Admin"))
    assert claims == {"username": "suraj", "role": "Admin"}


def test_production_settings_reject_development_secret():
    try:
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql://user:pass@db.example/app",
            jwt_secret="change-this-development-secret",
            ai_api_key="provider-key",
            cors_origins="https://app.example",
        )
    except ValueError as error:
        assert "JWT_SECRET" in str(error)
    else:
        raise AssertionError("Production must reject the development JWT secret")


def test_production_settings_require_explicit_cors_origins():
    try:
        Settings(
            _env_file=None,
            app_env="production",
            database_url="postgresql://user:pass@db.example/app",
            jwt_secret="a-unique-production-secret-with-more-than-32-chars",
            ai_api_key="provider-key",
            cors_origins="*",
        )
    except ValueError as error:
        assert "CORS_ORIGINS" in str(error)
    else:
        raise AssertionError("Production must reject wildcard CORS")