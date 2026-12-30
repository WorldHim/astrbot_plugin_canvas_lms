from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("astrbot")
try:
    import astrbot.api.message_components as Comp

    from canvas_lms.astrbot_adapter import (
        ACTION_TIMEOUT_SECONDS,
        SEND_ITERVAL_SECONDS,
        AstrBotBodyRenderer,
        AstrBotMessenger,
        AstrBotTargetResolver,
        build_action_rows,
        split_text,
    )
    from canvas_lms.models import (
        AttachmentOutcome,
        BodyContent,
        ButtonSpec,
        DownloadedFile,
        FileLink,
        Response,
    )
except ImportError as error:  # pragma: no cover - only on pre-button AstrBot
    pytest.skip(f"AstrBot 4.30 components are required: {error}", allow_module_level=True)

from fakes import FakeAPI, make_settings

from canvas_lms.errors import CanvasConfigError, CanvasError
from canvas_lms.renderers.body import RENDER_TEMPLATE


class FakeContext:
    def __init__(self, results=None) -> None:
        self.sent = []
        self.results = list(results or [])
        self.fail_indexes: set[int] = set()

    async def send_message(self, umo, chain):
        self.sent.append((umo, chain))
        index = len(self.sent)
        if index in self.fail_indexes:
            raise RuntimeError("transport down")
        return self.results.pop(0) if self.results else True


class FakeBodyRenderer:
    def __init__(self, reference="https://render.example/image.png", error=None) -> None:
        self.reference = reference
        self.error = error
        self.calls = []

    async def render(self, body, settings, umo=None):
        self.calls.append((body, settings, umo))
        if self.error is not None:
            raise self.error
        return self.reference


def make_messenger(context, renderer=None, language="en-US"):
    settings = make_settings(language=language)
    return AstrBotMessenger(
        context=context,
        settings_provider=lambda: settings,
        language_provider=lambda: settings.language,
        body_renderer=renderer or FakeBodyRenderer(),
        logger=logging.getLogger("test.adapter"),
    )


def test_target_resolver_accepts_only_online_qq_official_private_targets():
    platforms = {
        "qqbot": SimpleNamespace(meta=lambda: SimpleNamespace(name="qq_official")),
        "webhook": SimpleNamespace(meta=lambda: SimpleNamespace(name="qq_official_webhook")),
        "telegram": SimpleNamespace(meta=lambda: SimpleNamespace(name="telegram")),
    }
    context = SimpleNamespace(get_platform_inst=lambda platform_id: platforms.get(platform_id))
    resolver = AstrBotTargetResolver(context)
    assert resolver.resolve(()) == ()
    assert resolver.resolve(
        ("qqbot:FriendMessage:user:with:colons", "webhook:FriendMessage:user-2")
    ) == ("qqbot:FriendMessage:user:with:colons", "webhook:FriendMessage:user-2")
    for target in ("", "bad", "qqbot:FriendMessage", "qqbot:FriendMessage:", ":FriendMessage:u"):
        with pytest.raises(CanvasConfigError) as error:
            resolver.resolve((target,))
        assert error.value.key == "error.config.target_invalid"
    for message_type in ("GroupMessage", "GuildMessage", "Friendmessage"):
        with pytest.raises(CanvasConfigError) as error:
            resolver.resolve((f"qqbot:{message_type}:u",))
        assert error.value.key == "error.config.target_not_private"
    with pytest.raises(CanvasConfigError) as error:
        resolver.resolve(("missing:FriendMessage:u",))
    assert error.value.key == "error.config.target_offline"
    with pytest.raises(CanvasConfigError) as error:
        resolver.resolve(("telegram:FriendMessage:u",))
    assert error.value.key == "error.config.target_not_official"
    with pytest.raises(CanvasConfigError):
        resolver.resolve(("qqbot:FriendMessage:u", "telegram:FriendMessage:u"))


