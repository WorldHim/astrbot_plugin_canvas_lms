"""Small runtime catalogue for bot replies.

The WebUI translations live separately in ``.astrbot-plugin/i18n`` because
AstrBot follows the dashboard language for those strings.  Bot replies follow
the plugin's ``language`` setting and use this catalogue.
"""

from __future__ import annotations

from collections.abc import Mapping

SUPPORTED_LANGUAGES = ("zh-CN", "en-US")
DEFAULT_LANGUAGE = "zh-CN"


def normalize_language(value: object) -> str:
    """Return a supported language, defaulting to Simplified Chinese."""
    language = str(value or "").strip()
    return language if language in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


_ZH_CN: dict[str, str] = {
    # Configuration and external errors
    "error.config.base_url_required": "尚未配置 Canvas 站点地址（canvas_base_url）。",
    "error.config.base_url_invalid": "Canvas 站点地址无效，必须是包含主机名的 HTTP(S) 地址。",
    "error.config.token_required": "尚未配置 Canvas Access Token（canvas_access_token）。",
    "error.config.poll_interval": "轮询间隔必须是大于等于 1 的整数分钟。",
    "error.config.remind_hours_invalid": "提醒小时数必须是整数列表。",
    "error.config.remind_hours_empty": "提醒小时数不能为空。",
    "error.config.remind_hours_negative": "提醒小时数不能为负数。",
    "error.config.remind_hours_order": "提醒小时数必须严格递减，例如 24,12,6,3,0。",
    "error.config.grace_days": "截止后补发提醒天数是大于等于 0 的整数。",
    "error.config.no_targets": "尚未配置推送聊天，请在插件配置的“推送聊天”中选择 QQ 官方私聊。",
    "error.config.target_invalid": "推送聊天标识格式无效，请重新在会话选择器中选择。",
    "error.config.target_not_private": "推送聊天只能是 QQ 官方机器人的私聊，不能是群聊或频道。",
    "error.config.target_not_official": "推送聊天只能选择 QQ 官方机器人适配器的会话。",
    "error.config.target_offline": "所选的 QQ 官方机器人当前不在线，暂时不拉取 Canvas 更新。",
    "error.canvas.auth_invalid": "Canvas Access Token 无效或已过期，请更新插件配置。",
    "error.canvas.forbidden": "Canvas Access Token 无权访问所请求的资源。",
    "error.canvas.generic": "Canvas 请求失败，请稍后再试。",
    "error.canvas.timeout": "Canvas 请求超时，请稍后再试。",
    "error.canvas.network": "无法连接 Canvas，请稍后再试。",
    "error.canvas.unknown": "Canvas 操作失败，请检查配置或稍后再试。",
    "error.internal": "操作失败，请查看 AstrBot 日志了解详情。",
    "error.action.invalid": "这个按钮操作已失效，请重新打开页面或使用文字指令。",
    "error.attachments.invalid": "附件请求无效，请重新打开详情或使用文字指令。",
    # Command help and parsing
    "cmd.help.title": "Canvas LMS 指令",
    "cmd.help.usage": "用法：/canvas <子命令> [参数]",
    "cmd.help.default": "不带子命令时等同于 /canvas user。",
    "cmd.help.user": "user — 查看当前 Canvas 账户",
    "cmd.help.courses": "courses — 列出课程",
    "cmd.help.course": "course <course_id> — 查看课程详情",
    "cmd.help.assignments": "assignments <course_id> [--bucket <条件>] — 列出课程作业",
    "cmd.help.assignment": "assignment <course_id> <assignment_id> — 查看作业详情",
    "cmd.help.announcements": "announcements <course_id> — 列出课程公告",
    "cmd.help.announcement": "announcement <course_id> <topic_id> — 查看公告详情",
    "cmd.help.todo": "todo — 查看待办列表",
    "cmd.help.files": "files <course_id> — 查看课程文件树",
    "cmd.help.attachments": "attachments <course_id> <assignment|announcement> <item_id> — 获取附件",
    "cmd.help.refresh": "refresh — 立即检查 Canvas 更新并推送到配置的聊天",
    "cmd.help.help": "help — 显示本帮助",
    "cmd.help.bucket_title": "--bucket 可选值：",
    "cmd.help.bucket_values": "all、past、overdue、undated、ungraded、unsubmitted、upcoming、future",
    "cmd.help.push": "自动推送对象在 AstrBot 插件配置的“推送聊天”中选择，无需发送订阅指令。",
    "cmd.error.title": "无法执行指令",
    "cmd.error.unknown_subcommand": "未知子命令：{name}。",
    "cmd.error.invalid_usage": "参数无效。",
    "cmd.error.invalid_integer": "{value} 不是有效的正整数。",
    "cmd.error.invalid_bucket": "无效的 --bucket 值：{value}。",
    "cmd.error.invalid_attachment_kind": "附件类型必须是 assignment 或 announcement。",
    "cmd.error.quotes": "无法解析参数中的引号。",
    "cmd.error.usage_hint": "发送 /canvas help 查看用法。",
    # Shared labels and buttons
    "common.not_provided": "未提供",
    "common.unknown": "未知",
    "button.courses": "📚 课程",
    "button.todo": "📌 待办",
    "button.home": "🏠 首页",
    "button.back_course": "↩ 课程",
    "button.assignment_list": "📝 作业",
    "button.announcement_list": "📢 公告",
    "button.files": "📁 文件",
    "button.back_assignments": "↩ 作业",
    "button.back_announcements": "↩ 公告",
    "button.attachment": "📎 附件",
    "button.details": "📄 {name}",
    "button.attachments_named": "📎 {name}",
    # User and courses
    "user.greeting": "嗨，{name}！",
    "user.id": "Canvas 用户 ID：{id}",
    "user.quick_actions": "可以发送 /canvas courses 查看课程，或 /canvas todo 查看待办。",
    "courses.title": "📚 课程",
    "courses.empty": "暂无课程。",
    "course.code": "课程代码：{code}",
    "course.term": "学期：{term}",
    "course.teachers": "教师：{teachers}",
    "course.id": "课程 ID：{id}",
    "course.url": "链接：{url}",
    "course.files_url": "课程文件页面：{url}",
    # Assignments
    "assignments.title": "📝 作业",
    "assignments.empty": "没有符合条件的作业。",
    "assignment.graded": "已评分 {grade}",
    "assignment.graded_plain": "已评分",
    "assignment.graded_points": "已评分 {grade}/{points:.2f}",
    "assignment.submitted": "已提交 {date}",
    "assignment.due": "截止 {date}",
    "assignment.no_due": "无截止时间",
    "assignment.unknown_date": "日期未知",
    "assignment.id": "作业 ID：{id}",
    "assignment.attachments_hint": "📎 附件：/canvas attachments {course_id} assignment {assignment_id}",
    # Announcements
    "announcements.title": "📢 公告",
    "announcements.empty": "暂无公告。",
    "announcement.unread_prefix": "🔔 ",
    "announcement.id": "公告 ID：{id}",
    "announcement.attachments_hint": "📎 附件：/canvas attachments {course_id} announcement {topic_id}",
    "announcement.not_found": "没有找到这条公告。",
    # Todo and files
    "todo.title": "📌 待办",
    "todo.empty": "暂无待办。",
    "files.title": "📁 文件",
    "files.empty": "这个课程暂无可显示的文件。",
    "files.locked": "（已锁定）",
    # Relative time and remaining duration
    "time.days": "{days}天{hours}小时",
    "time.hours": "{hours}小时{minutes}分钟",
    "time.minutes": "{minutes}分钟",
    "time.expired": "已截止",
    "time.none": "无截止时间",
    # Refresh summaries
    "refresh.busy": "⏳ Canvas 轮询正在进行，请稍后再试。",
    "refresh.initialized": "🛠️ 已初始化 Canvas 基线：{courses} 门课程。",
    "refresh.unchanged": "😐 Canvas 没有变化。",
    "refresh.notified": "📤 已发送 Canvas 通知：{changes} 项变化，{reminders} 条截止提醒。",
    "refresh.failed": "❌ Canvas 轮询失败：{error}",
    "refresh.no_targets": "🔕 尚未配置推送聊天，请在 AstrBot 插件配置的“推送聊天”中选择 QQ 官方私聊。",
    # Update notifications and reminders
    "notify.title": "📬 Canvas 更新",
    "notify.course_group": "📚 课程",
    "notify.assignment_group": "📝 作业",
    "notify.announcement_group": "📢 公告",
    "event.created": "🆕 {new}",
    "event.removed": "🗑️ {old}",
    "event.updated": "✏️ {new}（原：{old}）",
    "reminder.title": "⏰ 作业截止提醒",
    "reminder.line": "{assignment} — {remaining}",
    # Attachments and body rendering
    "attachments.fetch_failed": "获取附件失败：{error}",
    "attachments.none": "没有找到附件。",
    "attachments.fallback_heading": "以下附件无法作为文件发送，请通过链接打开：",
    "attachments.link_line": "📎 {name}\n{url}",
    "attachments.file_failed": "附件 {name} 下载或发送失败，已改为提供链接。",
    "body.render_failed": "（正文图片渲染失败，请打开上面的 Canvas 链接查看正文。）",
    # Log-only messages
    "log.config_invalid": "Canvas 插件配置无效：{error}",
    "log.poll_skipped": "Canvas 轮询已跳过：{reason}",
    "log.poll_failed": "Canvas 轮询失败：{error}",
    "log.send_failed": "Canvas 消息发送失败：{error}",
}


