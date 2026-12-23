from app.config import Settings


def url(raw: str) -> str:
    return Settings(_env_file=None, database_url=raw).database_url


def test_plain_postgres_urls_get_the_async_driver():
    assert url("postgres://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
    assert url("postgresql://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"


def test_neon_style_query_is_made_asyncpg_compatible():
    got = url("postgresql://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require")
    assert got == "postgresql+asyncpg://u:p@ep-x.neon.tech/db?ssl=require"


def test_sqlite_urls_are_untouched():
    assert url("sqlite+aiosqlite:///./x.db") == "sqlite+aiosqlite:///./x.db"


def test_llm_fallbacks_parsing():
    assert Settings(
        database_url="sqlite+aiosqlite://", llm_model_fallbacks=" a:free, ,b:free "
    ).llm_fallbacks == [
        "a:free",
        "b:free",
    ]
    assert Settings(_env_file=None, database_url="sqlite+aiosqlite://").llm_fallbacks == []


def test_llm_extra_body_is_validated_json_object():
    import pytest

    ok = Settings(
        _env_file=None,
        database_url="sqlite+aiosqlite://",
        llm_extra_body='{"thinking": {"type": "disabled"}}',
    )
    assert ok.llm_extra_body_dict == {"thinking": {"type": "disabled"}}
    assert Settings(_env_file=None, database_url="sqlite+aiosqlite://").llm_extra_body_dict == {}
    for bad in ["{not json", "[1, 2]", '"text"']:
        with pytest.raises(ValueError):
            Settings(_env_file=None, database_url="sqlite+aiosqlite://", llm_extra_body=bad)