@pytest.mark.parametrize("text", ["", "short", "line1\nline2\n" + "x" * 500, "é🙂" * 100])
def test_split_text_reassembles_and_obeys_limit(text):
    chunks = split_text(text, limit=37)
    assert "".join(chunks) == text
    assert all(len(chunk) <= 37 for chunk in chunks)
    assert all(chunk for chunk in chunks[:-1])


def test_split_text_keeps_lines_when_possible_and_handles_bad_limit():
    text = "a" * 30 + "\n" + "b" * 30 + "\nshort\n"
    assert split_text(text, limit=80) == [text]
    chunks = split_text(text, limit=40)
    assert chunks[0] == "a" * 30 + "\n"
    assert "".join(chunks) == text
    assert split_text("abc", limit=0) == ["abc"]


def test_action_rows_are_qq_bounded_unique_and_json_serializable(caplog):
    long_label = "📎" + "很长的作业名称" * 3
    rows = (
        (
            ButtonSpec("📚 Courses", "nav", {"argv": ["courses"]}),
            ButtonSpec(
                long_label, "attachments", {"type": "assignment", "course_id": 101, "item_id": 201}
            ),
        ),
        (ButtonSpec("bad", "unknown", {}),),
        (
            ButtonSpec("broken", "nav", {"argv": "not-a-list"}),
            ButtonSpec("Todo", "nav", {"argv": ["todo"]}),
        ),
    )
    with caplog.at_level(logging.WARNING):
        result = build_action_rows(rows, logging.getLogger("test.adapter"))
    assert len(result) == 2
    assert all(isinstance(row, Comp.ActionRow) for row in result)
    assert all(
        row.action_timeout == ACTION_TIMEOUT_SECONDS for row in result
    )
    assert result[0].toDict()["data"]["action_timeout"] == ACTION_TIMEOUT_SECONDS
    first = result[0].buttons
    assert [button.label for button in first] == ["📚 Courses", long_label[:10]]
    assert all(len(button.label) <= 10 for button in first)
    assert len({button.id for button in first}) == 2
    assert first[0].id.startswith("canvas_lms:nav:") and first[1].id.startswith("canvas_lms:att:")
    assert first[0].action.data == {"argv": ["courses"]}
    assert first[1].action.data == {"type": "assignment", "course_id": 101, "item_id": 201}
    assert first[1].action.type == "callback" and first[1].style == Comp.Button.Style.DEFAULT
    assert result[0].fallback_text == "/canvas courses | /canvas attachments 101 assignment 201"
    assert [button.label for button in result[1].buttons] == ["Todo"]
    assert "extra buttons are omitted" not in caplog.text

    too_many = tuple(
        tuple(ButtonSpec(str(c), "nav", {"argv": ["courses"]}) for c in range(6)) for _ in range(7)
    )
    with caplog.at_level(logging.WARNING):
        truncated = build_action_rows(too_many)
    assert len(truncated) == 5 and all(len(row.buttons) == 5 for row in truncated)
    assert "too many rows" in caplog.text and "too many buttons" in caplog.text
    ids = [button.id for row in truncated for button in row.buttons]
    assert len(ids) == len(set(ids)) == 25
    assert all(len(row.fallback_text) > 0 for row in truncated)
    assert all(row.action_timeout == ACTION_TIMEOUT_SECONDS for row in truncated)


@pytest.mark.anyio
async def test_messenger_sends_plain_text_and_keeps_actions_on_final_chunk():
    context = FakeContext()
    messenger = make_messenger(context)
    rows = ((ButtonSpec("📚 Courses", "nav", {"argv": ["courses"]}),),)
    text = ("line " + "x" * 50 + "\n") * 100
    assert await messenger.send_response("u", Response(text, rows)) is True
    assert len(context.sent) > 1
    chains = [chain for _umo, chain in context.sent]
    assert all(isinstance(chain, type(chains[0])) for chain in chains)
    assert (
        "".join(
            part.text for chain in chains for part in chain.chain if isinstance(part, Comp.Plain)
        )
        == text
    )
    assert all(
        len(part.text) <= 3000
        for chain in chains
        for part in chain.chain
        if isinstance(part, Comp.Plain)
    )
    action_rows = [
        part for chain in chains for part in chain.chain if isinstance(part, Comp.ActionRow)
    ]
    assert len(action_rows) == 1 and action_rows[0] in chains[-1].chain
    assert not any(isinstance(part, Comp.ActionRow) for part in chains[0].chain)
    assert context.sent[0][0] == "u"


