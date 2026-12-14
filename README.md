# wk-kit

统一工程工作流薄封装套件（类 `spec-kit` 架构）：通过 `wk init` 在目标仓库物化同一体系的治理骨架与项目级技能（`.agents/skills/wk-*`），共享 `AGENTS.md` 宪法、`docs/generated/repo-index.json` 控制面、统一 YAML Frontmatter + 6 段式文档契约，以及零第三方依赖的确定性执行引擎。

## 核心特性

- **零第三方依赖、完全自包含**：仅依赖 Python >= 3.8 标准库，内置全部执行引擎（`wk_kit/engines/{bootstrap,audit,perf}`）与静态模板（`wk_kit/templates/{bootstrap,docs,overrides,skills}`），不依赖外部仓库。
- **跨宿主开放规范**：基于标准 `AGENTS.md` 与 `.agents/skills/<name>/SKILL.md`（每个薄技能 ≤ 80 行），可直接在 Antigravity、Claude Code、Pi Agent 等支持开放技能规范的客户端中使用。
- **SHA-256 三态安全升级**：托管技能通过 `.agents/wk-manifest.json` 记录哈希——未手改文件自动升级、已手改文件默认跳过保护，项目私有规则沉淀在 `.agents/wk-overrides/` 永不覆盖。
- **确定性验证与防幻觉门禁**：提供 C/C++ 静态分析封装、统计学性能基准对比，以及报告/执行计划卡的自动化契约校验（`wk validate`）。

## 环境要求与安装

- **必需工具**：`python3 >= 3.8`、`git >= 2.0`、`bash >= 3.2`（运行治理脚手架时）
- **推荐工具（C/C++ 仓库）**：`cppcheck >= 2.0`、`clang-tidy >= 12.0`、`cmake >= 3.16`、`clang-format`（仓库含 `.clang-format` 时）

推荐以可编辑模式安装到 `~/.local/bin/wk`（更新源码即即时生效）：

```bash
uv tool install --editable ~/code/wk-kit
# 或在无网络环境下使用：
python3 -m pip install --no-build-isolation --no-deps --user -e ~/code/wk-kit
```

验证安装：

```bash
wk --version
```

## 快速开始

### 1. 初始化目标仓库

```bash
# 团队共享模式（默认 copy 模式，可提交到仓库）
wk init /path/to/your-repo

# 个人本地零 Git 污染模式（软链到本机模板并写入 .git/info/exclude）
wk init /path/to/your-repo --mode symlink --local-only

# 先预览不落盘 / 严格要求推荐工具齐备
wk init /path/to/your-repo --dry-run
wk init /path/to/your-repo --strict-tools
```

### 2. 日常巡检、增量加技能与安全升级

```bash
# 刷新 repo-index.json 的 wk 配置块并检查 6 份受控治理文档
wk sync /path/to/your-repo

# 查看当前仓库或本机全部已登记仓库的版本与漂移状态
wk status /path/to/your-repo
wk status --all

# 预览升级，或向已初始化仓库增量启用新技能 / 一键补齐推荐技能
wk upgrade /path/to/your-repo --dry-run
wk upgrade /path/to/your-repo --add-skills wk-review,wk-opti,wk-ship
wk upgrade /path/to/your-repo --sync-recommended

# 批量升级本机全部已登记仓库（附加 --sync-recommended 按各仓库特征一键补全缺失默认技能）
wk upgrade --all
wk upgrade --all --sync-recommended
```

## 核心命令

| 命令 | 作用 |
|---|---|
| `wk init [target]` | 系统工具预检（支持 `--strict-tools` / `--skip-tool-check`）、检测语言/构建特征、搭建治理文档骨架并物化 `.agents/skills/wk-*`（支持 `--mode copy\|symlink`、`--local-only`、`--skills`、`--skip-bootstrap`、`--dry-run`、`--force`） |
| `wk status [target \| --all]` | 查看单仓库或全部已登记仓库的版本、落地模式与托管文件漂移状态 |
| `wk upgrade [target \| --all]` | 基于 SHA-256 的三态安全升级（未手改自动覆盖，已手改默认跳过保护，支持 `--sync-recommended` / `--add-skills` / `--mode` / `--dry-run` / `--force`） |
| `wk sync [target]` | 刷新 `docs/generated/repo-index.json` 的 `wk` 配置块，运行 `check_bootstrap.py` 治理检查与版本漂移检查 |
| `wk audit [args...]` | C/C++ 只读静态分析封装，自动读取 `repo-index.json` 的编译库/排除项并输出至 `docs/reports/audit/`；支持 `--changed-since <rev>`、`--commit <rev>`、`--profile`、`--skip-cppcheck`、`--baseline` |
| `wk perf bench \| compare [args...]` | 可复现性能基准采样（warmup/runs/多指标）与统计学对比引擎，自动落盘至 `docs/reports/perf/<run-id>/` |
| `wk validate [args...]` | 统一校验工作流报告（`--report`）、执行计划卡（`--plan`）、性能结论一致性（`--comparison`）、工作区洁净度（`--expect-clean-repo`）与套件漂移 |
| `wk template report \| plan [--out <path>]` | 输出或拷贝标准统一报告模板（6 段式信封）与执行计划卡模板 |

