"""Tests for ``lae.settings``."""

import pydantic
import pytest

from lae.labels.langtags import AAT_LANGUAGE_TAGS
from lae.settings import Settings, get_settings

FIELDS = (
    "env",
    "database_url",
    "qlever_url",
    "qlever_update_url",
    "qlever_access_token",
    "qlever_data_dir",
    "qlever_rebuild_ports",
    "qlever_rebuild_host",
    "qlever_rebuild_disk_factor",
    "qlever_rebuild_export_workers",
    "search_facet_slots",
    "db_pool_size",
    "db_max_overflow",
    "db_pool_timeout",
    "sync_metrics_host",
    "sync_metrics_port",
    "base_uri",
    "context_version",
    "label_language",
    "draft_ttl_days",
    "merge_referrer_limit",
    "batch_record_limit",
    "import_max_bytes",
    "import_max_record_bytes",
    "draft_validation_interval_seconds",
    "draft_validation_quiet_seconds",
    "draft_validation_batch",
    "draft_validation_max_age_hours",
    "api_host",
    "api_port",
    "log_level",
    "crdt_ws_url",
    "crdt_ws_host",
    "crdt_ws_port",
    "crdt_room_idle_seconds",
    "allowed_origins",
    "egress_allow",
    "egress_deny",
    "metrics_token",
    "trusted_proxies",
    "internal_token",
    "oidc_issuer",
    "oidc_client_id",
    "oidc_client_secret",
    "github_client_id",
    "github_client_secret",
    "github_allowed_orgs",
    "github_allowed_users",
    "session_secret",
    "dev_user",
    "reader_assets_dir",
    "vocab_shapes_file",
    "sidecar_dir",
    "backup_stanza",
    "backup_command",
    "backup_restore_command",
    "backup_config",
    "backup_pg_bin_dir",
    "backup_scratch_dir",
    "backup_verify_port",
    "backup_timeout_seconds",
    "backup_verify_timeout_seconds",
)