@pytest.mark.anyio
async def test_messenger_body_image_and_failure_note():
    context = FakeContext()
    renderer = FakeBodyRenderer()
    messenger = make_messenger(context, renderer)
    body = BodyContent(html="<p>hello</p>", base_url="https://canvas.example.edu/courses/1")
    assert await messenger.send_response("u", Response("📝 detail", body=body)) is True
    assert len(renderer.calls) == 1 and renderer.calls[0][0] is body and renderer.calls[0][2] == "u"
    assert len(context.sent) == 2
    assert isinstance(context.sent[0][1].chain[0], Comp.Plain)
    image = context.sent[1][1].chain[0]
    assert isinstance(image, Comp.Image) and image.file == renderer.reference

    context = FakeContext()
    renderer = FakeBodyRenderer(reference=None)
    messenger = make_messenger(context, renderer)
    assert await messenger.send_response("u", Response("📝 detail", body=body)) is True
    assert len(context.sent) == 1
    assert "could not be rendered" in context.sent[0][1].chain[0].text
    assert "📝 detail" in context.sent[0][1].chain[0].text

    local_path = Path("D:/tmp/render-result.png")
    context = FakeContext()
    messenger = make_messenger(context, FakeBodyRenderer(reference=str(local_path)))
    assert await messenger.send_response("u", Response("detail", body=body)) is True
    image = context.sent[1][1].chain[0]
    assert isinstance(image, Comp.Image) and image.file == str(local_path)


@pytest.mark.anyio
async def test_messenger_paces_consecutive_sends_and_stops_after_failure(tmp_path):
    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    context = FakeContext()
    messenger = make_messenger(context)
    messenger._sleep = fake_sleep
    text = ("line " + "x" * 50 + "\n") * 100
    body = BodyContent(html="<p>hello</p>", base_url="https://canvas.example.edu/courses/1")
    assert await messenger.send_response("u", Response(text, body=body)) is True
    assert len(context.sent) >= 3
    assert delays == [SEND_ITERVAL_SECONDS] * (len(context.sent) - 1)

    first = tmp_path / "first.txt"
    second = tmp_path / "second.pdf"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    delays = []
    context = FakeContext()
    messenger = make_messenger(context)
    messenger._sleep = fake_sleep
    outcome = AttachmentOutcome(
        files=(
            DownloadedFile(1, "first.txt", first, "https://canvas.example.edu/files/1"),
            DownloadedFile(2, "second.pdf", second, "https://canvas.example.edu/files/2"),
        ),
        fallback=(FileLink("missing.zip", "https://canvas.example.edu/files/3"),),
    )
    assert await messenger.send_attachments("u", outcome) is True
    assert len(context.sent) == 3
    assert delays == [SEND_ITERVAL_SECONDS, SEND_ITERVAL_SECONDS]

    delays = []
    context = FakeContext(results=[True, False])
    messenger = make_messenger(context)
    messenger._sleep = fake_sleep
    assert await messenger.send_response("u", Response(text)) is False
    assert len(context.sent) == 2
    assert delays == [SEND_ITERVAL_SECONDS]


@pytest.mark.anyio
async def test_messenger_delivery_failures_return_false(caplog):
    context = FakeContext(results=[True, False])
    messenger = make_messenger(context)
    text = "line\n" * 1000
    with caplog.at_level(logging.WARNING):
        assert await messenger.send_response("u", Response(text)) is False
    assert len(context.sent) == 2  # stopped after the second chunk failed
    assert "found no platform" in caplog.text

    context = FakeContext()
    context.fail_indexes.add(1)
    messenger = make_messenger(context)
    assert await messenger.send_response("u", Response("hello")) is False
    assert "transport down" in caplog.text


