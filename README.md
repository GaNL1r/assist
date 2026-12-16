# assist · 学习通只读助手

基于 [xuexitong-cli](https://github.com/DanMo661/xuexitong-cli) 改造，保留 `xxt` 命令、`xuexitong_mcp` 包名和桌面小助手。三种入口都能汇总待办，Windows 上共用当前用户加密的配置和会话。

## 快速开始

Windows PowerShell 下使用 Python 3.10 或更新版本。已有仓库和环境的用户可从更新依赖开始。

```powershell
git clone git@github.com:GaNL1r/assist.git
Set-Location assist
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -e .
.\.venv\Scripts\xxt.exe configure     # 首次配置，密码输入时不回显
.\.venv\Scripts\xxt.exe status        # 离线检查本地配置，旧版用户可先运行此命令迁移
.\.venv\Scripts\xxt.exe tasks         # 查询待办
.\学习通小助手.bat                     # 启动后立即返回，助手在托盘常驻
```

下文中的 `xxt` 指虚拟环境中的 `.\.venv\Scripts\xxt.exe`。只用命令行和 MCP 时，可仅安装 `pip install -e .`。未安装命令时也可以用 `python -m xuexitong_mcp.cli`。

## 上海大学教务 · 课表与考试

在 **详情 → 设置 → 上海大学教务** 点 **同步课表和考试** 或 **只同步考试**。校外先连接学校 [aTrust VPN](https://atrust.shu.edu.cn/)，校内网可直连。学年、学期代码都留空时，课表和考试各用对应教务页面的默认学期。手动填写时，两项都用指定学期，常见学期代码为 `3 / 12 / 16`。同步由用户发起，学习通巡检不会触发教务请求。

1. 优先复用已有教务会话。过期时按学校 OAuth2 流程用统一认证会话静默续期。
2. 学校要求登录时，填写学号或工号和统一认证密码。若学校提供两步验证，选企业微信或短信发码，再提交收到的验证码。发码只在手动点击时进行，同一次运行最多每 60 秒发一次。
3. 勾选 **在这台电脑上加密保留登录会话** 可用 Windows 当前用户 DPAPI 保存学校 Cookie（包括服务端签发的 `SHU_OAUTH2`、`JSESSIONID` ） 到 `shu_session.json`。密码和验证码仅用于本次认证。点 **清除会话** 两次会删除本地登录态，课表与考试缓存仍可看。
4. 课表预览需按本科生院校历填写第一教学周的周一（`YYYY-MM-DD`）和学期周数再保存。相同首周会更新原课表，日期重叠的学期需先核对。考试同步后直接用于详情窗考试、今日横幅与待办，教务和学习通分开缓存，展示时按名称和开考时间合并。

**离线导入**支持不超过 2 MB 的 UTF-8 JSON（`courses` 或 `kbList` 数组）及 CSV。将 [CSV 模板](docs/shu-schedule.example.csv) 复制到仓库外，按每个上课时段一行填写课程名称、星期、节次、周次，教室和教师可选。用 `第1-2节` 避免表格软件自动转为日期，含英文逗号的周次用双引号包裹。课表按用户确认的教学周生效，学期外使用学习通课表。临时调课和节假日补课仍需核对。个人导入文件和导出的日历文件是明文。

命令行从仓库目录运行，与桌面共用 `XXT_HOME`。写入缓存前请退出同一数据目录下的桌面助手，以免两个进程分别持有旧缓存。

```powershell
.\.venv\Scripts\python.exe -m assistant.shu_cli sync --exams-only --remember
.\.venv\Scripts\python.exe -m assistant.shu_cli sync --first 2026-09-14 --weeks 16
.\.venv\Scripts\python.exe -m assistant.shu_cli sync --year 2026 --term 12 --exams-only --no-login
.\.venv\Scripts\python.exe -m assistant.shu_cli clear
```

仅使用 `sync` 时预览课程时段数并更新考试，通过 `--first` 与 `--weeks` 确认保存课表。日期与学期代码是填写示例，请按教务页面和校历选择。Assist 只连接教务和统一认证，始终使用标准 HTTPS 证书校验。旧版加密保存的统一认证会话仍可复用。协议与同步细节见[教务直连接入说明](docs/shu-webvpn.md)。

## 待办汇总和读取失败提示

- 桌面待办和 `xxt tasks` 默认按本学期课表里的课程和班级编号匹配，缺少课程编号时才按课名匹配。汇总内容包括未交作业、进行中的课堂活动、未完成的课程任务包和章节任务点。考试来自学校考试列表，保留待开考和进行中且未交卷的考试。
- 未来事项按时间排序。待开考的考试用开考时间，进行中的考试用结束时间。截止未知的项目仍显示，逾期未交的作业排在最后。24 小时筛选包含刚好 24 小时的项目。
- 「活动」同时包含课堂活动和任务包。每个任务包展示名称和可用的完成进度，暂不展开子任务。章节任务点按课程和班级合为一项，另计剩余点数。同课不同班分别统计。
- 读取失败时列出课程、班级和来源，其他来源正常展示。桌面保留失败部分的旧条目并标记「上次同步」，旧的截止时间不会触发新的作业提醒。点提示文字可展开详情，点「刷新重试」重新查询。只有数据完整且没有待办时才显示空状态。
- 桌面详情窗可搜索课程或标题。手动忽略只影响桌面作业和相应提醒。桌面按巡检间隔更新，章节进度默认每日刷新，也可手动重试。

```powershell
xxt tasks --urgent               # 只列未来 24 小时的事项
xxt tasks --refresh --json       # 重新读取课程和作业列表，返回结构化报告
xxt tasks --all-courses          # 包括课表外的网课与往年课，逐课读取耗时更长
```

`tasks --json` 返回 `complete`、`issues`、`warning`、`total`、`counts`、`points_left`、`urgent` 和 `items`。`--urgent` 只过滤 `items`，统计值仍覆盖本次查询范围。`time` 为 ISO 8601 时间或 `null`。新报告不含作业详情链接、密码或会话内容，课程名和标题仍属于个人信息。

脚本应先检查 `complete`。若为 `false`，命令返回 **退出码 4**，此时即使 `items` 为空也可能有遗漏。`hw`、`hw-ls` 和 `exam` 读取到部分结果时也使用退出码 4，并向标准错误输出提示。登录失败返回 2。

MCP 工具 `get_task_overview(urgent_only=False, refresh=False)` 默认汇总全部课程。可传 `urgent_only=True` 只列紧急事项，或 `refresh=True` 跳过短期列表缓存。

![待办详情、搜索和失败重试（模拟数据）](docs/assist-tasks.png)

## 本地存储和隐私

- Windows 用 `xxt configure` 在本地交互配置，不经过 MCP 对话或命令行参数，也不发起登录请求。更新密码时重新运行并重启助手。另可设置 `CHAOXING_PHONE` 和 `CHAOXING_PASSWORD` 环境变量。请避免把密码发给聊天客户端或写进命令历史。
- Windows 使用 DPAPI 的当前用户范围加密 `config.json`、`session_cookies.json`、`settings.json`（含邮件授权码）和 `store.json`（课表、待办、通知等）。第一次读取旧版明文文件时，先在内存中加密并验证解密结果，再原子替换原文件。加密或解密失败会报错并保留原文件。迁移前请关闭旧版助手，迁移后旧版本无法直接读密文。历史备份不随之迁移。
- `XXT_HOME` 可以指定数据目录，各入口应使用同一目录。源码运行默认使用仓库根目录，兼容以前放在包目录的配置。独立打包程序默认使用可执行文件所在目录，非 editable 安装默认使用用户主目录下的 `.assist`。`xxt status --json` 能查看实际目录。切换账号请使用单独的 `XXT_HOME`，防止混用会话和课表缓存。
- 通常只有原电脑上的原 Windows 用户可以解密。同一用户权限下运行的程序也能解密。加密仅保护存储文件，无法保护屏幕、导出文件、终端输出、可选邮件通知或 MCP 客户端留存的查询结果。不要提交或分享这些文件。
- 其他系统建议用环境变量，登录会话仅保留在内存中。旧版明文账号文件仍可读取，普通缓存未加密，`configure` 不会写出明文密码。

本地存储参考 [UniversityTodos](https://github.com/linpigeon/UniversityTodos) 的 DPAPI 方案，待办聚合与分来源失败提示参考 [chaoxing-list](https://github.com/Cooanyh/chaoxing-list)。新增功能使用模拟数据和 Windows 本地加解密测试，尚未使用真实账号验证各学校返回的页面格式。

## MCP 工具列表（17 个）

| 工具 | 功能 | 关键参数 |
|---|---|---|
| `login` | 登录，Windows 加密保存会话，建议不传参数 | `phone?`, `password?` |
| `get_profile` | 个人资料（姓名/学校/uid/fid/学年学期） | 无 |
| `get_schedule` | 课表；传 `week` 看某一周（含真实日期），不传看全学期汇总 | `week?` |
| `export_schedule_ics` | 全学期课表导出 .ics 日历（学校真实节次时间，含课前 30 分钟提醒） | `save_dir`, `filename?` |
| `list_courses` | 我学的全部课程（含 courseid/clazzid/cpi） | 无 |
| `list_materials` | 课程资料区文件列表，支持文件夹逐层下钻 | `course`，`folder_data_id?`，`folder_enc?` |
| `find_materials` | 资料区按关键词递归搜索（免一层层翻文件夹） | `course`, `keyword`, `max_depth?` |
| `download_material` | 下载资料文件到本地 | `course`, `data_id`, `save_dir`, `filename?` |
| `list_homework` | 课程作业列表（序号/名称/提交状态/完成进度） | `course` |
| `get_homework_detail` | 单份作业详情（题量/满分/作答起止时间/得分） | `course`, `index` |
| `get_task_overview` | 汇总作业、考试、章节任务点、课堂活动和任务包，提示读取失败项 | `urgent_only?`, `refresh?` |
| `get_homework_deadlines` | 全课程未交作业截止看板（未来→已过期排序；逐份查详情，稍慢） | `course?`, `horizon_days?` |
| `list_exams` | 全校考试安排（时间/时长/状态/分数） | 无 |
| `list_chapters` | 课程章节树 + 任务点完成进度 | `course` |
| `get_progress_overview` | 全课程任务点进度一览（未完成多的在前；逐课查询，稍慢） | 无 |
| `list_notices` | 通知中心（支持关键词过滤/未读过滤，正文摘要 160 字） | `unread_only?`, `limit?`, `keyword?` |
| `list_pan_files` | 个人云盘文件列表，支持文件夹下钻 | `folder_id?` |

### 用法示例

```text
用户: 我第 3 周有哪些课？星期几上课？
 → get_schedule(week=3)        # 每个安排带真实日期（如 09-16 周三）

用户: 把这学期课表导进手机日历
 → export_schedule_ics(save_dir="D:\\课件")   # 得到 .ics，导入日历 App 即可

用户: 最近有什么要交的作业？哪个最急？
 → get_homework_deadlines()    # 按截止时间排序，已过期的单独标出

用户: 哪门课还有任务点没刷完？
 → get_progress_overview()     # 未完成多的排前面

用户: 数字电路这门课还有什么作业没交？
 → list_homework(course="数字电路")

用户: 数字电路作业 1 的截止时间是多久？得了多少分？
 → get_homework_detail(course="数字电路", index=1)

用户: 找一下实验报告模板在资料区哪个位置
 → find_materials(course="数字电路", keyword="报告")

用户: 搜一下通知里提到"考试"的
 → list_notices(keyword="考试")

用户: 把老师传的课件下载到 D:\课件
 → list_materials(course="数字电路") → download_material(course="数字电路", data_id=..., save_dir="D:\\课件")
```

## MCP 客户端配置

`command` 必须是**装了依赖的那个 python** 的绝对路径（Windows 上别写裸 `python`，PATH 里可能指向 Microsoft Store 的占位程序）。三种写法任选其一：

```jsonc
// 1. 源码直接运行（clone 后免安装，路径最不容易出错，首选）
{ "command": "D:/Python/python.exe", "args": ["D:/path/to/assist/xuexitong_server.py"] }

// 2. 模块方式运行（需要 cwd 指向仓库根；部分客户端不支持 cwd，能用 1 就别用 2）
{ "command": "D:/Python/python.exe", "args": ["-m", "xuexitong_mcp"], "cwd": "D:/path/to/assist" }

// 3. pip install -e . 之后用 venv 里命令的绝对路径（GUI 客户端不会激活 venv，裸命令名会找不到）
{ "command": "D:/path/to/assist/.venv/Scripts/xuexitong-mcp.exe" }
// 用的是系统 Python 就换成 D:/Python/Scripts/xuexitong-mcp.exe
```

外层按客户端惯例包一层。ZCode 写在 `~/.zcode/cli/config.json` 的 `mcp.servers` 下；Claude Desktop 写在 `claude_desktop_config.json`、Cline 写在 `cline_mcp_settings.json`、Cursor 写在 `mcp.json`，都放在 `mcpServers` 下：

```jsonc
{
  "mcpServers": {
    "xuexitong": {
      "command": "D:/Python/python.exe",
      "args": ["D:/path/to/assist/xuexitong_server.py"],
      "disabled": false
    }
  }
}
```

> `"disabled"` 是 Cline 的字段，Claude Desktop / Cursor 不认识，照抄可能被当成配置错误——不是 Cline 就删掉这一行。

### 连不上：`MCP error -32000: Connection closed`

客户端启动子进程后对方立刻退出，它只会报这一句，真正的错误在 stderr 里被藏掉了。用配置里的同一条命令手动跑一遍就能看到原因（**在非仓库目录跑**，最接近客户端的真实情况）：

```bat
cd /d C:\    :: cmd 写法；PowerShell 用 cd C:\
D:/Python/python.exe D:/path/to/assist/xuexitong_server.py
# 正常表现：没有任何输出、进程常驻；Ctrl+C 退出。确认没问题再回客户端点 Retry Connection
```

常见原因：

- **用了没装依赖的 python**：`ModuleNotFoundError: No module named 'mcp'` → 在同一个 python 里 `pip install -r requirements.txt`
- **mcp 2.x 配了旧代码**：`No module named 'mcp.server.fastmcp'` → 拉最新代码（已兼容 2.x），或在同一环境 `pip install "mcp<2"`
- **裸 `python` 指向 Store 占位程序**：换成绝对路径
- **用了 `pythonw.exe`**：它没有 stdin/stdout，MCP 必然 Connection closed；只能用 `python.exe`
- **方式 2 没配 `cwd`**：客户端可能在任意目录拉起进程，`-m xuexitong_mcp` 就找不到包 → 换方式 1（脚本绝对路径）
- **缺 `config.json` 且没设环境变量**：服务能起来、连接正常，只是每次工具调用才报登录失败，不会表现为 Connection closed
- **非 editable 安装 + config.json 放仓库根**：工具都在，但每次都报「未提供凭据」→ 改 `pip install -e .`，或设 `XXT_HOME`
- **mcp 1.x 的 stderr 有 `INFO Processing request`**：这是正常日志（走 stderr，不影响协议），不是错误

## 学习通小助手（桌面常驻助手 v4.0）

不想开对话、也不想再点开学习通 App？`assistant/` 是完整的桌面常驻助手：**巡检引擎 + Windows 通知 + PySide6/QML 悬浮窗 + 托盘**，学习通有新作业/资料/通知/出分时主动送达，你只需要看一眼桌面。

```bash
# 首次：建虚拟环境装依赖（一条命令装齐，别手挑）
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
# 日常可双击 学习通小助手.pyw，或在终端运行
.\学习通小助手.bat
```

双击 `学习通小助手.pyw` 可无终端启动。若 `.pyw` 文件关联到编辑器，可双击 `学习通小助手.bat`。批处理窗口可能短暂闪过，助手启动后就会关闭。从已有终端运行时，命令会立即返回，可以直接关闭终端。要结束助手，请右键系统托盘图标，选择「退出」。

### 它替你盯着什么

- **每日自动巡检**（默认 30 分钟一轮，可调）：扫活跃课程的作业列表（含状态变化）、资料区（递归两层）、通知中心、考试安排表；对学习通只读查询、课间 0.8s 节流，做一个温和的人类
- **新增内容分级**：文件名/标题含 作业·HW·实验·报告·考试 → 高优（Toast 弹窗）；老师发的一般通知 → 中优；普通课件更新 → 低优只进时间线
- **出分提醒**：作业从「待批阅」变「已完成」时弹 Toast 并附上「得分 X / 满分 Y」（自动拉详情页取分）；疑似被打回（已交→未交）也会提示
- **考试看板**：新考试安排高优提醒；Today 页横幅倒计时（进行中变红色报结束时间）；考试页按 进行中→未考→已结束 排序，已结束带分数
- **任务点完成度** 按课程显示剩余任务点，课表外的课程可用 `xxt tasks --all-courses` 查询
- **DDL 渐进提醒**：截止前 3 天首次提及 → 1 天前提醒 → 4 小时前升级 → 1 小时前紧急，同一作业每个阶段只提醒一次；已完成/待批阅/手动忽略的作业永不打扰
- **通知中心**：老师/学校通知落盘成列表（未读红点、点开看全文、本地已读）；巡检发现新通知按发件人分级弹
- **人性化规则**：默认免打扰 23:00–07:30；正在上课时自动静默（下课补弹）；红色只留给紧急事项
- **通知通道**：Windows 原生 Toast（进通知中心，**可点击直接跳到对应页面**；windows-toasts 优先、winotify 回退）+ 应用内时间线 + 可选邮件备份通道（SMTP 授权码，默认关）

### 桌面组件模式

双击 `学习通小助手.pyw` 或 `学习通小助手.bat`，右键托盘图标，勾选「桌面组件模式」。也可以进入「详情 → 设置 → 显示模式」，选择「桌面组件」后保存。首次使用默认显示悬浮窗，取消勾选即可切回。已运行的旧版需从托盘退出后重新启动。

![Assist 桌面组件，使用模拟课表和待办](docs/assist-desktop.png)

- 初次使用时，组件靠右偏上放置。鼠标移入后显示操作按钮。拖动时钟移动组件，拖动右下角斜线调整大小。缩放范围为 80% 到 140%，上限随屏幕可用区域调整。点减号折叠，点加号展开。双击托盘或按 `Alt+Shift+C` 显示或隐藏当前组件。
- 点右上角的太阳图标打开「壁纸适配」。可以在 0% 到 100% 之间调整底色不透明度，文字和图标保持清晰。点「自动」恢复亮度适配，点「恢复右侧布局」重置位置和缩放。待办少于四条时列表会收短，展开任务后会按需增高。
- 自动模式按 Windows 静态壁纸的「填充」布局估算组件所在区域的亮度，移动组件后立即更新，换壁纸后最迟在下一次分钟刷新时更新。只在本机内存中缓存一张最长边 240 像素的缩略图，不截屏、不上传图片。不同屏幕使用不同壁纸、平铺或动态壁纸时，建议手动调节底色。
- 课程卡显示正在上课的课程或下一节课。当天课程结束后，它会查看明天的课表。点「24 小时内」筛选临近的待办，点条目展开时间和状态，点「详情」打开完整看板。
- 读取失败时，底部提示数据不完整，可点「重试」刷新待办。保留的旧条目会标记「上次同步」。时钟和倒计时按分钟更新，网络请求沿用原巡检和手动刷新。
- 点眼睛图标隐藏卡片中的课程、教室和任务明细。此开关只影响桌面组件，系统通知和详情窗仍按各自设置显示。显示模式、底色、位置、缩放、折叠和隐私偏好都保存在当前用户加密的 `settings.json` 中。

桌面组件使用同一进程中的 Qt 无边框置底窗口，保留当前系统壁纸，无需 Wallpaper Engine 或本地 Web 服务。`Win+D` 的显示结果可能随 Windows 桌面环境变化，必要时可通过托盘恢复。

### 悬浮窗（FLstyle 工具类设计语言）

- **迷你态**（360×64）：花形印章品牌位 + 三态状态点（上课中蓝呼吸 / 30 分钟内要上课橙 / 平时灰）+ 当前/下一节课与倒计时药丸；点顶栏展开收起；**Alt+Shift+C 全局热键**随时唤起/隐藏；拖拽贴边磁吸
- **展开卡**（360×540，四标签页，白色 Stadium 分段器导航）：
  - **今天**：课程手风琴（进行中/同时段/已结束三态，点行展开老师·节次·周次）、今日概览卡、DDL 横幅、考试横幅、任务点缺口摘要
  - **课表**：周网格（时间轨当前节胶囊 + **当前时间红线**、连堂合并满铺色块、按住拖动翻周）
  - **待办** 按类型或 24 小时筛选。右键作业卡可在学习通打开或不再提醒
  - **动态**：巡检事件时间线（出分带分数、考试带时间）
- **详情窗**（460×624，无框自绘标题栏：拖拽/置顶图钉/最小化/关闭）：动态 / 待办（悬停作业卡显示「去交 ↗」「✕ 忽略」按钮，底部恢复入口）/ 考试+任务点 / 通知中心（全部·未读过滤）/ 设置（巡检间隔、免打扰、Toast、开机自启、**导出课表 .ics 到手机日历**、邮件）
- **单窗口在场**：小窗与详情窗同一时刻只显示一个——详情窗打开时小窗自动退场，关闭/最小化详情窗即回到小窗；详情窗位置记忆
- **动效**：FLstyle 值渐变体系——开关窗淡入淡出、页切换交叉淡化、列表卡片错峰入场、分段器原位迁移、进度条宽度渐变（零位移）
- **托盘常驻**：双击显隐小窗；右键菜单承载全部入口；单实例锁防双开（命名互斥量 + 具名管道双保险）；位置自动记忆
- **开机自启** 可在设置页开启或关闭，优先使用同一个无终端启动脚本，也可以在任务管理器启动页管理。

![小窗-今天](docs/shot_t0.png)
![小窗-课表](docs/shot_t1.png)
![小窗待办（模拟数据）](docs/assist-widget.png)
![详情窗-动态时间线](docs/shot_d0.png)
![详情窗-考试与任务点](docs/shot_d2.png)

### 无 GUI 模式（服务器/调试）

```bash
.venv\Scripts\python -m assistant.watch --once          # 单轮巡检
.venv\Scripts\python -m assistant.watch --interval 30   # 常驻轮询
.venv\Scripts\python -m assistant.app --screenshot out.png   # UI 自截图
```

## 命令行 xxt

不打开浏览器、不进 GUI，终端里直接查——像 bili-cli 之于 B 站。安装
（`pip install -e .`）后两个入口等价：`xuexitong-cli` / `xxt`，也可以
`.venv\Scripts\python -m xuexitong_mcp.cli` 直跑。凭据与 MCP/桌面助手
共用同一份 `config.json`；本学期范围自动复用桌面助手的课表缓存
（没有就现场全学期拉取，首次约十几秒）。**只读 + 资料下载**，与 MCP
同一红线：不做签到/刷课/答题/提交。

```bash
xxt configure                 # Windows 交互配置
xxt tasks                     # 查看待办汇总和失败提示
xxt status                    # 本机状态（缓存年龄/凭据/学期锚点，零网络；--probe 真探测）
xxt today                     # 今天有什么课（含进行中/已结束状态）
xxt next                      # 下一节课 + 人话倒计时（今天课上完自动找明天/下周，14 天范围）
xxt week [12]                 # 本周 / 第 12 周课表（按天分组）
xxt week --grid               # 终端课表网格图（7 列时间轨，今天列高亮）
xxt hw                        # 待交作业截止看板（默认只看本学期）
xxt hw --course 数字信号        # 只看一门课的作业（课程范围下推收窄，省请求）
xxt hw-ls 数字信号处理         # 单门课的作业列表（同名多班加 --clazzid 班号）
xxt hw-info 数字信号处理 2     # 单份作业详情（题量/满分/作答起止/得分）
xxt exam                      # 考试安排（默认只看本学期，--all 看全部）
xxt notice [--unread] [--full]   # 通知中心（--full 展开正文，--kw 关键词过滤）
xxt progress                  # 任务点进度（默认只看本学期）
xxt chapters 数字信号处理       # 章节任务点明细树（--todo 只看没刷完的小节）
xxt courses                   # 课程列表（★=本学期课表内，含任课老师）
xxt whoami                    # 姓名/学校/uid
xxt materials 数字信号处理    # 课程资料区（含下载用编号）
xxt materials 数图 --find 实验   # 递归搜文件名
xxt download 数图 --find 实验 --dir D:\dst   # 下载第一个匹配
xxt pan                       # 个人云盘（文件/文件夹带 id）
xxt pan <文件夹id>            # 云盘下钻一层
xxt ics -o 课表.ics           # 全学期课表导出日历
```

- **请求节制是第一设计约束**（账号有 9010 反爬风控）：`today`/`next`/`week`/`ics`
  课表缓存命中时零网络（连登录探测都不发）；CLI-only 用户冷拉一次全学期后自动
  回写 `store.json` 缓存，之后同样零网络；`hw --course` 把课程范围下推到扫描层；
  `download --id` 先查顶层再递归。教学周由学期锚点日期推导，不吃存盘旧值
- **管道/重定向自动切 JSON**（对标 tamnd/bili-cli）：`xxt today | jq` 无需显式
  `--json`；`XXT_TABLE=1` 强制表格。颜色认 `NO_COLOR` / `FORCE_COLOR`
- **退出码语义化**：0 成功 / 1 一般错误 / 2 未登录（argparse 用法错误
  同样返回 2）/ 3 触发 9010 反爬 / 4 查询不完整 / 130 Ctrl+C——脚本与 agent 可精确分支
- `--json` **全部查询命令支持**（含 whoami/courses/status）：输出 UTF-8
  JSON，`tasks` 时间使用 ISO 8601，其他命令一般使用 `YYYY-MM-DD HH:MM` 字符串，无表格/进度条/颜色码
- **下载 9010 反爬**：下载接口可能触发学习通人机验证（下载被 302 到
  antispider 页，报错会明确提示）。`xxt download` 在终端交互模式下会
  自动取验证码图存 `~\.xxt_captcha.png`、提示人工输入 4 位码后重试
  （程序不自动识码）；非交互场景按报错提示带 `--code 四位码` 重跑。
  注意验证码与取图会话绑定，跨进程重跑可能失效——最稳是在本机终端
  直接跑一次交互流程
- 待办按课程和班级去重；表格按 CJK 显示宽度对齐，GBK 控制台自动切 UTF-8 输出
- 学期过滤规则与桌面助手一致：以课表缓存里的本学期课程为准，往年课
  默认不出现在 hw/exam/progress（`--all*` 参数可看全部）

- 旧版 tkinter 悬浮窗仍保留（`python -m xuexitong_mcp.widget`），新功能一律进 `assistant/`
- 运行期状态文件 `settings.json`（含 SMTP 授权码）、`store.json`（巡检基线）、`widget_geometry.json` 均已 gitignore，绝不入库；模板见 `settings.example.json`
- 可选 PyInstaller 打包（`pyinstaller --onedir --windowed assistant/app.py`，排除 QtWebEngine 后约 128MB）：数据目录取 exe 所在目录（或设 `XXT_HOME` 环境变量重定向），在同一 Windows 用户下用 `xxt configure` 配置相同数据目录；打包形态下首次登录态适配仍在迭代，自用推荐 venv + bat 方式

## 旧版 tkinter 悬浮窗（v1，兼容保留）

```bash
python -m xuexitong_mcp.widget       # 或 pip install -e . 后运行 xuexitong-assistant
```

- **收起态**：状态点 + 日期/周次/星期 + 下一节课（倒计时）/ 正在上课（带进度条）+ 待交作业数 + 明天首课，卡片约 336px 宽
- **点击右下角"详情 ▼"展开**（或双击卡片）：今日课程逐节（当前课程带强调条与进度）、待交作业倒计时（2 天内变琥珀、已过期变红）、最新 3 条通知（未读蓝色 + 头部未读徽标）
- **交互**：全卡可拖动（屏幕坐标锚定，跟手不漂移）、`↻` 手动刷新、右键菜单任意处可用（刷新/展开收起/置顶/浅色深色切换/退出）；位置与主题自动记忆
- **细节**：临近上课或有过期作业时状态点红黄呼吸闪烁；展开/收起高度过渡动画；防闪烁；时刻文案每 20 秒自动刷新
- **对账号友好**：课表秒出；作业截止需全课程逐课扫描（约 1 分钟，期间显示"扫描中"），自动刷新默认 30 分钟一次，全部只读查询
- 凭据与 MCP 共用同一套 `config.json` / 环境变量，登录状态互通

## 会话与安全设计

- `config.json`（凭据）与 `session_cookies.json`（登录态）均在 `.gitignore` 中排除，**绝不入库**。
- Windows 加密保存会话，失效自动重登；登录态探测结果缓存 5 分钟，减少每工具一次的探测请求。
- 网络层带指数退避重试（429/502/503/504）；下载走流式写盘，大文件不占内存；服务器文件名经安全化处理（防路径穿越）。

## 注意事项

- **风控**：学习通对高频请求有风控。本工具不主动加请求间隔（由 MCP 客户端调用频率天然决定），请不要用它做批量爬取、定时轮询间隔过短等操作。账号是自己的，封了别哭。
- **只读声明**：所有工具均为 GET/查询语义，不提交任何表单。自动签到/刷课/答题类需求请绕行。
- **cookie 失效**：会自动重登；若密码改了请重新运行 `xxt configure` 或更新环境变量。
- **课程匹配**：`course` 参数为课名模糊关键词（如 "数字电路"），多门课命中时取第一个匹配，建议先 `list_courses` 确认课名。

## 技术原理（逆向备忘）

<details>
<summary>点开查看各接口协议细节</summary>

### 功能地图

登录后 `GET https://i.chaoxing.com/base`，左侧菜单每个功能的 `dataurl` 属性即入口：

| 菜单 | dataurl 域 |
|---|---|
| 课表 | kb.chaoxing.com |
| 互动 | mooc2-ans.chaoxing.com/visit/interaction |
| 通知 | notice.chaoxing.com/pc/notice/myNotice |
| 消息 | im.chaoxing.com/webim/me |
| 云盘 | pan-yz.cldisk.com/pcuserpan/index |
| 考试列表 | mooc1-api.chaoxing.com/exam/.../examlist |
| 通讯录 | contactsyd.chaoxing.com |

### 登录

`POST https://passport2.chaoxing.com/fanyalogin`，uname/password 均为 AES-128-CBC 加密（key=iv=`u2oh6Vu^HWe4_AES`，PKCS7 填充，base64 输出）。成功响应 `{"status": true}`。手机端域名 `passport2-app.chaoxing.com` 已 NXDOMAIN。

### 课表

`POST https://kb.chaoxing.com/pc/curriculum/getMyLessons` → `data.lessonArray`（课名=name、教室=location、老师=teacherName、节次=beginNumber+length、星期=dayOfWeek）。

两个关键坑（均实测验证）：

- **不带参数只返回"当前周"的课**——每条的 `weeks` 就是当前周数（如 "3"），不是全学期！要查别的周必须带 form 参数 `{"week": N}`（`currentWeek`/`queryWeek`/`weekNum` 均无效）。全学期视图 = 逐周 `week=1..maxWeek` 拉取后按 (lessonId, 星期, 节次, 教室, 老师) 聚合，周数压缩回 "1-16" 串。
- **dayOfWeek 是 1 基**（1=周一 … 7=周日）。`data.curriculum.firstWeekDate`（毫秒时间戳，第 1 周周一 00:00 北京时间）+ `dayOfWeek-1` 天即为某周某课的真实日期；该字段与 `lessonTimeConfigArray`（学校真实节次表，`"8:00-8:50"` 形式）是 .ics 导出时间的直接来源，无需本地猜测。

### 课程列表

`GET mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata?courseType=1&courseFid=<fid>`；课名在链接**后方**的 `course-name` span 的 title 里。fid 从 base 页 JS 变量提取。

### 资料与下载

- 列表：`GET mooc2-ans.chaoxing.com/mooc2-ans/coursedata/stu-datalist?courseid&clazzid&cpi&ut=s`；文件夹下钻加 `&dataId=<id>&enc=<onclick 里的 enc>`。
- 下载：`GET mooc1.chaoxing.com/coursedata/downloadData?dataId&classId&cpi&courseId&ut=s`（四件套缺一不可）→ 302 → `d0.cldisk.com` 直链，**必须带 `Referer: https://pan-yz.chaoxing.com/`** 否则 403。CDN 的 filename* 是裸 UTF-8 字节（非标），需 latin-1→utf-8 修复。

### 作业（enc 已解）

课程中间页 `GET mooc1.chaoxing.com/visit/stucoursemiddle?courseid&clazzid&cpi&ismooc2=1&v=2` 服务端渲染了一组隐藏 `<input>`：

```html
<input type="hidden" id="enc"     value="..."/>  <!-- 页面通用 enc -->
<input type="hidden" id="openc"   value="..."/>
<input type="hidden" id="oldenc"  value="..."/>
<input type="hidden" id="workEnc" value="..."/>  <!-- 作业 tab 专用 -->
<input type="hidden" id="examEnc" value="..."/>  <!-- 课程考试 tab 专用 -->
```

作业列表 `GET mooc1.chaoxing.com/mooc2/work/list?courseId&classId&cpi&ut=s&openc&enc=<workEnc>&t=<毫秒时间戳>&stuenc=<页面enc>&isdisplaytable=2`，**enc 必须用 workEnc 而非页面 enc**，且需要 t 和 stuenc 伴随参数，否则"无权限"。作业条目在 `<li onclick="goTask(this);" data="...">` 里，data 属性即详情页直链（带独立 enc）。

作业详情 `GET <data 属性直链>`（形如 `mooc1.chaoxing.com/mooc-ans/mooc2/work/task?courseId&classId&cpi&workId&answerId&enc=...`），服务端渲染含题量/满分/作答起止时间（"作答时间: MM-DD HH:MM 至 MM-DD HH:MM"，后者即截止时间）/得分（"智能分析 NN 分"）。

### 考试列表

`GET https://mooc1-api.chaoxing.com/exam-ans/exam/test/examcode/examlist`（dataurl 里不带 exam-ans 的旧路径会 302 到这里）。服务端直接渲染 `<tr class="dataTr">` 表格：编号/名称/时间/时长/考试状态/作答状态/分数/方式。

### 章节与任务点

`GET mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?courseid&clazzid&cpi&enc=<页面enc>&openc&fromMiddle=1&ut=s`。服务端渲染章节树：

- 总进度：`已完成任务点: <span>N</span>/M`
- 一级章：`catalog_num` 序号 + `catalog_name` 的 `span title`
- 二级节：`chapter_item` + `catalog_sbar` 编号；状态在 `catalog_task`：`icon_yiwanc`=已完成、`catalog_points_yi` 数字=N 个待完成、无标记=未开放

### 通知中心

`POST https://notice.chaoxing.com/pc/notice/getNoticeList`，form 参数 type/notice_type/lastValue/sort 等，游标翻页用返回的 `notices.lastGetId`。条目字段：title/content/createrName/completeTime/isread。

- 列表里的 `content` 字段**就是全文**（含换行与链接），无需再请求详情页。
- form 里的 `kw` 参数**实测无效**（传了照旧全量返回），关键词搜索只能在客户端对 title+content 过滤，搜索范围即翻页拉到的最近约 100 条。

### 云盘

`GET https://pan-yz.cldisk.com/pcuserpan/index` 页面里的 JS 常量：`const encstr`、`const rootdir`、`const currentPuid`。列表 API：`GET pan-yz.cldisk.com/opt/listres?puid&shareid=0&parentId=<rootdir或文件夹id>&page=1&size=100&enc=<encstr>`（带 Referer）。返回 `list[]`（isfile/name/filesize/id）与 `totalCount`。encstr 含时间戳签名，每次会话需重新从 index 页提取。

### 个人资料

base 页：姓名（`aria-label="账号：X"`）、学校（`#siteName` title）、uid/fid（JS 变量）。学号接口 `contactsyd.chaoxing.com/pc/user/getUserInfo` 已停用（"接口已停用"）。

</details>

## 已知限制

- **成绩单页**：`stat2-ans.chaoxing.com/study-data/index` 对程序化访问返回 403（页面 enc/oldenc、Referer 组合均被 WAF 拒绝），暂无法查询课程成绩统计。替代：作业得分见 `get_homework_detail`，考试分数见 `list_exams`。
- **学号**：个人资料接口已停用，`get_profile` 不含学号。
- **课程公告**：无独立接口，已并入 `list_notices`（教师通知标题通常带课程名）。
- **消息（IM）**：`im.chaoxing.com/webim/me` 是 WebSocket 应用，程序化访问返回错误页，未支持。
- **错题集**：`/mooc2-ans/wrongque/page` 页面为 JS 动态加载题目，数据接口藏在压缩 JS 中，未解析。
- **课程讨论区**：`groupweb.chaoxing.com/course/topic/topicList` 需要的请求参数无法从课程页稳定拼出，未支持。
- **云盘文件下载**：官方前端明示"文件夹/超过 500MB 需客户端下载"，且下载加密串由服务端 JS 生成，仅有列表查询。
- **作业详情解析**：不同题型（选择题/报告类）详情页结构有差异，`get_homework_detail` 对取不到的字段留空而非报错。
- **截止看板**：作业截止时间只在详情页上，`get_homework_deadlines` 需对每份未交作业单独请求详情；详情页缺失截止信息时标"截止未知"。作答时间无年份，按"与今天最接近的年份"补全（跨年作业才可能排错序）。
- **通知搜索**：服务端 kw 参数无效，关键词过滤在客户端进行，范围仅最近约 100 条。
- **课程匹配**：`course` 参数按课名子串匹配（精确同名优先，否则取第一个命中）。同名课程多时建议先 `list_courses` 用完整课名。
- 非学历教育/继续教育等特殊账号体系未验证。

## 项目结构

```
xuexitong_mcp/
├── client.py    # 接口层：会话 / 登录 / 重试 / 页面解析（返回结构化数据）
├── storage.py   # Windows DPAPI 和旧数据迁移
├── tasks.py     # 待办、紧急程度和失败报告
├── activities.py # 课堂活动和任务包只读解析
├── cli.py       # xxt 命令行
├── server.py    # MCP 工具层：结构化数据 → 可读文本
├── widget.py    # 桌面悬浮窗（可选，tkinter 标准库，零新增依赖）
└── __main__.py  # python -m xuexitong_mcp 入口
xuexitong_server.py  # 兼容旧配置的直接运行入口
assistant/          # PySide6 常驻助手、课表和待办快照、悬浮窗与桌面组件
学习通小助手.pyw    # Windows 双击启动，无控制台
学习通小助手.bat    # 兼容批处理入口，调用同名 .pyw 后退出
tests/              # 依赖安装后用 python tests/run_tests.py 运行离线测试
                    #   run_tests.py(协议) + test_assistant.py(助手/CLI) +
                    #   test_weekgrid.py(课表网格) + test_tasks.py(加密和待办)
                    #   + test_desktop.py(桌面视图和 Qt 离屏交互)
pyproject.toml      # pip install -e . 打包配置（xuexitong-mcp / xuexitong-cli / xxt / xuexitong-assistant 四个命令）
```

## License

MIT (c) Wu Jiale