_EN_US: dict[str, str] = {
    "error.config.base_url_required": "Canvas base URL (canvas_base_url) is not configured.",
    "error.config.base_url_invalid": "Canvas base URL must be an HTTP(S) address with a host.",
    "error.config.token_required": "Canvas Access Token (canvas_access_token) is not configured.",
    "error.config.poll_interval": "The poll interval must be an integer of at least 1 minute.",
    "error.config.remind_hours_invalid": "Reminder hours must be a list of integers.",
    "error.config.remind_hours_empty": "Reminder hours must not be empty.",
    "error.config.remind_hours_negative": "Reminder hours must not be negative.",
    "error.config.remind_hours_order": "Reminder hours must be strictly descending, for example 24,12,6,3,0.",
    "error.config.grace_days": "Reminder grace days must be an integer of at least 0.",
    "error.config.no_targets": "No push chats are configured. Select a QQ Official private chat under “Push chats” in the plugin settings.",
    "error.config.target_invalid": "A push chat identifier is malformed. Select it again in the session selector.",
    "error.config.target_not_private": "Push chats must be QQ Official private chats, not groups or channels.",
    "error.config.target_not_official": "Push chats must belong to a QQ Official bot adapter.",
    "error.config.target_offline": "The selected QQ Official bot is offline, so Canvas is not polled right now.",
    "error.canvas.auth_invalid": "The Canvas Access Token is invalid or expired. Update the plugin settings.",
    "error.canvas.forbidden": "The Canvas Access Token is not allowed to access the requested resource.",
    "error.canvas.generic": "Canvas request failed. Please try again later.",
    "error.canvas.timeout": "Canvas request timed out. Please try again later.",
    "error.canvas.network": "Cannot reach Canvas. Please try again later.",
    "error.canvas.unknown": "Canvas operation failed. Check the settings or try again later.",
    "error.internal": "The operation failed. See the AstrBot log for details.",
    "error.action.invalid": "This button action is invalid. Reopen the page or use the text command.",
    "error.attachments.invalid": "The attachment request is invalid. Reopen the detail or use the text command.",
    "cmd.help.title": "Canvas LMS commands",
    "cmd.help.usage": "Usage: /canvas <subcommand> [arguments]",
    "cmd.help.default": "Without a subcommand, /canvas is the same as /canvas user.",
    "cmd.help.user": "user — show the current Canvas account",
    "cmd.help.courses": "courses — list courses",
    "cmd.help.course": "course <course_id> — show course details",
    "cmd.help.assignments": "assignments <course_id> [--bucket <filter>] — list course assignments",
    "cmd.help.assignment": "assignment <course_id> <assignment_id> — show assignment details",
    "cmd.help.announcements": "announcements <course_id> — list course announcements",
    "cmd.help.announcement": "announcement <course_id> <topic_id> — show announcement details",
    "cmd.help.todo": "todo — show the to-do list",
    "cmd.help.files": "files <course_id> — show the course file tree",
    "cmd.help.attachments": "attachments <course_id> <assignment|announcement> <item_id> — fetch attachments",
    "cmd.help.refresh": "refresh — check Canvas now and push to the configured chats",
    "cmd.help.help": "help — show this help",
    "cmd.help.bucket_title": "--bucket values:",
    "cmd.help.bucket_values": "all, past, overdue, undated, ungraded, unsubmitted, upcoming, future",
    "cmd.help.push": "Choose push chats under “Push chats” in the AstrBot plugin settings; no subscribe command is needed.",
    "cmd.error.title": "Cannot run command",
    "cmd.error.unknown_subcommand": "Unknown subcommand: {name}.",
    "cmd.error.invalid_usage": "Invalid arguments.",
    "cmd.error.invalid_integer": "{value} is not a valid positive integer.",
    "cmd.error.invalid_bucket": "Invalid --bucket value: {value}.",
    "cmd.error.invalid_attachment_kind": "Attachment kind must be assignment or announcement.",
    "cmd.error.quotes": "Could not parse the quotes in the arguments.",
    "cmd.error.usage_hint": "Send /canvas help for usage.",
    "common.not_provided": "Not provided",
    "common.unknown": "Unknown",
    "button.courses": "📚 Courses",
    "button.todo": "📌 Todo",
    "button.home": "🏠 Home",
    "button.back_course": "↩ Course",
    "button.assignment_list": "📝 Tasks",
    "button.announcement_list": "📢 Posts",
    "button.files": "📁 Files",
    "button.back_assignments": "↩ Tasks",
    "button.back_announcements": "↩ Posts",
    "button.attachment": "📎 Files",
    "button.details": "📄 {name}",
    "button.attachments_named": "📎 {name}",
    "user.greeting": "Hi, {name}!",
    "user.id": "Canvas user ID: {id}",
    "user.quick_actions": "Send /canvas courses to browse courses or /canvas todo to see your to-do list.",
    "courses.title": "📚 Courses",
    "courses.empty": "No courses.",
    "course.code": "Course code: {code}",
    "course.term": "Term: {term}",
    "course.teachers": "Teachers: {teachers}",
    "course.id": "Course ID: {id}",
    "course.url": "Link: {url}",
    "course.files_url": "Course files page: {url}",
    "assignments.title": "📝 Assignments",
    "assignments.empty": "No assignments match this filter.",
    "assignment.graded": "graded {grade}",
    "assignment.graded_plain": "graded",
    "assignment.graded_points": "graded {grade}/{points:.2f}",
    "assignment.submitted": "submitted {date}",
    "assignment.due": "due {date}",
    "assignment.no_due": "no due date",
    "assignment.unknown_date": "date unknown",
    "assignment.id": "Assignment ID: {id}",
    "assignment.attachments_hint": "📎 Attachments: /canvas attachments {course_id} assignment {assignment_id}",
    "announcements.title": "📢 Announcements",
    "announcements.empty": "No announcements.",
    "announcement.unread_prefix": "🔔 ",
    "announcement.id": "Announcement ID: {id}",
    "announcement.attachments_hint": "📎 Attachments: /canvas attachments {course_id} announcement {topic_id}",
    "announcement.not_found": "Announcement not found.",
    "todo.title": "📌 Todo",
    "todo.empty": "Nothing to do.",
    "files.title": "📁 Files",
    "files.empty": "No files to show for this course.",
    "files.locked": " (locked)",
    "time.days": "{days}d {hours}h",
    "time.hours": "{hours}h {minutes}m",
    "time.minutes": "{minutes}m",
    "time.expired": "expired",
    "time.none": "no due date",
    "refresh.busy": "⏳ Canvas polling is already running. Try again later.",
    "refresh.initialized": "🛠️ Canvas baseline initialized: {courses} course(s).",
    "refresh.unchanged": "😐 No Canvas changes.",
    "refresh.notified": "📤 Canvas notifications sent: {changes} update(s), {reminders} reminder(s).",
    "refresh.failed": "❌ Canvas polling failed: {error}",
    "refresh.no_targets": "🔕 No push chats are configured. Select a QQ Official private chat under “Push chats” in the AstrBot plugin settings.",
    "notify.title": "📬 Canvas updates",
    "notify.course_group": "📚 Courses",
    "notify.assignment_group": "📝 Assignments",
    "notify.announcement_group": "📢 Announcements",
    "event.created": "🆕 {new}",
    "event.removed": "🗑️ {old}",
    "event.updated": "✏️ {new} (was: {old})",
    "reminder.title": "⏰ Assignment reminders",
    "reminder.line": "{assignment} — {remaining}",
    "attachments.fetch_failed": "Could not fetch attachments: {error}",
    "attachments.none": "No attachments found.",
    "attachments.fallback_heading": "The following attachments could not be sent as files. Open them with these links:",
    "attachments.link_line": "📎 {name}\n{url}",
    "attachments.file_failed": "Attachment {name} could not be downloaded or sent; a link is provided instead.",
    "body.render_failed": "(The body image could not be rendered. Open the Canvas link above to read the body.)",
    "log.config_invalid": "Invalid Canvas plugin configuration: {error}",
    "log.poll_skipped": "Canvas poll skipped: {reason}",
    "log.poll_failed": "Canvas poll failed: {error}",
    "log.send_failed": "Could not send Canvas message: {error}",
}

TRANSLATIONS: Mapping[str, Mapping[str, str]] = {
    "zh-CN": _ZH_CN,
    "en-US": _EN_US,
}

_LANGUAGE_KEYS = frozenset(_ZH_CN)
if set(_EN_US) != _LANGUAGE_KEYS:
    missing_en = sorted(_LANGUAGE_KEYS - set(_EN_US))
    missing_zh = sorted(set(_EN_US) - _LANGUAGE_KEYS)
    raise RuntimeError(
        f"Translation catalog mismatch: missing en-US={missing_en}, missing zh-CN={missing_zh}"
    )


def translate(language: object, key: str, **params: object) -> str:
    """Translate one key using the selected language and named parameters."""
    catalog = TRANSLATIONS[normalize_language(language)]
    template = catalog.get(key)
    if template is None:
        template = _ZH_CN.get(key, key)
    try:
        return template.format(**params)
    except (KeyError, ValueError, IndexError):
        # A malformed placeholder must not break a command or the poll loop.
        return template
