# WeChatBot V1.0.5（个人修改版）

一个面向 Windows 的智能微信聊天机器人：通过本机自行安装的微信自动化库收发消息，调用 DeepSeek、GPT、Gemini 等兼容 OpenAI 接口的大语言模型生成回复。

- **当前版本**：V1.0.5
- **修改 / 维护**：[starshine116](https://github.com/starshine116)
- **GitHub**：<https://github.com/starshine116>
- **许可证**：GNU GPL-3.0 或更高版本（见 [LICENSE](LICENSE)）
- **适用环境**：Windows 10/11，Python 3.9–3.12（推荐 3.12），微信 4.1.2–4.1.7 (正在适配新版本中，因微信4.1.8及后续版本大改UI，导致wxauto库在新版本中失效无法使用)

> 本分支是基于 [iwyxdxl/WeChatBot_WXAUTO_SE](https://github.com/iwyxdxl/WeChatBot_WXAUTO_SE) 修改的个人版本；上游项目又基于 [KouriChat](https://github.com/KouriChat/KouriChat)（原 My-Dream-Moments）修改。
> 上游原始 README（含原作者联系方式）与更早的更新历史，请前往原仓库查看：[iwyxdxl/WeChatBot_WXAUTO_SE](https://github.com/iwyxdxl/WeChatBot_WXAUTO_SE)。

---

## 本分支主要改动

- `bot.py` 拆分为 `wechatbot/` 包，`config_editor.py` 模板外置为 `templates/`，便于维护与扩展。
- **文档阅读**：支持 md/txt/代码文件/PDF/Word/Excel/PPT 解析，带大小上限、解析超时、长度分级策略与本地缓存。
- **记忆系统**：临时记忆与核心记忆合并为“记忆管理”，采用艾宾浩斯遗忘曲线计算留存度，支持复习强化（`hits` / `lastAccess`）与核心记忆豁免。
- **微信表情 token**：识别官方表情并作为独立表情消息发送，过滤模型自创的无效 token。
- **主动消息 AI 自判**：模型判断此刻不适合开口时仅回复 `[不发送]`，不发送也不写入对话上下文，并延后重试。
- **消息队列**：合并多条连续消息，增加防饿死上限 `QUEUE_MAX_WAIT_TIME`，统一入队入口。
- **实验功能**：原「趣味实验室」更名为「实验功能」，提供默认关闭的「入站消息排队模式（实验）」开关。关闭时保持原版并发回调处理；开启后同一聊天窗口内按到达顺序串行处理。
- **WebUI 模型配置**：Chat、辅助模型、图片/表情包识别、联网搜索的模型选择全部改为手动文本框（截图同款“模型选择”样式，占位提示“请自行搜索并填写模型名称”），不再用固定模型列表。API 服务商仅保留 DeepSeek 官方、Kimi（月之暗面）、通义千问（Qwen）、MiniMax 官方与「其它」，并在每处服务商选项下列出这四家的官网入口；第三方中转站入口和推荐链接已移除。
- **联网搜索修复**：启用后先真实检索公开网页并抓取摘要/正文，再交给所选联网整理模型汇总，不再要求所选模型自带服务端联网插件；模型返回空或调用失败时也会回退使用已检索到的网页资料。
- **稳定性增强**：发送状态改用 `threading.Event`；核心记忆文件名校验防路径穿越；网页抓取编码与噪音处理；图片识别压缩/重试/超时；心跳失败退避；黑名单拉取失败不缓存等。
- **移除角色论坛相关模块**，并清理与之相关的路由与配置。

---

## 功能特性

1. 智能自动回复，支持多用户/群聊，独立 Prompt 管理
2. 图片与动画表情识别（！！！笔记本用户请将显示器缩放改为100%，否则无法识别！！！）
3. 表情 token 识别与发送，支持自定义表情包
4. 抓取消息中的 URL 网页内容
5. AI 时间感知（年-月-日 星期 时:分:秒）
6. 主动发送消息、AI 自行判断是否发送、合并多条消息
7. 文档阅读：文本/代码/PDF/Word/Excel/PPT
8. 记忆功能：AI 总结聊天记录，支持 Prompt 内记忆与独立核心记忆文件
9. 定时/周期性提醒（可选语音通话提醒）
10. 联网搜索
11. 语音消息转文字（需微信开启「语音消息自动转文字」）
12. 文字指令功能
13. 本地 WebUI：启动/停止 Bot、编辑配置、Prompt 管理、一键检测、记忆与聊天上下文管理

---

## 使用前准备

1. 安装 **Python 3.9–3.12**（推荐 3.12）并安装 pip；安装 Python 时勾选 Add Python to PATH。
2. 登录 Windows 微信并保持后台运行（微信4.1.2–4.1.7版本）。
3. **私有微信自动化库**：本发布包**不包含**任何 `wxautox*` 私有 wheel 或二进制文件。
   - 运行 `Run.bat` 时，程序会在本机通过 `pip install --upgrade wxautox4` 从 PyPI 在线安装公开包 `wxautox4`；
   - 是否需要授权/激活、可用于何种用途，请遵循库作者说明；
   - 如你已自行取得并安装有授权的 `wxautox4_wechatbot`，程序会优先使用它。
4. 准备一个模型 API Key。DeepSeek 官方注册/控制台：<https://platform.deepseek.com/sign_up>（配置页的 Chat 模型配置中也提供该链接）。

---

## 快速上手

1. 登录电脑微信并保持运行。
2. 双击 `Run.bat`。程序会自动探测 Python、检查微信版本、安装开源依赖，并在线下载/安装私有库 `wxautox4`。
3. 浏览器会自动打开配置编辑器（默认 `http://127.0.0.1:5000/`）。
4. 首次使用：按页面提示填写大模型 API Key；如果当前是快速上手页，完成后进入主配置页。
5. 在左侧 **Prompt管理** 中新建至少一个 Prompt（角色设定）。
6. 在「用户列表」添加要监听的微信昵称/群聊名称，并绑定对应的 Prompt。
7. 打开「Chat 模型配置」：选择 API 服务商，**自行搜索并填写模型名称**（默认留空），填入 API Key。
8. 可选：在「图片/表情包识别」「联网搜索配置」「文档阅读」「记忆管理」等页签按需设置。
9. 点击右上角 **保存配置**，再点击 **Start Bot** 启动机器人。
10. 自定义表情包可放入 `emojis/` 下对应情绪文件夹（`.gif` `.png` `.jpg` `.jpeg`）。

---

## 模型与服务商配置说明

- **Chat 模型**：模型选择已改为自由输入，默认不提供任何模型。请到服务商官网搜索可用模型名称后自行填写；页面不会自动拉取中转站模型列表，避免大数据量拖慢浏览器。
- **官方服务商列表与官网入口**：Chat、辅助模型、图片/表情包识别、联网搜索的 API 服务商下拉保留 `DeepSeek官方API`（`https://api.deepseek.com`）、`Kimi（月之暗面）`（`https://api.moonshot.cn/v1`）、`通义千问（Qwen）`（`https://dashscope.aliyuncs.com/compatible-mode/v1`）、`MiniMax官方API`（`https://api.minimaxi.com/v1`）和原有的 `其它`（自定义地址）。每处下拉上方都列出官方平台入口：DeepSeek 开放平台 `https://platform.deepseek.com/sign_up`、Kimi 开放平台 `https://platform.moonshot.cn/`、通义千问/阿里云百炼 `https://bailian.console.aliyun.com/`、MiniMax 开放平台 `https://platform.minimax.cn/`。实际可用模型及功能以各服务商官方账号权限为准。
- **模型兼容**：部分 Kimi 模型只允许 `temperature=1`（其他值返回 HTTP 400）。本分支在 Chat、辅助模型、识图、联网四个调用点都加入了按服务端明确提示自动以 `temperature=1` 重试一次的逻辑，不改变配置默认值，也不吞掉其他错误。
- **联网搜索模型**：联网配置中的模型是“整理答案”的模型，由用户手动填写所选官方服务商支持的对话模型；实时资料由程序另行检索获取。联网检测兼容不同模型的回答格式，对天气、新闻、价格等时效问题在模型判断格式异常时会兜底检索。
- **快速上手页**：用户列表、添加/删除用户与 Prompt 绑定保持原样，只配置 Chat 主服务商与 API Key；不填 API Key 直接点“保存并进入完整配置页面”也会进入完整配置页，不再被自动引导回快速上手页。该页不会清空识图、辅助模型或联网搜索的独立设置。

---

## 实验功能

左侧「实验功能」区域包含尚未完善的特性，请谨慎开启：

> **此区域下功能可能未完善/有缺陷，请谨慎开启**

- **入站消息排队模式（实验）**：默认关闭。
  - 关闭：恢复原版行为，消息回调并发处理，不排队。
  - 开启：同一聊天窗口内的消息按到达顺序串行处理，图片/文件等耗时消息会使后续消息等待，可能显著影响响应速度。
- 开关项：`ENABLE_EXPERIMENTAL_INBOUND_QUEUE`（默认 `False`）。

---

## 目录结构（主要文件）

```text
WeChatBot/
├─ bot.py                 # 主程序
├─ config_editor.py       # 配置编辑器 WebUI 后端
├─ config.py              # 用户配置（发布包内均为空白模板）
├─ Run.bat                # Windows 一键安装依赖与启动
├─ requirements.txt       # 开源 Python 依赖
├─ libs/                  # 随包附带的开源 wheel（不含私有库）
├─ wechatbot/             # 拆分后的功能模块
├─ templates/             # WebUI HTML 模板
├─ prompts/               # 角色 Prompt（发布包内为空）
├─ CoreMemory/            # 核心记忆（发布包内为空）
├─ Memory_Temp/           # 临时记忆/文档缓存（发布包内为空）
├─ emojis/                # 表情包资源
├─ tests/                 # 离线测试
├─ readme.md              # 本文件
├─ CHANGELOG.md           # 本分支更新日志（自 V1.0.5 起）
├─ .gitignore             # 忽略缓存、本地运行数据与私人 Prompt
└─ LICENSE                # GPL-3.0 许可证
```

---

## 常见问题

**Q：启动时报错 `No module named 'wxautox4'` / `wxautox4_wechatbot`？**
A：私有微信自动化库未随包分发。重新运行 `Run.bat` 让程序在线安装 `wxautox4`，或手动执行 `pip install wxautox4`；也可以自行安装有授权的 `wxautox4_wechatbot`。若提示未授权/未激活，请按库作者说明完成激活。

**Q：模型选择里没有我想要的模型？**
A：Chat、辅助模型、识图、联网搜索都改成了手动文本框，页面不会自动侦测或拉取模型列表；直接输入你在服务商官网看到的模型名称即可。

**Q：点击 Start Bot 提示找不到 Prompt 文件？**
A：先到「Prompt管理」新建 Prompt，并确认「用户列表」中的角色名与 Prompt 文件一致。

**Q：怎么填入 API Key？**
A：在 WebUI 的 Chat 模型配置、图片/表情包识别、联网搜索等页签中填写对应的 Key；请勿把填有真实 Key 的 `config.py` 文本上传网络导致Key泄露。

**Q：WebUI 打不开？**
A：确认 `Run.bat`正在运行，默认监听本机`127.0.0.1`,如果程序未自动提起浏览器，请在浏览器输入`http://localhost:5000`打开即可

---

## 如何更新到新版本

本分支不使用上游的自动更新脚本，避免误从上游仓库拉取旧代码覆盖本分支。更新由用户手动完成，步骤很简单：

1. 打开本仓库的 **Releases** 页面，下载最新版本的压缩包并解压到一个新文件夹。
2. 更新前先关闭 Bot 和 WebUI（关闭 `Run.bat` 窗口），并备份整个旧文件夹。
3. 在旧文件夹里找到你的个人配置与数据，复制到新文件夹中对应位置：
   - `config.py`（你的 API Key、监听用户等配置）
   - `prompts/`（你的角色 Prompt）
   - `CoreMemory/`、`Memory_Temp/`（核心记忆与聊天记录）
   - `chat_contexts.json`、`user_timers.json`、`recurring_reminders.json`
   - 自己添加或修改过的 `emojis/` 文件
4. **不要用新版中的空白 `config.py` 覆盖你的 `config.py`**；如果新版本的更新日志提示新增了配置项，请在 WebUI 中补填，或对照新版 `config.py` 手工补充。
5. 在新文件夹中运行 `Run.bat`，它会自动检查并安装依赖（含在线安装私有库 `wxautox4`）。
6. 确认版本号和更新日志无误后，在 WebUI 中点击 **Start Bot** 即可。

> 需要回退时，直接停掉程序并换回备份的旧文件夹即可。

---

## 更新日志

- 当前分支版本：**V1.0.5**（2026-12-15）
- 本分支更新日志见 [CHANGELOG.md](CHANGELOG.md)。
- 上游历史更新日志请见原仓库：[iwyxdxl/WeChatBot_WXAUTO_SE](https://github.com/iwyxdxl/WeChatBot_WXAUTO_SE)。

---

## 署名与联系

- 修改 / 维护：[starshine116](https://github.com/starshine116)
- GitHub：<https://github.com/starshine116>
- 问题反馈：请在 GitHub 仓库提交 Issue。

---

## 致谢与上游

- 原项目：[KouriChat/KouriChat](https://github.com/KouriChat/KouriChat)，原项目版权归属 umaru (2025)。
- 上游修改版：[iwyxdxl/WeChatBot_WXAUTO_SE](https://github.com/iwyxdxl/WeChatBot_WXAUTO_SE)。
- 上游原始 README、原作者联系方式与更早的更新历史：请前往 [iwyxdxl/WeChatBot_WXAUTO_SE](https://github.com/iwyxdxl/WeChatBot_WXAUTO_SE) 查看。

## 声明

- 本项目遵循 **GNU GPL-3.0 或更高版本**，详见 [LICENSE](LICENSE)。
- 本发布包不附带私有微信自动化库（如 `wxautox4`、`wxautox4_wechatbot`）的安装文件；用户需自行获取并遵守库作者的许可、授权与激活要求。私有库许可是独立的，不影响本项目 GPL-3.0 源代码的相关权利。
- 更多依赖许可信息见 [DEPENDENCIES.txt](DEPENDENCIES.txt) 与 [LICENSE_COMPLIANCE.md](LICENSE_COMPLIANCE.md)。
- 本项目仅供学习与技术研究，请勿用于违法用途或违反相关平台规则的使用场景；使用产生的后果由使用者自行承担。