@pytest.mark.anyio
async def test_send_attachments_sends_files_and_fallback_links_then_cleans_up(tmp_path):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.pdf"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    outcome = AttachmentOutcome(
        files=(
            DownloadedFile(1, "first.txt", first, "https://canvas.example.edu/files/1"),
            DownloadedFile(2, "second.pdf", second, "https://canvas.example.edu/files/2"),
        ),
        fallback=(FileLink("missing.zip", "https://canvas.example.edu/files/3"),),
    )
    context = FakeContext()
    messenger = make_messenger(context)
    assert await messenger.send_attachments("u", outcome) is True
    assert len(context.sent) == 3
    file_components = [context.sent[0][1].chain[0], context.sent[1][1].chain[0]]
    assert all(isinstance(component, Comp.File) for component in file_components)
    assert [component.name for component in file_components] == ["first.txt", "second.pdf"]
    fallback_text = context.sent[2][1].chain[0].text
    assert "missing.zip" in fallback_text and "https://canvas.example.edu/files/3" in fallback_text
    assert "first.txt" not in fallback_text
    assert not first.exists() and not second.exists()


@pytest.mark.anyio
async def test_send_attachments_failure_uses_public_link_not_local_path(tmp_path, caplog):
    failed = tmp_path / "failed.txt"
    failed.write_bytes(b"one")
    no_link = tmp_path / "no-link.txt"
    no_link.write_bytes(b"two")
    outcome = AttachmentOutcome(
        files=(
            DownloadedFile(1, "failed.txt", failed, "https://canvas.example.edu/files/1"),
            DownloadedFile(2, "no-link.txt", no_link, ""),
        )
    )
    context = FakeContext(results=[False, True])
    context.fail_indexes.add(2)
    messenger = make_messenger(context)
    with caplog.at_level(logging.WARNING):
        assert await messenger.send_attachments("u", outcome) is True
    fallback_text = context.sent[-1][1].chain[0].text
    assert "failed.txt" in fallback_text and "https://canvas.example.edu/files/1" in fallback_text
    assert "no-link.txt" not in fallback_text
    assert str(tmp_path) not in fallback_text and "file://" not in fallback_text
    assert not failed.exists() and not no_link.exists()

    # A failed file with no public link is not reported as delivered.
    lonely = tmp_path / "lonely.txt"
    lonely.write_bytes(b"x")
    context = FakeContext(results=[False])
    messenger = make_messenger(context)
    assert (
        await messenger.send_attachments(
            "u", AttachmentOutcome(files=(DownloadedFile(3, "lonely.txt", lonely, ""),))
        )
        is False
    )
    assert not lonely.exists()


@pytest.mark.anyio
async def test_send_attachment_notice_and_empty(tmp_path):
    context = FakeContext()
    messenger = make_messenger(context)
    assert (
        await messenger.send_attachments("u", AttachmentOutcome(notice="No attachments found."))
        is True
    )
    assert len(context.sent) == 1 and context.sent[0][1].chain[0].text == "No attachments found."
    assert await messenger.send_attachments("u", AttachmentOutcome()) is False
    assert len(context.sent) == 1


@pytest.mark.anyio
async def test_body_renderer_inlines_auth_images_and_passes_static_template(caplog):
    api = FakeAPI()
    png = b"\x89PNG\r\n\x1a\nrendered"
    api.downloads = {7: png}
    calls = []

    async def html_render(template, data, **kwargs):
        calls.append((template, data, kwargs))
        return " https://render.example/out.png "

    logger = logging.getLogger("test.adapter")
    renderer = AstrBotBodyRenderer(html_render, api, logger)
    settings = make_settings()
    body = BodyContent(
        html='<p>Hello</p><img src="/courses/1/files/7/preview"><img src="https://evil.example/x.png">',
        base_url="https://canvas.example.edu/courses/1/assignments/1",
    )
    result = await renderer.render(body, settings, "u")
    assert result == "https://render.example/out.png"
    assert len(calls) == 1
    template, data, kwargs = calls[0]
    assert template == RENDER_TEMPLATE and "{{ canvas_html | safe }}" in template
    encoded = base64.b64encode(png).decode("ascii")
    assert f"data:image/png;base64,{encoded}" in data["canvas_html"]
    assert "evil.example" not in data["canvas_html"]
    assert kwargs == {"return_url": True, "options": {"full_page": True}, "umo": "u"}

    api.downloads = {7: CanvasError("error.canvas.generic")}
    await renderer.render(body, settings, "u")
    assert len(calls) == 2 and "evil.example" not in calls[1][1]["canvas_html"]


