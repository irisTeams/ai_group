<div align="center">

<img src="packages/workspace/public/brand/ai-group.png" alt="AI Group" width="76" height="76">

# AI Group

**把一个问题交给多个 AI，看清分歧，再做决定。**

独立分析 · 交叉审阅 · 文档与网页引用 · 个人记忆

[下载 Windows 安装包](https://github.com/irisTeams/ai_group/releases/download/v0.4.1/AI-Group-0.4.1-Windows-x64-Setup.exe) · [版本与校验值](https://github.com/irisTeams/ai_group/releases/latest) · [Docker](#docker) · [从源码运行](#从源码运行) · [MIT 许可](LICENSE)

</div>

![AI Group 新建会话，选择任务、模型、资料和联网方式](assets/preview/decision-workspace.png)

## 从一个问题开始

> 这门课我最多能花 5,000 元。请对照课程资料和最新收费说明，判断现在该不该报名。

把课程表拖进输入框，或复制文件后按 **Ctrl+V** 粘贴。选中两个或更多模型，点星标指定负责汇总的模型。要核对最新收费时，打开 **联网**。

各个模型先独立判断，再针对不同的数字、假设和证据互相提问。原作者可以修正判断，汇总模型给出建议和仍需确认的条件。比如课程标价 4,173 元，预算还剩 827 元，报名之前就要确认材料费和其他必付费用合计是否超过这笔钱。

![课程报名示例，包含综合建议、引用和模型间的质疑与回应](assets/preview/decision-result.png)

<p align="center"><sub>课程资料、价格与模型回复均为演示数据</sub></p>

| 任务 | 适合的问题 |
| --- | --- |
| 决策建议 | 多个方案如何取舍，什么条件会改变结论？ |
| 资料调研 | 合同和网页的说法哪里不同，原文怎么写？ |
| 项目规划 | 已经完成了哪些步骤，接下来怎么安排？ |
| 快速回答 | 让一个模型先解释概念、起草消息或整理要点。 |

## 开始使用

1. 在 Windows 10 或 11 x64 上运行[安装包](https://github.com/irisTeams/ai_group/releases/latest)，选择安装目录。安装包未签名，Windows 可能显示“未知发布者”。
2. 打开 **设置 → 模型配置**，添加服务商、自定义接口或本地 Ollama。远程服务使用你自己的凭据，费用由服务商决定。
3. 选择任务并发送问题。已有知识库可从 **资料** 选取。点击回答里的引用查看依据，展开“质疑与回应”查看分歧。

在 **设置 → 桌面应用 → 在浏览器打开** 可继续使用同一个工作区。独立运行的 Web 版有自己的会话和数据。

### 资料、记忆与隐私

- 文档先在本地提取正文。使用远程模型时，问题及本轮选取的历史、记忆和资料会发给相应服务。使用远程视觉模型时，模型还会收到选中的图片或文档页面。
- 联网后，搜索渠道会收到检索词。系统自动切换渠道，可在设置中配置 DeepSeek 备用搜索。
- 长对话按各个模型的上下文窗口整理历史。原始消息保留在工作区，个人记忆可以查看、更正或删除。
- 桌面版默认使用 `%APPDATA%\AI Group\workspace`，独立 Web 默认使用 `%APPDATA%\AI Group Web\workspace`。两者面向本机单用户，服务只应监听回环地址。

<details>
<summary><strong>升级、备份与换机</strong></summary>

关闭应用后再备份整个工作区。Windows 本地数据库用当前用户账户保护 API 密钥，聊天和文件仍属于私人数据。升级旧库前建议额外留出两倍数据库大小的可用空间。升级后如需回退，请使用旧备份。

换机或更换 Windows 账户后，可在源码目录用 Python 3.12 恢复一份不含已保存 API 密钥的副本。目标目录必须尚不存在，且位于原工作区之外。

```powershell
python packages/engine/recover_workspace.py "D:\Backup\workspace" "D:\Restore\workspace"
```

将副本用作新工作区，重新填写密钥。其他系统及可选的 MySQL 开发服务沿用各自的存储方式，请限制数据目录和备份的访问权限。

</details>

## Docker

使用支持 Linux 容器的 Docker 和 Compose，在仓库根目录启动独立 Web 版。首次构建需要联网下载依赖，宿主机无需安装 Python、Node.js 或 MySQL。

```sh
docker compose up -d --build --wait
```

打开 [127.0.0.1:8765](http://127.0.0.1:8765/)，在 **设置 → 模型配置** 添加模型。仅供本机单人使用。用 Docker Desktop 连接宿主机上的 Ollama 时，接口地址可填 `http://host.docker.internal:11434/v1`。

- 端口占用时，在仓库根目录的 `.env` 中写入 `AI_GROUP_PORT=18765`，再次启动并打开 [127.0.0.1:18765](http://127.0.0.1:18765/)。时区默认 `Asia/Shanghai`，可用 `TZ` 修改。
- 查看状态用 `docker compose ps`，停止用 `docker compose down`。更新源码后，在原目录重新执行启动命令。
- 会话、资料、记忆和模型密钥保存在 `workspace` 数据卷的 `/data/workspace`。重建容器会保留数据，`docker compose down -v` 会删除数据卷。请限制对数据卷和备份的访问，Linux 容器中的密钥没有 Windows 账户加密保护。

## 从源码运行

准备 Python 3.12 和 Node.js 24。在仓库根目录打开 PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packages/engine/requirements-dev.txt
npm --prefix packages/workspace ci
python manage.py web
```

独立 Web 默认打开 [127.0.0.1:8765](http://127.0.0.1:8765/)。要运行桌面版，继续执行以下命令。

```powershell
npm --prefix apps/desktop ci
python manage.py desktop
```

<details>
<summary><strong>构建与测试</strong></summary>

Windows 构建需要标准 CPython 3.12 和 .NET Framework 编译器。桌面和 Web 共用同一套前端，产物写入 `dist/windows/`。

```powershell
.\.venv\Scripts\python.exe -m pip install -r packages/engine/requirements-desktop.txt
python manage.py build all
python manage.py verify
```

| 命令 | 用途 |
| --- | --- |
| `python manage.py check` | 校验结构、版本、导入和文档链接 |
| `python manage.py test` | 运行离线引擎、API、桌面、Web、浏览器和构建工具测试 |
| `python manage.py privacy` | 扫描 Git 暂存区的完整快照 |
| `python manage.py source` | 检查并导出当前 Git 暂存区的源码 |

浏览器测试在 Windows 使用 Edge，其他系统使用 Playwright Chromium。设置 `RUN_DOCKER_TESTS=1` 后运行 `python manage.py test web`，会额外创建临时 Compose 项目，验证端口、访问校验和重建后的数据恢复。MySQL 并发测试只应在隔离实例中启用。

桌面版和独立 Web 使用 SQLite，无需安装 MySQL。单独开发 MySQL API 时，从 [配置模板](apps/api/.env.example) 创建本机 `apps/api/.env`，按编号核对[迁移脚本](packages/engine/migrations)。初始化脚本含删表语句，只能用于全新空库。部分脚本指定 `USE ai_group`，执行前先核对目标库。分别运行 `python manage.py api` 和 `python manage.py dev`。

</details>

## 许可

项目原创代码和文档采用 [MIT 许可](LICENSE)。依赖、字体和图标的适用条款见[第三方声明](THIRD_PARTY_NOTICES.md)与[图标来源](assets/provider-logos/sources.json)。
