# wk-kit

统一工程工作流薄封装套件（类 `spec-kit` 架构）：通过 `wk init` 在目标仓库物化同一体系的项目级指令（`.agents/skills/wk-*`），共享 `AGENTS.md` 宪法、`docs/generated/repo-index.json` 控制面、统一 YAML Frontmatter + 6 段式报告契约，以及零第三方依赖的确定性脚本封装。

## 安装

推荐以可编辑模式安装到 `~/.local/bin/wk`（升级仓库即即时生效）：

```bash
uv tool install --editable ~/code/wk-kit
# 或在无网络环境下使用：
python3 -m pip install --no-build-isolation --no-deps --user -e ~/code/wk-kit
```

内置全部执行引擎（`wk_kit/engines/{bootstrap,audit,perf}`）与静态模板（`wk_kit/templates/{bootstrap,docs,overrides,skills}`），零第三方依赖，不依赖任何外部仓库。

## 核心命令

| 命令 | 作用 |
|---|---|
| `wk init [target]` | 系统工具预检（`python3`/`git`/`bash` 及 C++ 的 `cppcheck`/`clang-tidy`/`cmake`/`clang-format`，支持 `--strict-tools` / `--skip-tool-check`）、初始化治理骨架并物化项目级 `.agents/skills/wk-*` |
| `wk status [target \| --all]` | 查看单仓库或全部已登记仓库的版本、模式与托管文件漂移状态 |
| `wk upgrade [target \| --all]` | 基于 SHA-256 的三态安全升级（未手改自动覆盖，已手改默认跳过保护，支持 `--add-skills` / `--dry-run` / `--force`） |
| `wk sync [target]` | 刷新 `docs/generated/repo-index.json` 的 `wk` 配置块，运行治理检查与版本漂移检查 |
| `wk audit [args...]` | C/C++ 只读静态分析引擎，自动从 `repo-index.json` 读取编译库/排除项并落盘到 `docs/reports/audit/` |
| `wk perf bench \| compare [args...]` | 性能基准采样与统计对比引擎，自动落盘到 `docs/reports/perf/` |
| `wk validate [args...]` | 统一校验报告 Frontmatter + 6 段式结构、执行计划卡（`docs/exec-plans/active/`）与版本漂移 |

## 两种落地模式

- **默认 `copy` 模式**（团队共享可入库）：复制薄壳 `SKILL.md` 到 `.agents/skills/wk-*`，并生成 `.agents/wk-manifest.json` 记录 SHA-256 哈希；项目私有补充写在 `.agents/wk-overrides/<skill>.md` 中，确保 `wk upgrade` 永远不覆盖定制。
- **个人本地模式**（`--mode symlink --local-only`）：将 `.agents/skills/wk-*` 软链到本机 `wk-kit` 模板并写入 `.git/info/exclude`，零 Git 污染且核心更新即时生效。
