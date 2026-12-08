# 验收
- pytest fixtures 模拟旧版本空标记，保持源签名不变并重跑 Omni；覆盖 Codex、CodeBuddy、mcode，校验 ZCode 原生读前后哈希。
- 检查注释、代码展示、读文件、无关同名脚本、动态命令与工具输出不会冒充工作室调用。
- 本地真实回执和可复验汇总保存于私有目录，不提交原始记录；演进与单项边界见 findings.md。