SECRETS = (
    "qlever_access_token",
    "metrics_token",
    "internal_token",
    "oidc_client_secret",
    "github_client_secret",
    "session_secret",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Remove every ``LAE_*`` variable that maps to a settings field."""
    for field in FIELDS:
        monkeypatch.delenv(f"LAE_{field.upper()}", raising=False)
    return monkeypatch


def test_fields_are_exactly_the_specified_ones() -> None:
    assert set(Settings.model_fields) == set(FIELDS)


def test_defaults(clean_env: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert settings.env == "development"
    assert settings.database_url == "postgresql+asyncpg://localhost:5432/lae"
    assert settings.qlever_url is None
    assert settings.qlever_update_url is None
    assert settings.sync_metrics_host == "127.0.0.1"
    assert settings.sync_metrics_port is None
    assert settings.base_uri == "http://localhost:8000/id/"
    assert settings.import_max_bytes == 50 * 1024 * 1024
    assert settings.import_max_record_bytes == 1024 * 1024
    assert settings.context_version == 1
    assert settings.label_language == "en"
    assert settings.draft_ttl_days == 5
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.qlever_rebuild_export_workers is None  # half the CPUs, lae.sync.rebuild
    assert settings.search_facet_slots == 4  # a third of the 14 threads of deploy/Qleverfile
    # Three processes have a pool (api, crdt-ws, scheduler); together they stay below the 97
    # connections a stock PostgreSQL gives ordinary users (max_connections 100, 3 reserved).
    assert (settings.db_pool_size, settings.db_max_overflow) == (10, 15)
    assert 3 * (settings.db_pool_size + settings.db_max_overflow) <= 80
    assert settings.db_pool_timeout == 10.0
    assert settings.log_level == "info"
    assert settings.crdt_ws_url == "http://crdt-ws:8001"
    assert settings.oidc_issuer is None
    assert settings.oidc_client_id is None
    assert settings.github_client_id is None
    assert settings.github_allowed_orgs == []
    assert settings.github_allowed_users == []
    assert settings.allowed_origins == []
    assert settings.dev_user is None
    assert settings.reader_assets_dir is None
    assert settings.vocab_shapes_file is None
    for secret in SECRETS:
        assert getattr(settings, secret) is None


def test_reads_lae_prefixed_environment(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("LAE_ENV", "production")
    clean_env.setenv("LAE_DATABASE_URL", "postgresql+asyncpg://localhost:5432/lae_i3")
    clean_env.setenv("LAE_QLEVER_URL", "http://localhost:7003")
    clean_env.setenv("LAE_QLEVER_UPDATE_URL", "http://localhost:7003")
    clean_env.setenv("LAE_BASE_URI", "https://example.org/id/")
    clean_env.setenv("LAE_CONTEXT_VERSION", "2")
    clean_env.setenv("LAE_DRAFT_TTL_DAYS", "7")
    clean_env.setenv("LAE_API_HOST", "0.0.0.0")
    clean_env.setenv("LAE_API_PORT", "9003")
    clean_env.setenv("LAE_LOG_LEVEL", "debug")
    clean_env.setenv("LAE_CRDT_WS_URL", "http://localhost:9503")
    clean_env.setenv("LAE_OIDC_ISSUER", "https://idp.example.org/realms/lae")
    clean_env.setenv("LAE_OIDC_CLIENT_ID", "lae")
    clean_env.setenv("LAE_DEV_USER", "editor@example.org:Editor")
    settings = Settings()
    assert settings.env == "production"
    assert settings.database_url == "postgresql+asyncpg://localhost:5432/lae_i3"
    assert settings.qlever_url == "http://localhost:7003"
    assert settings.qlever_update_url == "http://localhost:7003"
    assert settings.base_uri == "https://example.org/id/"
    assert settings.context_version == 2
    assert settings.draft_ttl_days == 7
    assert settings.api_host == "0.0.0.0"
    assert settings.api_port == 9003
    assert settings.log_level == "debug"
    assert settings.crdt_ws_url == "http://localhost:9503"
    assert settings.oidc_issuer == "https://idp.example.org/realms/lae"
    assert settings.oidc_client_id == "lae"
    assert settings.dev_user == "editor@example.org:Editor"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("linked-art", ["linked-art"]),
        ("linked-art, getty ,yale", ["linked-art", "getty", "yale"]),
        ("ada lovelace\tgrace", ["ada", "lovelace", "grace"]),
        ("", []),
    ],
)
def test_github_allowlists_are_comma_separated(
    clean_env: pytest.MonkeyPatch, value: str, expected: list[str]
) -> None:
    clean_env.setenv("LAE_GITHUB_ALLOWED_ORGS", value)
    clean_env.setenv("LAE_GITHUB_ALLOWED_USERS", value)
    settings = Settings()
    assert settings.github_allowed_orgs == expected
    assert settings.github_allowed_users == expected


def test_allowed_origins_are_comma_separated(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("LAE_ALLOWED_ORIGINS", "https://editor.example.org, http://localhost:5173")
    assert Settings().allowed_origins == ["https://editor.example.org", "http://localhost:5173"]


@pytest.mark.parametrize("field", SECRETS)
def test_secrets_are_read_but_never_shown(clean_env: pytest.MonkeyPatch, field: str) -> None:
    clean_env.setenv(f"LAE_{field.upper()}", "s3cr3t-value")
    settings = Settings()
    secret = getattr(settings, field)
    assert secret is not None
    assert secret.get_secret_value() == "s3cr3t-value"
    assert "s3cr3t-value" not in repr(settings)
    assert "s3cr3t-value" not in str(settings.model_dump())


@pytest.mark.parametrize(("variable", "value"), [("LAE_ENV", "prod"), ("LAE_LOG_LEVEL", "loud")])
def test_unknown_choices_are_rejected(
    clean_env: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    # A typo such as LAE_ENV=prod must not silently count as a non-production environment.
    clean_env.setenv(variable, value)
    with pytest.raises(pydantic.ValidationError):
        Settings()


# --- the label language (Step 1.19a) -----------------------------------------------------------


def test_label_language_defaults_to_en(clean_env: pytest.MonkeyPatch) -> None:
    assert Settings().label_language == "en"
    clean_env.setenv("LAE_LABEL_LANGUAGE", "fr")
    assert Settings().label_language == "fr"


@pytest.mark.parametrize(
    ("value", "stored"),
    [("FR", "fr"), (" fr ", "fr"), ("fra", "fr"), ("fre", "fr"), ("deu", "de"), ("En", "en")],
)
def test_label_language_is_normalized(
    clean_env: pytest.MonkeyPatch, value: str, stored: str
) -> None:
    assert Settings(label_language=value).label_language == stored
    clean_env.setenv("LAE_LABEL_LANGUAGE", value)
    assert Settings().label_language == stored


@pytest.mark.parametrize(
    "value",
    # "ast" (Asturian) is a well-formed tag the AAT language table does not map.
    ["", "  ", "en-GB", "zh-Hant", "und", "xx", "english", "e", "ast", "fr_FR", "*"],
)
def test_a_bad_label_language_is_refused(clean_env: pytest.MonkeyPatch, value: str) -> None:
    with pytest.raises(pydantic.ValidationError) as refused:
        Settings(label_language=value)
    assert [error["loc"] for error in refused.value.errors()] == [("label_language",)]
    clean_env.setenv("LAE_LABEL_LANGUAGE", value)
    with pytest.raises(pydantic.ValidationError) as refused:
        Settings()
    assert "label_language" in str(refused.value)


def test_a_label_language_that_is_not_a_string_is_refused() -> None:
    for value in (None, 1, ["en"]):
        with pytest.raises(pydantic.ValidationError):
            Settings(label_language=value)


def test_every_aat_language_tag_is_accepted() -> None:
    tags = set(AAT_LANGUAGE_TAGS.values())
    assert len(tags) == 57
    for tag in tags:
        assert Settings(label_language=tag).label_language == tag
        assert Settings(label_language=tag.upper()).label_language == tag


def test_unprefixed_variables_are_ignored(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("DATABASE_URL", "postgresql://elsewhere/other")
    assert Settings().database_url == "postgresql+asyncpg://localhost:5432/lae"


def test_get_settings_is_cached() -> None:
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()


def test_an_empty_token_is_unset(clean_env: pytest.MonkeyPatch) -> None:
    # An empty secret would equal the credential of a request that sends none (Step 2.17 review).
    clean_env.setenv("LAE_METRICS_TOKEN", "")
    clean_env.setenv("LAE_INTERNAL_TOKEN", "  ")
    settings = Settings()
    assert settings.metrics_token is None
    assert settings.internal_token is None
    assert Settings(metrics_token="", internal_token="").internal_token is None
    kept = Settings(metrics_token="m", internal_token="i")
    assert kept.metrics_token is not None and kept.metrics_token.get_secret_value() == "m"
    assert kept.internal_token is not None and kept.internal_token.get_secret_value() == "i"


@pytest.mark.parametrize(("slots", "valid"), [(1, True), (64, True), (0, False), (65, False)])
def test_search_facet_slots_are_bounded(
    clean_env: pytest.MonkeyPatch, slots: int, valid: bool
) -> None:
    clean_env.setenv("LAE_SEARCH_FACET_SLOTS", str(slots))
    if valid:
        assert Settings().search_facet_slots == slots
    else:
        with pytest.raises(pydantic.ValidationError):
            Settings()