@pytest.mark.anyio
async def test_body_renderer_returns_none_when_backend_fails_or_is_empty(caplog):
    async def broken(*args, **kwargs):
        raise RuntimeError("renderer exploded")

    renderer = AstrBotBodyRenderer(broken, FakeAPI(), logging.getLogger("test.adapter"))
    body = BodyContent(html="<p>Hello</p>", base_url="https://canvas.example.edu/x")
    with caplog.at_level(logging.WARNING):
        assert await renderer.render(body, make_settings(), "u") is None
    assert "body render" not in caplog.text.lower() or "Canvas body render failed" in caplog.text
    assert "token" not in caplog.text.lower()

    async def empty(*args, **kwargs):
        return "  "

    renderer = AstrBotBodyRenderer(empty, FakeAPI(), logging.getLogger("test.adapter"))
    assert await renderer.render(body, make_settings()) is None


@pytest.mark.anyio
async def test_body_renderer_times_out_and_falls_back(caplog, monkeypatch):
    async def stuck(*args, **kwargs):
        await asyncio.sleep(0.2)
        return "https://render.example/late.png"

    renderer = AstrBotBodyRenderer(stuck, FakeAPI(), logging.getLogger("test.adapter"))
    body = BodyContent(html="<p>Hello</p>", base_url="https://canvas.example.edu/x")
    monkeypatch.setattr("canvas_lms.astrbot_adapter.BODY_RENDER_TIMEOUT", 0.01)
    with caplog.at_level(logging.WARNING):
        assert await renderer.render(body, make_settings(), "u") is None
    assert "Canvas body render failed" in caplog.text


def test_actual_qq_official_keyboard_converter_accepts_generated_rows():
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
        QQOfficialMessageEvent,
    )

    rows = tuple(
        tuple(
            ButtonSpec(
                "📚 Course button",
                "nav",
                {"argv": ["course", str(row * 5 + column + 1)]},
            )
            for column in range(5)
        )
        for row in range(5)
    )
    rows = rows[:-1] + (
        rows[-1][:-1]
        + (
            ButtonSpec(
                "📎 Attachment",
                "attachments",
                {"type": "assignment", "course_id": 101, "item_id": 201},
            ),
        ),
    )
    chain = MessageChain().message("Canvas details")
    chain.chain.extend(build_action_rows(rows))
    keyboard = QQOfficialMessageEvent._parse_keyboard(chain)
    assert keyboard is not None
    parsed_rows = keyboard["content"]["rows"]
    assert len(parsed_rows) == 5 and all(len(row["buttons"]) == 5 for row in parsed_rows)
    button_ids = [button["id"] for row in parsed_rows for button in row["buttons"]]
    assert len(button_ids) == len(set(button_ids)) == 25
    assert all(
        len(button["render_data"]["label"]) <= 10
        for row in parsed_rows
        for button in row["buttons"]
    )
    assert all(button["action"]["data"] for row in parsed_rows for button in row["buttons"])


@pytest.mark.anyio
async def test_actual_qq_official_file_parser_accepts_attachment_chain(tmp_path):
    from astrbot.api.event import MessageChain
    from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
        QQOfficialMessageEvent,
    )

    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    chain = MessageChain()
    chain.chain.append(Comp.File(name="notes.txt", file=str(path)))
    parsed = await QQOfficialMessageEvent._parse_to_qqofficial(chain)
    (_text, _image64, _image_path, _record, _video, file_source, file_name) = parsed
    assert Path(file_source) == path and file_name == "notes.txt"
