from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fakes import TOKEN, make_config

from canvas_lms.errors import CanvasConfigError
from canvas_lms.i18n import translate
from canvas_lms.settings import load_settings


@pytest.mark.parametrize(
    ("patch", "key"),
    [
        ({"canvas_base_url": ""}, "error.config.base_url_required"),
        ({"canvas_base_url": "ftp://canvas.example.edu"}, "error.config.base_url_invalid"),
        ({"canvas_base_url": "https:///missing-host"}, "error.config.base_url_invalid"),
        ({"canvas_base_url": "https://canvas.example.edu?x=1"}, "error.config.base_url_invalid"),
        (
            {"canvas_base_url": "https://user:pw@canvas.example.edu"},
            "error.config.base_url_invalid",
        ),
        ({"canvas_access_token": "   "}, "error.config.token_required"),
        ({"canvas_poll_interval_minutes": 0}, "error.config.poll_interval"),
        ({"canvas_poll_interval_minutes": True}, "error.config.poll_interval"),
        ({"canvas_remind_hours": []}, "error.config.remind_hours_empty"),
        ({"canvas_remind_hours": [1, -1]}, "error.config.remind_hours_negative"),
        ({"canvas_remind_hours": [6, 12]}, "error.config.remind_hours_order"),
        ({"canvas_remind_hours": [3, 3]}, "error.config.remind_hours_order"),
        ({"canvas_remind_hours": ["x"]}, "error.config.remind_hours_invalid"),
        ({"canvas_remind_hours": 12}, "error.config.remind_hours_invalid"),
        ({"canvas_remind_grace_days": -1}, "error.config.grace_days"),
        ({"canvas_push_targets": 42}, "error.config.target_invalid"),
        ({"canvas_allow_users": 42}, "error.config.allowlist_invalid"),
        ({"canvas_allow_sessions": [{"id": "u"}]}, "error.config.allowlist_invalid"),
    ],
)
def test_invalid_config_has_translatable_error(patch, key):
    config = make_config(**patch)
    with pytest.raises(CanvasConfigError) as raised:
        load_settings(config)
    assert raised.value.key == key
    assert raised.value.localized("zh-CN") == translate("zh-CN", key)
    assert raised.value.localized("en-US") == translate("en-US", key)
    assert TOKEN not in raised.value.localized("zh-CN")


def test_valid_config_normalizes_defaults_and_ui_strings():
    settings = load_settings(
        make_config(
            canvas_base_url="https://canvas.example.edu/base/",
            canvas_poll_interval_minutes="7",
            canvas_remind_hours=["24", "12", "0"],
            canvas_remind_grace_days="3",
            canvas_push_targets=[
                " a:FriendMessage:u ",
                "a:FriendMessage:u",
                "",
                "b:FriendMessage:v",
            ],
            language="en-US",
        ),
        astrbot_timezone="Asia/Shanghai",
    )
    assert settings.base_url == "https://canvas.example.edu/base"
    assert settings.poll_interval_minutes == 7
    assert settings.remind_hours == (24, 12, 0)
    assert settings.remind_grace_days == 3
    assert settings.push_targets == ("a:FriendMessage:u", "b:FriendMessage:v")
    assert settings.language == "en-US"
    assert settings.token == TOKEN
    assert settings.allow_users == ("user-openid",)
    assert settings.allow_sessions == ()
    assert settings.timezone.utcoffset(datetime(2026, 1, 1, tzinfo=UTC)) == timedelta(hours=8)
    assert TOKEN not in repr(settings)


def test_comma_string_reminder_hours_and_unsupported_language():
    settings = load_settings(make_config(canvas_remind_hours="24, 12,6,3,0", language="fr-FR"))
    assert settings.remind_hours == (24, 12, 6, 3, 0)
    assert settings.language == "zh-CN"


def test_timezone_comes_from_astrbot_and_ignores_plugin_tz():
    settings = load_settings(
        make_config(tz="America/New_York"),
        astrbot_timezone="Asia/Tokyo",
    )
    assert settings.timezone.key == "Asia/Tokyo"
    assert settings.timezone.utcoffset(datetime(2026, 1, 1, tzinfo=UTC)) == timedelta(hours=9)


def test_invalid_astrbot_timezone_falls_back_to_host_timezone(caplog):
    settings = load_settings(make_config(), astrbot_timezone="Not/A_Real_Zone")
    expected = datetime.now(UTC).astimezone().tzinfo
    assert settings.timezone.utcoffset(datetime.now(UTC)) == expected.utcoffset(datetime.now(UTC))
    assert "Invalid AstrBot timezone" in caplog.text


@pytest.mark.parametrize("value", [None, "", "   "])
def test_empty_astrbot_timezone_uses_host_timezone(value):
    settings = load_settings(make_config(tz="Asia/Tokyo"), astrbot_timezone=value)
    expected = datetime.now(UTC).astimezone().tzinfo
    assert settings.timezone.utcoffset(datetime.now(UTC)) == expected.utcoffset(datetime.now(UTC))


def test_whitelist_defaults_to_deny_and_matches_parsed_user_or_session():
    default = load_settings(
        make_config(canvas_allow_users=[], canvas_allow_sessions=[])
    )
    assert not default.is_source_allowed("user-openid", "a:FriendMessage:u")

    parsed = load_settings(
        make_config(
            canvas_allow_users="alice, bob alice",
            canvas_allow_sessions=["a:FriendMessage:u", "b:FriendMessage:v"],
        )
    )
    assert parsed.allow_users == ("alice", "bob")
    assert parsed.allow_sessions == ("a:FriendMessage:u", "b:FriendMessage:v")
    assert parsed.is_source_allowed("alice", "other:Message:z")
    assert parsed.is_source_allowed("stranger", "b:FriendMessage:v")
    assert not parsed.is_source_allowed("stranger", "c:FriendMessage:w")
    assert parsed.is_source_allowed("", "a:FriendMessage:u")
