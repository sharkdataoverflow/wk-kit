# wk-overrides

将项目特有的补充说明放在本目录，按技能名命名，例如：

- `wk-sync.md`
- `wk-commit.md`
- `wk-review.md`
- `wk-audit-cpp.md`
- `wk-perf.md`
- `wk-opti.md`
- `wk-ship.md`
- `wk-pi-flow.md`

`.agents/skills/wk-*/SKILL.md` 属于 `wk-kit` 托管文件，升级时由 `wk upgrade` 管理；
本目录中的自定义规则文件永远不会被 `wk upgrade` 覆盖。
