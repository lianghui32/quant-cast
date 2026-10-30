# 安装与环境配置（UV）

本项目已完成从 `pip` / `requirements.txt` / `virtualenv` 到 [uv](https://docs.astral.sh/uv/) 的完整迁移。依赖声明以 `pyproject.toml` 为唯一事实源，`uv.lock` 为锁定文件，`uv` 统一负责解释器下载、虚拟环境创建、依赖安装与锁文件管理。

## 1. 前置要求

| 依赖 | 说明 |
|---|---|
| uv | 唯一必需的包管理工具，见下方安装方式 |
| FFmpeg（含 libass） | 视频合成与字幕烧录必需，请加入系统 `PATH` |
| 中文字体 | Windows 自带微软雅黑；其他系统需在 `configs/styles/` 配置字体路径 |

> Python 本身无需手动安装：`uv` 会按项目根目录的 `.python-version`（3.12）自动下载匹配的解释器。

## 2. 安装 uv

```bash
# 方式一：pip（Windows / macOS / Linux 通用）
pip install uv

# 方式二：官方安装脚本
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

验证：`uv --version`。

## 3. 创建环境并安装依赖

在项目根目录（`quant-cast/`）执行：

```bash
# 安装全部依赖（核心 + api + webui + dev）
uv sync --all-extras

# 仅核心依赖（命令行生成视频即可）
uv sync
```

`uv sync` 会：
1. 按 `.python-version` 自动准备 Python 3.12 解释器；
2. 在项目下创建 `.venv` 虚拟环境；
3. 依据 `uv.lock` 精确安装所有依赖，并以可编辑模式安装本项目本身（`quant-cast`）；
4. 若 `uv.lock` 不存在或过期，自动重新解析生成。

## 4. 在环境中执行命令

不需要手动 `activate`，用 `uv run` 前缀即可在项目环境中运行任意命令：

```bash
uv run quant-cast profiles
uv run quant-cast run data/inputs/sample_momentum_factor.md --profile quant_sci
uv run pytest tests -q
uv run uvicorn quant_cast.api.main:app --port 8000
uv run python -m streamlit run src/quant_cast/webui.py
```

如需进入交互式 shell 或手动激活，可执行：

```bash
uv run python            # 交互式 Python
# PowerShell 手动激活：
. .venv\Scripts\Activate.ps1
```

## 5. 可选依赖分组（extras）

依赖分组沿用 `pyproject.toml` 的 `[project.optional-dependencies]`：

| 分组 | 内容 | 安装方式 |
|---|---|---|
| （默认） | 核心流水线依赖 | `uv sync` |
| `api` | FastAPI + uvicorn | `uv sync --extra api` |
| `webui` | Streamlit | `uv sync --extra webui` |
| `dev` | pytest | `uv sync --extra dev` |
| 全部 | 以上所有 | `uv sync --all-extras` |

## 6. 锁文件管理

| 操作 | 命令 | 说明 |
|---|---|---|
| 生成 / 更新锁文件 | `uv lock` | 依赖声明变动后重新解析，更新 `uv.lock` |
| 升级到最新兼容版本 | `uv lock --upgrade` | 重算锁文件，允许依赖版本上移 |
| 严格复现安装 | `uv sync --frozen` | 不重新解析，完全按 `uv.lock` 安装（团队 / CI 推荐） |
| 检查锁文件是否过期 | `uv lock --check` | 过期则返回非零退出码，可用于 CI 门禁 |

**约定**：`uv.lock` 已纳入版本库，团队成员与 CI 统一使用 `uv sync --frozen` 保证环境完全一致。

## 7. 兼容导出（可选）

部分遗留 CI 或部署脚本可能仍需 `requirements.txt`，可用 `uv export` 按需生成（不要手工维护）：

```bash
uv export --format requirements-txt --all-extras -o requirements.txt
```

## 8. 常见问题

- **`uv` 找不到命令**：确认安装目录已加入 `PATH`，或改用 `python -m uv`。
- **依赖安装失败 / 网络超时**：配置镜像，如 `UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple`。
- **更换 Python 版本**：修改 `.python-version` 后重新执行 `uv sync`。
- **误用 `pip install -e .`**：请改回 `uv sync`，避免绕过锁文件造成环境漂移。

详细命令速查见 [README.md](../README.md) 的「依赖与环境管理（UV）」一节。
