# AI Group 组件与许可

项目根目录的 MIT 许可适用于贡献者有权授权的原创代码和文档。其他组件各自保留原有版权和许可。第三方名称、图标和商标归相应权利人所有，项目许可不授予商标使用权，也不代表服务商认可本项目。

## 安装文件

桌面版的运行时目录是 `resources/backend`，界面目录是 `resources/frontend`。独立 Web 版的运行时目录是解压后的程序目录，界面目录是 `_internal/frontend`。Docker 镜像的界面目录是 `/opt/ai-group/packages/workspace/dist`，Python 依赖保留安装包自带的许可文件。

| 组件 | 来源和随包文件 |
| --- | --- |
| Python 和应用依赖 | 运行时 `licenses/python.txt` 收录构建使用的 Python 许可、Python 包版权、许可和公告。`licenses/manifest.json` 提供版本、原始声明文件名和源代码入口。 |
| PDF | 使用 [pypdfium2](https://github.com/pypdfium2-team/pypdfium2#licensing) 的 BSD-3-Clause 选项。PDFium 及其组成部分的许可见 `python.txt` 中随对应二进制分发的 LICENSES 和 BUILD_LICENSES。 |
| 证书与进度显示 | [certifi](https://github.com/certifi/python-certifi) 与 [tqdm](https://github.com/tqdm/tqdm) 中适用 MPL 的文件保持原样。可在清单所列对应版本的 PyPI 页面下载源码包，参见 [MPL 2.0](https://www.mozilla.org/MPL/2.0/)。 |
| 分词 | [tiktoken](https://github.com/openai/tiktoken) 的许可随 Python 依赖收录。词表来自该版本的 cl100k_base 和 o200k_base 定义。 |
| 冻结运行时 | [PyInstaller](https://pyinstaller.org/en/stable/license.html) 加载器保留上游许可及打包例外条款。 |
| 桌面框架 | 仅桌面版包含 Electron，许可位于应用目录的 `LICENSE.electron.txt` 和 `LICENSES.chromium.html`。 |
| 工作区 | 界面目录的 `licenses/dependencies.txt` 收录实际打包的 JavaScript 依赖许可，`licenses/geist.txt` 和 `licenses/noto-sans-sc.txt` 保留字体许可。 |
| 服务商图标 | [Lobe Icons](https://github.com/lobehub/lobe-icons)，MIT 许可随界面 `logos/LICENSE.lobe-icons.txt` 提供。 |
| 欢迎页球体 | [SmoothUI Orb](https://github.com/educlopez/smoothui/tree/e66ddc501b432933d9ca920f64649ba34bdb0e20/packages/smoothui/components/orb) 的衍生实现，保留 Eduardo Calvo 的 MIT 许可，见界面 `licenses/orb.txt`。 |

以上清单对应本次构建。再分发时请携带相应版本的许可、版权声明和公告，并核对新增组件。
