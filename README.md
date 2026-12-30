# Canvas LMS 助手（AstrBot 插件）

把 [nonebot-plugin-canvas-lms](https://github.com/WorldHim/nonebot-plugin-canvas-lms) 的 Canvas 查询、更新推送和截止提醒能力移植到 **AstrBot 4.30+**。本目录是按 AstrBot 的配置、消息组件、事件和插件生命周期重新实现的版本，不是对 NoneBot 适配层的简单改名。

- 版本：`1.0.0`
- 基线：AstrBot `>=4.30.0`，使用 **AstrBot 4.30.5** 完成自动化验证
- 运行环境：Python `>=3.12`
- 推送对象：**QQ 官方机器人私聊（C2C）**，通过 AstrBot 的 QQ 官方适配器发送
- 许可证：[AGPL-3.0](LICENSE)，原项目及作者见文末

## 功能

- 查询当前 Canvas 用户、课程、作业、公告、待办和课程文件树。
- 查看单个作业/公告详情、助教附件和正文图片卡片。
- 按 `all / past / overdue / undated / ungraded / unsubmitted / upcoming / future` 过滤作业。
- 自动发现课程、作业、公告的新增、修改和删除；只把有变化的项目推送到配置的聊天。
- 截止提醒：按配置的提前小时数分阶段提醒，并可在截止后补发一定天数内错过的提醒。
- 删除作业和课程时优先推送；课程移除时不再为它名下的作业/公告单独发送删除通知。
- 每次提醒只发送一次；已提交、已评分或待批阅的作业不提醒；已读状态变化不算内容更新。
- 运行语言 `zh-CN`（默认）或 `en-US`；回复、按钮、通知和提醒都跟随插件配置，WebUI 文案跟随 AstrBot 界面语言。两种语言共用通用 emoji，不依赖平台专属表情。
- 无 `/canvas subscribe`、取消订阅或订阅文件：**推送聊天完全在 AstrBot 插件配置的会话选择器中选择**。

## 安装

1. 将整个 `astrbot_plugin_canvas_lms/` 目录放入 AstrBot 的 `data/plugins/`，或通过 WebUI 上传插件包后重启/重载 AstrBot。
2. 安装插件依赖（如果 AstrBot 没有自动安装）：

   ```bash
   python -m pip install -r requirements.txt
   ```

   本插件新增的第三方依赖只有 `canvasapi>=3.6.0` 和 `tzdata>=2024.1`；其余由 AstrBot 4.30 提供。
3. 在 AstrBot WebUI 的插件设置中填写 Canvas 和推送配置，启用插件。
4. 在机器人私聊中发送 `/canvas help`，或发送 `/canvas` 查看当前用户。

> 插件不会在加载时调用 Canvas。首次成功轮询只建立本地基线，不把已有课程/作业/公告当作新增推送；进入提醒窗口的未提交作业可以在首次轮询后收到提醒。之后删除或损坏状态文件会重新建立基线。

## 配置

配置定义见 `_conf_schema.json`，WebUI 的界面翻译在 `.astrbot-plugin/i18n/`。

| 配置键 | 默认值 | 说明 |
| --- | --- | --- |
| `canvas_base_url` | 空 | Canvas 站点根地址，必须为 `http://` 或 `https://`，例如 `https://canvas.example.edu`。可包含 Canvas 部署路径，但不允许查询串、片段或用户信息。末尾 `/` 会被去掉。 |
| `canvas_access_token` | 空 | Canvas Access Token，必填。WebUI 中以密码字段显示；它保存在 AstrBot 的插件配置中，请保护 AstrBot 配置文件和备份。 |
| `canvas_push_targets` | `[]` | **在会话选择器中选择**一个或多个 QQ 官方机器人私聊。必须选择满足 `平台实例ID:FriendMessage:<用户会话ID>` 且平台适配器为 `qq_official` / `qq_official_webhook` 的会话。可先给机器人发送一条私聊，会话才会出现在选择器里。不要推送群聊或频道。 |
| `canvas_allow_users` | `[]` | 允许使用 `/canvas` 指令和按钮的 AstrBot 发送者 `user_id` 列表；支持列表或逗号/空白分隔的字符串。**默认留空会拒绝所有来源**。 |
| `canvas_allow_sessions` | `[]` | 允许使用指令和按钮的完整 UMO 会话标识列表（如 `平台实例ID:FriendMessage:<用户会话ID>`）；支持列表或逗号/空白分隔的字符串。**默认留空会拒绝所有来源**。 |
| `language` | `zh-CN` | 机器人回复语言：`zh-CN` 或 `en-US`。不支持的值回退为中文。 |
| `canvas_poll_interval_minutes` | `5` | 自动轮询间隔，整数且至少 1 分钟。修改后在下一轮循环唤醒时生效。 |
| `canvas_remind_hours` | `[24, 12, 6, 3, 0]` | 截止提醒提前小时数。必须是严格递减的非负整数；也可用逗号分隔的字符串配置。`0` 表示到达截止时刻的窗口；宽限天数内仍可补发错过的提醒。 |
| `canvas_remind_grace_days` | `90` | 截止后允许补发提醒的天数，`0` 表示不补发。 |

### 访问控制

- 所有 `/canvas` 文本指令（包括 `help`）以及导航、附件按钮回调都先校验来源。两项白名单均为空时默认拒绝；配置后，发送者 `user_id` 命中用户列表，或完整 UMO 命中会话列表，即可使用。未授权请求不会访问 Canvas 或下载附件。
- 白名单只控制谁能操作插件；轮询推送仍发往 `canvas_push_targets` 中选择的 QQ 官方私聊，二者独立配置。

### 显示时区

插件不单独设置时区，直接使用 AstrBot 主配置的 `timezone`（在 AstrBot 设置中修改，默认 `Asia/Shanghai`）。命令、更新推送和截止提醒共用这个时区；时间格式为 `YYYY-MM-DD HH:mm`，相对时间按所选语言显示。时区为 IANA 名称，如 `Asia/Shanghai`；为空或无效时退回运行 AstrBot 的主机本地时区。推送是全局后台任务，因此不读取某个聊天会话的时区覆盖值。

### 推送目标如何生效

- 配置中的目标列表会被去重。没有目标时，命令仍可查询，但不会轮询推送。
- 每个目标必须是 **QQ 官方机器人私聊**。群聊、频道、其他平台（如 Telegram）或不属于 QQ 官方的适配器都会被拒绝。
- 所有选中的平台实例必须在线。任一目标格式错误、类型不符或平台离线时，本轮不调用 Canvas，也不会推送部分目标；修正配置/恢复平台后的下一轮再继续。
- 多个目标按顺序逐个发送。推送和提醒不绑定某个命令会话，因此不需要用户先订阅。
- **投递语义为至少一次**：只有全部目标、全部消息发送成功后才提交变化基线及提醒标记。若中途失败，可能有目标已经收到旧通知，重试时这些通知会再次发送；不会出现“部分成功却提前记为已提醒”。失败的摘要保存在状态文件的 `last_error` 中，刷新后下一次成功会清空。

### 状态与临时文件

- 本地基线：`<AstrBot 数据目录>/plugin_data/astrbot_plugin_canvas_lms/state.json`，单账户、单份全局基线，不同步原 NoneBot 插件的订阅和状态。
- 状态采用临时文件 + `fsync` + 原子替换，更新由进程内异步锁串行化。状态带 `schema_version` 并校验课程、作业、公告与提醒标记的嵌套类型；结构损坏或版本不兼容时，原文件会改名隔离为同目录的 `state.json.corrupt-*.bak`，再按未初始化状态重建基线。文件不存在或不可读时也视为未初始化。
- 手动刷新和后台轮询共用同一轮询锁；手动刷新遇到后台正在轮询时只回复“正在运行”，不会并发重复推送。
- 附件下载到同目录下的 `tmp/`，发送或降级后立即删除；插件初始化时清理超过 24 小时的残留文件。权限错误等系统异常不会被伪装成“已投递”。

## 指令

发送 `/canvas` 系指令。`/canvas` 不带参数等价于 `/canvas user`。所有列表都附 `[ID …]` 和 Canvas 链接；课程、作业、公告与待办列表只展示前 20 条并注明剩余条数，按钮也只对应这 20 条；其余条目可直接用文字指令按 ID 访问。

| 指令 | 作用 |
| --- | --- |
| `/canvas`、`/canvas user` | 当前 Canvas 用户 ID、姓名和快捷按钮。 |
| `/canvas help`、`/canvas --help` | 查看中/英文帮助。 |
| `/canvas courses` | 列出可用的活跃课程（ID、代码、名称、链接）。 |
| `/canvas course <course_id>` | 课程详情：名称、ID、代码、学期、教师、链接；附作业/公告/文件按钮。 |
| `/canvas assignments <course_id> [--bucket <bucket>]` | 列出作业。默认 `all`；支持 `--bucket future` 或 `--bucket=overdue`。 |
| `/canvas assignment <course_id> <assignment_id>` | 作业详情、提交/评分状态、正文图片和安全附件按钮。 |
| `/canvas announcements <course_id>` | 列出公告；未读以 🔔 标识，但已读状态不会触发推送。 |
| `/canvas announcement <course_id> <topic_id>` | 公告详情、正文图片和附件按钮。 |
| `/canvas todo` | 当前用户的 Canvas 待办作业。 |
| `/canvas files <course_id>` | 课程文件夹/文件树、锁定状态和 Canvas 文件页链接。 |
| `/canvas attachments <course_id> assignment <assignment_id>` | 通过文字指令获取作业附件（按钮的等价后备）。 |
| `/canvas attachments <course_id> announcement <topic_id>` | 通过文字指令获取公告附件。 |
| `/canvas refresh` | 立即执行一次轮询：首次建立基线，或发送更新/提醒到配置的目标；再向调用者回复本次结果摘要（已发送的更新项数和提醒条数）。 |

作业过滤桶：`all`（全部）、`past`（已过截止）、`overdue`（逾期未提交）、`undated`（无截止时间）、`ungraded`（未评分）、`unsubmitted`（未提交）、`upcoming`（即将到期）、`future`（未来）。具体划分由 Canvas API 的 `bucket` 参数决定。

数字 ID 必须是正整数。参数中可用单引号或双引号（由 shell 风格解析），引号不匹配会给出本地化错误提示。未知子命令、旧版 `/canvas subscribe`、`/canvas unsubscribe` 都只返回用法错误，不会创建订阅。

## 按钮、正文和附件

- AstrBot 4.30 的通用 `ActionRow` / `Button` 会被转换为 QQ 官方内联键盘。按钮回调 ID 带 `canvas_lms:nav:` 或 `canvas_lms:att:` 前缀，且同一条消息内唯一；长度、行数、每行按钮数按 QQ 上限截断/校验。导航按钮的降级文字是对应的 `/canvas …` 命令。不识别的前缀不会被本插件消费。
- 连续发送文本分块、正文图片、附件文件或降级链接时，每两条之间等待 0.5 秒；首条立即发送，发送失败即中止该次剩余发送，附件失败仍按既有规则退回到公开链接。
- 回调数据经过白名单校验：导航只允许查询子命令，附件只接受 `assignment` / `announcement` 和正整数 ID。非法或已失效的回调会得到本地化提示，不会访问 Canvas；按钮状态不保存用户数据，可从任意会话重新打开。
- 按钮回调带 24 小时有效期，过期后点击会收到本地化失效提示；聊天中的降级文字命令（`/canvas …`）不受该时限影响，仍可继续使用。
- 作业和公告的正文先做 HTML 白名单净化：去掉脚本、样式、iframe、表单、SVG、事件属性、危险链接和外部资源；再只把 **同一 Canvas 源** 的 `/files/<id>` 图片用当前 Canvas Token 下载并以内联 data URI 渲染。最多 20 张、单张 10 MiB、总计 20 MiB，图片下载最多 4 个并发并设 60 秒总预算，超时未完成的图片会被移除；原始正文最多取 20,000 个字符。外部图片被移除。
- 正文卡片通过 AstrBot 的 `html_render`（t2i）渲染为图片发送，单次渲染有 30 秒超时。**如果 AstrBot 未配置可用的渲染服务、渲染失败或超时，会发送普通文字结果并附上提示**，不会阻塞指令；此时请打开文字中的 Canvas 链接阅读正文。
- 附件来自 Canvas 附件字段和正文中的 `/files/<id>` 链接，按文件 ID 去重；每个文件最大直接下载 50 MiB。下载采用流式分块读取，发现响应长度或累计字节超过上限时立即中止并关闭响应；每个文件有独立的 30 秒超时。后台同步请求最多同时保留 6 个工作线程，外层超时不会提前释放仍在运行的线程槽，满槽时快速失败并降级为链接。下载成功后经 AstrBot 的 QQ 官方适配器上传为文件消息；单文件发送失败后继续尝试其余文件，并把失败项和原本无法下载的项合并为 Canvas 链接用文字发送。链接始终是 Canvas 文件 URL，不会把本地临时路径作为降级链接。
- 平台不支持文件消息、上传失败或超过大小限制时，附件按钮仍会产生可复制的链接；下载/发送失败不会让轮询状态误判为已成功。

## 轮询、变化与提醒语义

1. 只加载一次可见活跃课程列表，复用返回的课程对象逐个获取作业（含提交状态）和公告，构造规范化快照；每门课只发两次列表请求，整轮快照拉取设有 120 秒总超时预算。
2. 首次成功轮询仅保存基线与时间戳（除非已有进入提醒窗口的作业需要提醒）。
3. 后续轮询比较 `courses`、`assignments`、`announcements` 的规范化内容；公告的 `read_state` 和本地提醒标记 `if_reminded` 不参与差异。
4. 变化按课程、作业、公告分组，每 5 项一批，发送带详情/附件按钮的通知。若只改变了当前不显示的字段（例如附件有无），只提交基线，不发送“无可见变化”的通知，也不会把手动刷新回报成已发送更新。
5. 截止提醒按配置小时窗口判断：例如默认配置下，剩余 `(12h, 24h]` 是 24 小时提醒，`(6h, 12h]` 是 12 小时提醒，`(3h, 6h]` 是 6 小时提醒，`(0h, 3h]` 是 3 小时提醒，`[-90d, 0h]` 是截止时/宽限期内的 0 小时提醒。若某个阶段被跳过，进入后续窗口时仍按对应阶段提醒。
6. 已提交/已评分/待批阅（`submitted`、`graded`、`pending_review`）或无截止时间的作业不产生截止提醒。`if_reminded` 标记只在整批投递成功后写回；修改截止时间后旧标记不会直接沿用。
7. 发送全部成功才提交当前快照和提醒标记。若修改了 Canvas 配置（URL/Token），客户端缓存按 URL 与 Token 摘要区分；配置变化不会隐式清空已有状态基线。
8. 后台任务在 `initialize` 中创建，首次等待一个轮询间隔后运行，此后串行循环；连续失败时按 `基础间隔 × 2^连续失败次数` 指数退避，最多放大 16 倍，成功后复位。重复失败只在首次、错误变化或每第 5 次写 warning，恢复时写一条 info；`terminate` 会取消并等待任务结束，重复启用不会残留多个轮询器。

## 故障排查

- **提示没有推送聊天**：在 WebUI 的“推送聊天”列表中选择 QQ 官方机器人私聊，而不是群或频道。先给机器人发一条私聊，使会话成为 AstrBot 的已知会话。
- **提示平台离线或非 QQ 官方**：确认对应 QQ 官方适配器在线且实例 ID 与所选会话一致；Webhook 适配器也可用，实例 ID 以 AstrBot 为准。
- **Canvas 认证/权限错误**：重新生成 Token，确认该 Canvas 用户能访问目标课程、作业、公告、文件。错误文本不会回显 Token。
- **命令无响应**：确认 AstrBot 已启用插件、插件依赖安装成功，并查看 AstrBot 的插件日志。命令入口是 `/canvas`。
- **正文只有链接、没有图片**：配置 AstrBot 的 t2i/自定义模板渲染服务后重试。正文图片只内联同一 Canvas 源上的 Canvas 文件；外部图源和 SVG data URI 会被丢弃。
- **附件变成链接**：文件超过 50 MiB、下载失败或 QQ 上传失败时会自动降级；优先在 Canvas 登录状态打开链接。
- **重复收到更新/提醒**：某个目标或某条消息在前一轮投递失败，下一轮按至少一次语义重试。查看日志后确认平台在线和 QQ 主动消息额度。QQ 官方接口可能对主动消息有额度/策略限制，需自行确认机器人账号权限。
- **配置修改何时生效**：插件配置和 AstrBot 的 `timezone` 在每次命令及下一次轮询时实时读取；轮询间隔在下一轮循环唤醒时读取。修改 AstrBot 时区不需要改插件配置。

## 验证与开发

```bash
cd astrbot_plugin_canvas_lms
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check main.py canvas_lms tests
```

- 测试使用本地 Fake Canvas API、内存/临时状态、模拟 AstrBot sender，不访问真实 Canvas 或 QQ；覆盖配置校验、双语、命令解析、API 异常映射、HTML 净化、附件降级、差异/提醒边界、投递失败重试、按钮约束和插件入口生命周期。
- 若 AstrBot 4.30.5 尚未安装到当前 Python，可把它加到 `PYTHONPATH` 后运行测试；集成测试通过 `astrbot.__file__`/导入验证必须使用 4.30 基线。
- 开发验证环境：Windows、Python 3.12、AstrBot 4.30.5 源码、`canvasapi 3.6.0`。当前没有可用的真实 Canvas 站点、QQ 机器人凭据和 AstrBot 运行实例，因此 **真实 QQ C2C 的在线发送/上传和真实 Canvas 端到端流程未做线上验证**；已对 AstrBot 4.30.5 的 Star、命令/按钮处理器注册、`Context.send_message` 链、`html_render`、QQ 官方键盘解析和附件解析路径进行集成验证。上线前请在测试机器人中做一次真实私聊推送与附件发送。

### 目录

```text
main.py                  AstrBot Star 入口：/canvas、按钮回调、生命周期
canvas_lms/
  settings.py            配置校验
  api/service.py         canvasapi 异步封装、错误映射、文件下载
  core/                  时间、文件名、文件树与规范化记录
  renderers/             纯文字渲染、正文 HTML 净化/图片内联/CSS 模板
  poll/                  快照获取、差异、提醒、通知渲染、串行轮询器
  commands.py            指令语法与平台无关命令服务
  attachments.py         附件发现、下载、安全临时文件名与降级
  astrbot_adapter.py     UMO 校验、ActionRow、消息链、文件与正文图发送
  i18n.py                机器人回复双语目录
_conf_schema.json        AstrBot 配置定义
.astrbot-plugin/i18n/    WebUI 中英文案
tests/                   pytest 测试
```

## 范围与限制

- 仅以 QQ 官方机器人私聊作为推送适配目标；不推送群聊/频道，也不为其他平台实现专属适配。
- 单 Canvas 账号、单份本地基线；不提供多用户隔离或每人独立订阅。共享一个 AstrBot 插件实例的用户会看到同一个 Canvas 账号的查询结果。请只在受信任的机器人/会话中使用。
- 不做 Canvas 写入操作（不提交作业、不发公告等），只查询 Canvas API；发送图片和文件时只在内存/临时文件中处理，并按上述策略清理。
- Canvas API 版本、站点策略、Token 权限、QQ 主动消息额度和 AstrBot 的 t2i 配置都可能影响线上行为。无法在线验证的部分已在“故障排查”中列出。

## 来源与许可

原项目：[WorldHim/nonebot-plugin-canvas-lms](https://github.com/WorldHim/nonebot-plugin-canvas-lms)。本目录的 AstrBot 版本保留原项目的功能目标、文案主题与 AGPL-3.0 许可，重新实现了 AstrBot 配置、指令服务、消息组件、按钮回调、渲染、轮询状态与发送层；原仓库未修改。原始 `LICENSE` 随本目录一并保留；再分发时请遵守 AGPL-3.0 的源码提供与相同许可证要求。
