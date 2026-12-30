from __future__ import annotations

import logging
import os
import time
from types import SimpleNamespace

import pytest

astrbot = pytest.importorskip("astrbot")
try:
    import astrbot.api.message_components as Comp
    from astrbot.api.event import MessageChain
    from astrbot.core.star.filter.button_action import ButtonActionFilter
    from astrbot.core.star.filter.command import CommandFilter
    from astrbot.core.star.star_handler import EventType, star_handlers_registry
    from astrbot_plugin_canvas_lms import main as plugin_main
    from astrbot_plugin_canvas_lms.canvas_lms.i18n import translate
except ImportError as error:  # pragma: no cover
    pytest.skip(f"AstrBot 4.30 is required: {error}", allow_module_level=True)

from fakes import (
    TARGET,
    TOKEN,
    FakeAPI,
    make_assignment,
    make_config,
    make_course,
)


class FakeHtmlRenderer:
    def __init__(self, result="https://render.example/out.png", error=None) -> None:
        self.result = result
        self.error = error
        self.calls = []

    async def render_custom_template(self, template, data, **kwargs):
        self.calls.append((template, data, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


class FakeContext:
    def __init__(self, platforms=()) -> None:
        self.platforms = {platform.meta().id: platform for platform in platforms}
        self.html_renderer = FakeHtmlRenderer()
        self.sent = []
        self.return_value = True
        self.raises = False
        self.config_umos = []
        self.config = {"t2i_endpoint": None, "timezone": "Asia/Shanghai"}

    def get_config(self, umo=None):
        self.config_umos.append(umo)
        return self.config

    def get_platform_inst(self, platform_id):
        return self.platforms.get(platform_id)

    async def send_message(self, umo, chain):
        self.sent.append((umo, chain))
        if self.raises:
            raise RuntimeError(f"send failed for {TOKEN}")
        return self.return_value


class FakePlatform:
    def __init__(self, platform_id="qqbot", name="qq_official") -> None:
        self._meta = SimpleNamespace(id=platform_id, name=name)

    def meta(self):
        return self._meta


class FakeMessageEvent:
    def __init__(self, text, umo=TARGET, sender_id="user-openid") -> None:
        self.message_str = text
        self.unified_msg_origin = umo
        self.sender_id = sender_id
        self.stop_calls = 0

    def get_sender_id(self):
        return self.sender_id

    def stop_event(self):
        self.stop_calls += 1


class FakeButtonEvent(FakeMessageEvent):
    def __init__(self, action_id, data, umo=TARGET, sender_id="user-openid") -> None:
        super().__init__("", umo, sender_id=sender_id)
        self._interaction = SimpleNamespace(action_id=action_id, data=data)

    def get_button_interaction(self):
        return self._interaction


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRBOT_ROOT", str(tmp_path / "astrbot"))
    return tmp_path


def make_plugin(context, config=None, api=None):
    plugin = plugin_main.CanvasLMSPlugin(context, config or make_config())
    if api is not None:
        plugin._api = api
        plugin._service._api = api
        plugin._poller._api = api
        plugin._body_renderer._api = api
    return plugin


def plain_text(chain) -> str:
    return "\n".join(part.text for part in chain.chain if isinstance(part, Comp.Plain))


def action_rows(chain):
    return [part for part in chain.chain if isinstance(part, Comp.ActionRow)]


def test_astrbot_registers_command_and_generic_button_handler():
    handlers = star_handlers_registry.get_handlers_by_module_name(plugin_main.__name__)
    by_name = {handler.handler_name: handler for handler in handlers}
    assert {"canvas", "canvas_button"} <= set(by_name)
    command = by_name["canvas"]
    assert command.event_type is EventType.AdapterMessageEvent
    command_filters = [f for f in command.event_filters if isinstance(f, CommandFilter)]
    assert len(command_filters) == 1 and command_filters[0].command_name == "canvas"
    button = by_name["canvas_button"]
    button_filters = [f for f in button.event_filters if isinstance(f, ButtonActionFilter)]
    assert len(button_filters) == 1 and button_filters[0].action_id is None


@pytest.mark.anyio
async def test_command_round_trip_sends_portable_chain_through_context(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    api.courses = [make_course()]
    plugin = make_plugin(context, config=make_config(language="en-US"), api=api)
    event = FakeMessageEvent("canvas courses")
    await plugin.canvas(event)
    assert event.stop_calls == 1
    assert len(context.sent) == 1
    umo, chain = context.sent[0]
    assert umo == TARGET and isinstance(chain, MessageChain)
    text = plain_text(chain)
    assert "CS101 Algorithms" in text and "101" in text
    rows = action_rows(chain)
    assert len(rows) == 2
    assert [button.action.data["argv"] for button in rows[0].buttons] == [["course", "101"]]
    assert rows[1].buttons[0].action.data["argv"] == ["user"]
    assert all(isinstance(part, (Comp.Plain, Comp.ActionRow)) for part in chain.chain)
    assert TOKEN not in text

    context.sent.clear()
    user_event = FakeMessageEvent("canvas")
    await plugin.canvas(user_event)
    assert user_event.stop_calls == 1
    user_chain = context.sent[0][1]
    assert "Alice" in plain_text(user_chain)
    assert [button.action.data["argv"] for button in action_rows(user_chain)[0].buttons] == [
        ["courses"],
        ["todo"],
    ]


@pytest.mark.anyio
async def test_language_switch_is_live_and_unexpected_error_is_sanitized(isolated_root, caplog):
    context = FakeContext()
    api = FakeAPI()
    config = make_config()
    plugin = make_plugin(context, config=config, api=api)
    await plugin.canvas(FakeMessageEvent("canvas help"))
    chinese = plain_text(context.sent[-1][1])
    assert "指令" in chinese
    config["language"] = "en-US"
    await plugin.canvas(FakeMessageEvent("canvas help"))
    english = plain_text(context.sent[-1][1])
    assert "Canvas LMS commands" in english and english != chinese

    async def boom(settings):
        raise RuntimeError(f"unexpected failure with {TOKEN}")

    api.get_current_user = boom
    event = FakeMessageEvent("canvas")
    with caplog.at_level(logging.ERROR):
        await plugin.canvas(event)
    assert event.stop_calls == 1
    assert plain_text(context.sent[-1][1]) == translate("en-US", "error.internal")
    assert TOKEN not in plain_text(context.sent[-1][1])


@pytest.mark.anyio
async def test_display_timezone_follows_astrbot_config_live(isolated_root):
    context = FakeContext()
    context.config["timezone"] = "UTC"
    api = FakeAPI()
    api.assignments = [make_assignment(due_at="2026-12-26T00:00:00Z")]
    config = make_config(language="en-US", tz="Asia/Tokyo")
    plugin = make_plugin(context, config=config, api=api)

    await plugin.canvas(FakeMessageEvent("canvas assignments 101"))
    assert "due 2026-12-26 00:00" in plain_text(context.sent[-1][1])

    context.config["timezone"] = "America/New_York"
    await plugin.canvas(FakeMessageEvent("canvas assignments 101"))
    assert "due 2026-12-25 19:00" in plain_text(context.sent[-1][1])


@pytest.mark.anyio
async def test_detail_body_uses_astrbot_html_render_and_sends_image(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    api.assignment = make_assignment(description="<p>Body here</p>", attachments=[])
    plugin = make_plugin(context, api=api)
    event = FakeMessageEvent("canvas assignment 101 201")
    await plugin.canvas(event)
    assert event.stop_calls == 1
    assert len(context.sent) == 2
    text_chain = context.sent[0][1]
    assert "Homework 1" in plain_text(text_chain)
    assert len(action_rows(text_chain)) == 1
    image = context.sent[1][1].chain[0]
    assert isinstance(image, Comp.Image)
    assert image.file == "https://render.example/out.png"
    assert len(context.html_renderer.calls) == 1
    template, data, kwargs = context.html_renderer.calls[0]
    assert "{{ canvas_html | safe }}" in template
    assert "Body here" in data["canvas_html"] and "script" not in data["canvas_html"]
    assert kwargs["return_url"] is True
    assert TARGET in context.config_umos


@pytest.mark.anyio
async def test_navigation_and_attachment_callbacks_are_routed_and_consumed(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    api.course = make_course()
    api.assignment_files = [
        SimpleNamespace(file_id=7, name="notes.txt", url="https://files.example/7", size=5)
    ]
    api.file_names[7] = "notes.txt"
    api.downloads = {7: b"hello"}
    plugin = make_plugin(context, config=make_config(language="en-US"), api=api)

    foreign = FakeButtonEvent("someone_else:refresh", {"argv": ["courses"]})
    await plugin.canvas_button(foreign)
    assert foreign.stop_calls == 0 and context.sent == []

    navigation = FakeButtonEvent("canvas_lms:nav:r0c0", {"argv": ["course", "101"]})
    await plugin.canvas_button(navigation)
    assert navigation.stop_calls == 1
    navigation_text = plain_text(context.sent[0][1])
    assert len(context.sent) == 1 and "Algorithms" in navigation_text and "CS101" in navigation_text
    assert context.sent[0][0] == TARGET
    assert action_rows(context.sent[0][1])

    context.sent.clear()
    attachment = FakeButtonEvent(
        "canvas_lms:att:r0c0",
        {"type": "assignment", "course_id": 101, "item_id": 201},
    )
    await plugin.canvas_button(attachment)
    assert attachment.stop_calls == 1
    assert len(context.sent) == 1
    file_component = context.sent[0][1].chain[0]
    assert isinstance(file_component, Comp.File) and file_component.name == "notes.txt"
    assert not any(plugin._temp_dir.iterdir())


@pytest.mark.anyio
async def test_forged_or_invalid_callback_data_is_rejected_without_canvas_call(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    plugin = make_plugin(context, config=make_config(language="en-US"), api=api)
    invalid_navigation = FakeButtonEvent("canvas_lms:nav:r0c0", {"argv": ["refresh"]})
    await plugin.canvas_button(invalid_navigation)
    assert invalid_navigation.stop_calls == 1
    assert plain_text(context.sent[-1][1]) == translate("en-US", "error.action.invalid")

    invalid_attachment = FakeButtonEvent(
        "canvas_lms:att:r0c0", {"type": "assignment", "course_id": 0, "item_id": 2}
    )
    await plugin.canvas_button(invalid_attachment)
    assert invalid_attachment.stop_calls == 1
    assert plain_text(context.sent[-1][1]) == translate("en-US", "error.attachments.invalid")
    assert context.sent[-1][0] == TARGET
    assert api.download_calls == [] and context.sent


@pytest.mark.anyio
async def test_refresh_command_runs_real_runner_and_sends_to_configured_target(isolated_root):
    context = FakeContext(platforms=[FakePlatform()])
    api = FakeAPI()
    api.courses = [make_course()]
    api.assignments = []
    plugin = make_plugin(context, config=make_config(language="en-US"), api=api)
    first = FakeMessageEvent("canvas refresh")
    await plugin.canvas(first)
    assert first.stop_calls == 1
    assert len(context.sent) == 1
    assert "baseline initialized: 1 course(s)" in plain_text(context.sent[0][1])
    context.sent.clear()

    api.assignments = [make_assignment(due_at="2027-01-10T00:00:00Z")]
    second = FakeMessageEvent("canvas refresh")
    await plugin.canvas(second)
    assert second.stop_calls == 1
    assert len(context.sent) == 2
    notify_umo, notify_chain = context.sent[0]
    summary_umo, summary_chain = context.sent[1]
    assert notify_umo == TARGET and summary_umo == TARGET
    notify_text = plain_text(notify_chain)
    assert "Canvas updates" in notify_text and "Homework 1" in notify_text
    assert action_rows(notify_chain)
    assert "1 update(s), 0 reminder(s)" in plain_text(summary_chain)


@pytest.mark.anyio
async def test_delivery_failure_does_not_escape_command_handler(isolated_root, caplog):
    context = FakeContext()
    api = FakeAPI()
    plugin = make_plugin(context, api=api)
    context.raises = True
    event = FakeMessageEvent("canvas")
    with caplog.at_level(logging.WARNING):
        await plugin.canvas(event)
    assert event.stop_calls == 1
    assert "Canvas message delivery failed" in caplog.text
    assert TOKEN not in caplog.text


@pytest.mark.anyio
async def test_initialize_cleans_stale_temp_and_terminate_is_idempotent(isolated_root):
    context = FakeContext()
    plugin = make_plugin(context, api=FakeAPI())
    plugin._temp_dir.mkdir(parents=True, exist_ok=True)
    stale = plugin._temp_dir / "stale.txt"
    fresh = plugin._temp_dir / "fresh.txt"
    stale.write_text("old", encoding="utf-8")
    fresh.write_text("new", encoding="utf-8")
    old_time = time.time() - 48 * 60 * 60
    os.utime(stale, (old_time, old_time))
    plugin._poll_interval_seconds = lambda: 3600
    await plugin.initialize()
    try:
        assert not stale.exists() and fresh.exists()
        task = plugin._poll_task
        assert task is not None and not task.done()
        await plugin.initialize()
        assert plugin._poll_task is task
    finally:
        await plugin.terminate()
    assert task.cancelled()
    assert plugin._poll_task is None
    await plugin.terminate()


@pytest.mark.anyio
async def test_whitelist_denies_text_and_buttons_without_canvas_calls(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    api.error = RuntimeError("Canvas must not be called")
    config = make_config(
        language="en-US", canvas_allow_users=[], canvas_allow_sessions=[]
    )
    plugin = make_plugin(context, config=config, api=api)

    text_event = FakeMessageEvent("canvas help")
    await plugin.canvas(text_event)
    assert text_event.stop_calls == 1
    assert len(context.sent) == 1
    assert "not allowed to use the Canvas LMS" in plain_text(context.sent[-1][1])
    assert "operation failed" not in plain_text(context.sent[-1][1]).lower()

    button_event = FakeButtonEvent("canvas_lms:nav:r0c0", {"argv": ["courses"]})
    await plugin.canvas_button(button_event)
    assert button_event.stop_calls == 1
    assert len(context.sent) == 2
    assert "not allowed to use the Canvas LMS" in plain_text(context.sent[-1][1])


@pytest.mark.anyio
async def test_whitelist_allows_by_user_or_session_and_rejects_other_source(isolated_root):
    context = FakeContext()
    api = FakeAPI()
    api.courses = []
    plugin = make_plugin(
        context,
        config=make_config(
            language="en-US",
            canvas_allow_users=["alice"],
            canvas_allow_sessions=[TARGET],
        ),
        api=api,
    )
    await plugin.canvas(
        FakeMessageEvent(
            "canvas courses",
            umo="other:FriendMessage:alice-private",
            sender_id="alice",
        )
    )
    assert "No courses." in plain_text(context.sent[-1][1])

    await plugin.canvas(FakeMessageEvent("canvas courses", sender_id="stranger"))
    assert "No courses." in plain_text(context.sent[-1][1])

    before = len(context.sent)
    await plugin.canvas(
        FakeMessageEvent(
            "canvas courses",
            umo="other:FriendMessage:stranger",
            sender_id="stranger",
        )
    )
    assert len(context.sent) == before + 1
    assert "not allowed to use the Canvas LMS" in plain_text(context.sent[-1][1])


def test_poll_backoff_schedule_is_exponential_and_capped():
    assert [
        plugin_main.poll_backoff_seconds(300, failure_count)
        for failure_count in range(7)
    ] == [300, 600, 1200, 2400, 4800, 4800, 4800]
    assert plugin_main.poll_backoff_seconds(60, 0) == 60


def test_poll_failure_log_is_degreded_and_recovery_resets(isolated_root, caplog):
    context = FakeContext()
    plugin = make_plugin(context)
    with caplog.at_level(logging.WARNING):
        for _ in range(5):
            plugin._record_poll_failure("same")
    assert caplog.text.count("Canvas background poll failed") == 2
    assert plugin._poll_failure_count == 5
    plugin._record_poll_result(SimpleNamespace(status=plugin_main.PollStatus.UNCHANGED))
    assert plugin._poll_failure_count == 0
    assert "recovered after 5" in caplog.text