## 托管项目技能（`.agents/skills/wk-*`）

`wk init` 会根据仓库特征自动物化以下薄壳技能（已有仓库可通过 `wk upgrade --sync-recommended` 按特征一键补齐，或用 `--add-skills` 显式增补）：

| 技能 | 默认启用 | 定位与适用场景 |
|---|---|---|
| `wk-sync` | 通用默认 | 同步治理文档与 `repo-index.json`，检查套件版本漂移与文档合规性 |
| `wk-review` | 通用默认 | 提交前或 PR 差异的只读代码审查（P0/P1/P2 分级、2–3 轮收口） |
| `wk-opti` | 通用默认 | 单次改动、单 Commit 或分支差异的轻量性能、多余拷贝与反过度封装审查 |
| `wk-commit` | 通用默认 | 按清晰暂存范围、暂存 diff 审查、`governance-sync` 与中文提交门禁执行安全提交 |
| `wk-ship` | 通用默认 | 写完代码后一键收尾编排：基线快检 → `wk-opti` 局域精简 → 治理同步 → 独立只读 `wk-review` 收敛与终检（不自动提交，通过后交由 `wk-commit`） |
| `wk-pi-flow` | 可选启用（`--add-skills wk-pi-flow`） | 跨 Agent 三段式闭环：主控编写并校验执行计划卡（人工确认）→ 委托原版 `pi`（`--mode json` 流式输出）实施并完成验证/格式化/`wk-opti`/治理同步 → 主控独立只读 `wk-review` 二审与最多 2 轮定点返工（不自动提交） |
| `wk-perf` | 通用默认 | 跨模块/完整闭环的性能优化（计划卡 + 基准对比 + 两级验证 + 安全回滚 + 正式报告） |
| `wk-audit-cpp` | 检测到 C/C++ 自动启用 | C/C++ 全仓/增量只读质量、异常安全与并发静态审计 |

> **定制约定**：请勿直接修改 `.agents/skills/wk-*/SKILL.md`；项目特有规则写入 `.agents/wk-overrides/<skill>.md`，`wk upgrade` 保证永不覆盖。

## 两种落地模式

- **默认 `copy` 模式（团队共享可入库）**：复制薄壳 `SKILL.md` 到 `.agents/skills/wk-*`，并生成 `.agents/wk-manifest.json` 记录 SHA-256 哈希，方便团队统一版本与代码评审。
- **个人本地模式（`--mode symlink --local-only`）**：将 `.agents/skills/wk-*` 软链到本机 `wk-kit` 模板并自动写入 `.git/info/exclude`，零 Git 污染且本机更新即时生效。

## 治理骨架与文档契约

`wk init` 在目标仓库建立 6 份受控治理文档与 3 个本地 Git 忽略目录：

- **受控治理文档**：[`AGENTS.md`](AGENTS.md)、[`ARCHITECTURE.md`](ARCHITECTURE.md)、[`docs/VALIDATION.md`](docs/VALIDATION.md)、[`docs/TASK_RECIPES.md`](docs/TASK_RECIPES.md)、[`docs/COMMENT_STYLE.md`](docs/COMMENT_STYLE.md)、[`docs/generated/repo-index.json`](docs/generated/repo-index.json)
- **本地忽略目录（不默认入库）**：`docs/plans/`（轻量设计稿）、`docs/exec-plans/active/` & `completed/`（可执行计划卡）、`docs/reports/`（审计/性能/审查报告产物）
- **交互规划衔接**：通过宿主 `/plan` 或交互式规划流程定稿的方案，按 `AGENTS.md` 约定使用 `wk template plan` 契约落盘至 `docs/exec-plans/active/<ID>.md`（支持 `defect`、`perf`、`tech-debt`、`governance`、`feature`、`refactor`），并通过 `wk validate --plan <path>` 校验。

## 仓库结构与本地验证

```text
wk_kit/
├── cli.py              # 统一 CLI 入口（wk）
├── config.py           # 路径、本机项目注册表（~/.config/wk-kit/projects.json）与 repo-index 合并
├── detect.py           # 语言、构建系统与基准目录特征探测
├── docs_contract.py    # YAML Frontmatter、6 段式报告与执行计划卡校验器
├── manifest.py         # SHA-256 清单管理、三态安全升级与漂移检测
├── preflight.py        # wk init 系统工具版本预检
├── commands/           # 各子命令薄封装
├── engines/            # 自包含执行引擎（bootstrap / audit / perf）
└── templates/          # 治理骨架、报告/计划卡、overrides 与技能模板
tests/                  # Python 标准库 unittest 套件
```

运行全量测试与本仓库治理检查：

```bash
python3 -m unittest discover -s tests -v
wk sync .
```

更多架构与验证细节见 [`ARCHITECTURE.md`](ARCHITECTURE.md) 与 [`docs/VALIDATION.md`](docs/VALIDATION.md)。
