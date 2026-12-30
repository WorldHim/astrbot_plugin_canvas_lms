# Canvas LMS 插件代码审查报告

- 审查对象：`astrbot_plugin_canvas_lms`（版本 `1.0.0`）
- 审查日期：2026-12-30
- 运行基线：Python `3.12.10`、AstrBot `4.30.5`（审查前本机为 `4.29.4`，已升级）、canvasapi `3.6.0`
- 验证结果：`165 passed, 1 warning`（包含 AstrBot 集成测试）
- 说明：测试使用 Fake Canvas API、内存/临时状态与模拟 AstrBot sender；真实 Canvas 站点和 QQ 官方线上发送仍未验证。

审查原则：按实用性判断缺陷；即使某个行为继承自原版，只要实际使用中会产生问题，也列为缺陷或优化项。

## 一、已确认缺陷

### 1. 状态文件嵌套结构损坏会让轮询永久卡死（高）

**位置**

- [storage.py](canvas_lms/storage.py#L28-L38)：`_normalize_state`
- [diff.py](canvas_lms/poll/diff.py#L45-L50)：`_diff_items`
- [runner.py](canvas_lms/poll/runner.py#L142-L148)：读取状态并执行差分

**问题**

`_normalize_state` 只校验了顶层字段类型；如果状态文件是合法 JSON，但 `assignments`、`announcements` 等内部嵌套值类型错误，例如：

```json
{"courses": {"1": {}}, "assignments": {"1": "broken"}}
```

`diff()` 会直接对字符串调用 `.get()`。同时，差分调用位于 `PollRunner._poll` 的当次 `try` 保护之外，异常会逃到后台循环并被当作“意外失败”记录，但损坏的状态不会被修正。

**复现证据**

对上述状态调用 `diff()` 得到：

```text
AttributeError: 'str' object has no attribute 'get'
```

**影响**

- 每次轮询都会在同一位置失败，状态不会自行恢复；
- 手动 `/canvas refresh` 也只能返回通用内部错误；
- 必须人工删除或修复 `state.json` 才能恢复。

**修复方向**

- 给状态增加 `schema_version`；
- 对课程、作业、公告及提醒标记做完整嵌套校验；
- 校验失败时把原文件隔离备份并重建基线；
- 将差分、提醒计算与状态提交纳入统一的异常处理，并写入 `last_error`；
- 增加嵌套结构错误的回归测试。

### 2. 提醒窗口边界错误：`grace_days=0` 时 0 小时档完全失效（高）

**位置**

- [reminder.py](canvas_lms/poll/reminder.py#L12-L42)

**问题**

`_stage_bounds` 把最后阶段下界设为 `-grace_days`，`_get_reminder_stage` 使用：

```python
if bounds[stage + 1] < remaining <= bounds[stage]:
```

当 `canvas_remind_grace_days = 0` 时，最后一个 0 小时档的区间变成 `0 < remaining <= 0`，条件永远不成立。配置项允许 0，README 也把 `0` 描述为“到达截止时刻的窗口”，但该档实际上永远不会发送。

另外，默认 90 天时，恰好落在 `-90 天` 边界的作业也因严格小于号被漏掉，与 README 声明的 `[-90d, 0h]` 不一致。

**复现结果**

```text
grace=0,  remaining=0s       -> []
grace=0,  remaining=-1s      -> []
grace=0,  remaining=3600s    -> [stage 3]
grace=90, remaining=-90d     -> []
grace=90, remaining=-90d+1s  -> [stage 4]
```

**修复方向**

- 明确最后一个阶段与宽限期的边界语义，单独处理截止时刻；
- 统一使用明确的开闭区间，避免上下界相等时区间为空；
- 补充 `grace_days=0`、正好截止、正好宽限边界的测试。

### 3. 正文内联图片达到 20 张上限后，误删已缓存图片的重复引用（中）

**位置**

- [body.py](canvas_lms/renderers/body.py#L359-L391)：`inline_canvas_images` 内的 `resolve`

**问题**

`resolve()` 先判断 `inline_count >= MAX_INLINE_IMAGES`，之后才检查 `cache[file_id]`。当已有 20 张唯一图片后，后续再次引用其中已内联的图片，会在查缓存前直接返回 `None`，渲染器随即把该图片的 `src` 删除。

**复现结果**

输入 20 张唯一图片加 1 张已出现图片的重复引用：

```text
fetch_calls = 20
inlined_imgs = 20     # 正确应为 21 个引用
```

**影响**

长正文中靠后的重复图片会显示为破图/空白，即使它早已下载并内联过。

**修复方向**

把缓存命中检查移到数量上限检查之前，或按“唯一图片数”计数而不是按引用顺序提前拒绝。

### 4. 轮询存在严重的网络请求放大（中高，性能/可靠性）

**位置**

- [service.py](canvas_lms/api/service.py#L191-L222)
- [fetch.py](canvas_lms/poll/fetch.py#L34-L61)

**问题**

`list_assignments` 和 `list_announcements` 每次都会重新调用 `get_course`，然后才请求作业/讨论区；`fetch_snapshot` 再顺序遍历每门课。

每轮轮询的网络请求数为：

```text
1（课程列表） + 4 × 课程数
```

所有请求串行执行，单次超时 15 秒。10 门课即 41 次请求；最坏情况耗时远超 300 秒默认轮询间隔，期间轮询锁一直被占用，手动刷新只能得到“正在运行”。

**优化方向**

- 直接复用 `list_courses` 返回的课程对象，去掉每门课的重复 `get_course`；
- 将每门课请求降到 2 次，或在总并发/总超时限制下有界并发；
- 为整轮轮询设置总超时预算；
- 命令路径上的 `get_assignment`、`get_course_files` 等也应避免重复拉取课程对象。

### 5. 附件下载保护不完整，超时任务会残留（中）

**位置**

- [service.py](canvas_lms/api/service.py#L151-L172)：`_call`
- [service.py](canvas_lms/api/service.py#L265-L287)：`download_file_bytes`

**问题**

- canvasapi 是同步库，插件通过 `asyncio.to_thread` 放到后台线程执行；外层等待超时后，工作线程仍会继续运行。连续超时会堆积线程和网络请求。
- `download_file_bytes` 先调用 `get_contents()` 把完整响应读入内存，再检查 `max_bytes`；实际下载内容可能远超 50 MiB 限制。

**优化方向**

- 限制超时后的并发重试数量，避免线程无限累积；
- 改为流式/分块读取并在达到上限时立即中止；
- 对每个文件下载设置独立且更短的超时，超时后记录并降级为链接。

## 二、实用性与安全风险

### 6. 任何能给机器人发指令的人都能查询单一 Canvas 账号（安全设计）

`/canvas` 指令、附件按钮、`/canvas refresh` 均没有发送者或会话白名单校验，而插件只维护一份单账号 Canvas Token。README 最后也说明“共享一个 AstrBot 插件实例的用户会看到同一个 Canvas 账号的查询结果”，但这在群聊、多人机器人或半公开机器人中风险较高。

**建议**

- 增加允许的用户/会话白名单；
- 至少限制附件下载和 `refresh`；
- 对按钮回调同样检查来源会话。

### 7. 正文 HTML 渲染没有超时保护（中）

**位置**

- [astrbot_adapter.py](canvas_lms/astrbot_adapter.py#L191-L208)

**问题**

`AstrBotBodyRenderer.render` 只捕获异常，没有给 `html_render` 调用设置超时。t2i 渲染服务卡住时会长期占住对应命令处理。

**建议**

为渲染调用设置超时，超时后按现有降级路径返回普通文字和提示。

### 8. 附件查询没有校验目标确实为公告（低）

**位置**

- [service.py](canvas_lms/api/service.py#L255-L263)：`get_announcement_files`

**问题**

公告详情 `get_announcement` 会检查 `is_announcement`，但附件获取接口对任意讨论区 topic 都提取附件。虽然仍受同一 Canvas Token 权限约束，行为上应与公告详情保持一致。

### 9. 英文文案存在明显拼写错误，且被测试锁定（低）

**位置**

- [i18n.py](canvas_lms/i18n.py#L164-L291)
- [.astrbot-plugin/i18n/en-US.json](.astrbot-plugin/i18n/en-US.json#L25-L35)

**示例**

`Automatic poll interval`、`Deadline reminder hours`、`Announcements`、`graded`、`expired`、`quotes`、`malformed`。

内部标识符可以保持兼容，但用户可见英文应修正，并同步更新把错误拼写作为断言的测试。

## 三、其他优化建议

- **失败退避与日志降频**：Canvas 连续失败时目前固定间隔重试并重复写日志；建议指数退避。
- **正文图片有界并发**：最多 20 张图片现在顺序下载，每张可达 10 MiB；可在总字节和总超时限制下并发下载。
- **发送节流与长列表分页**：列表即使超过 20 条仍会全量拆成多条 3000 字消息连续发送，容易触发 QQ 主动消息额度；建议文字层也分页或限制展示数量。
- **事件顺序确定化**：`diff` 遍历 `set(...)`，通知顺序会随运行变化；按 ID 排序可让消息和批次更稳定。
- **死代码清理**：如 [course.py](canvas_lms/renderers/course.py#L9-L12) 的 `course_title` 未被使用且硬编码中文；`TargetResolution`、`DeliveryError`、`record_field` 等也未使用。
- **增加回调超时**：按钮回调数据持久化在 AstrBot 的回调注册表中；`build_action_rows` 构造 `ActionRow` 时未设置 `action_timeout`，长期运行的机器人可能积压回调记录。

## 四、修复优先级建议

1. **P0**：状态嵌套校验与损坏恢复；提醒窗口边界；内联图片缓存顺序。
2. **P1**：轮询请求合并/有界并发；附件下载大小保护与超时线程控制；指令白名单。
3. **P2**：HTML 渲染超时；公告附件类型校验；英文文案修正；发送节流；死代码与顺序确定化。

## 五、验证与测试补充

- 升级到 AstrBot `4.30.5` 后完整测试通过：`165 passed, 1 warning`。
- 以下问题现有测试均未覆盖，已用纯内存脚本复现：
  - 校验 `grace_days=0` 与精确宽限边界；
  - 校验 20 张后重复图片引用；
  - 校验嵌套状态损坏后的恢复；
  - 校验轮询请求数与总超时。
- 上线前仍需在测试站点确认真实 Canvas 的查询参数行为（如公告过滤、`bucket`、`include`），以及 QQ 官方私聊中的主动投递、文件上传和按钮回调完整链路。
