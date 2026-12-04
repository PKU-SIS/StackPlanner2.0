# SP2 围串标审核

当前配置和完整运行命令见[中文交接手册](COLLUSION_HANDOFF.md)。旧的项目专属清单和共享映射不随分支分发。

Central自主选择角色及步骤；外层启动器只为每条规则建立独立原生SP运行，并控制规则之间的并发。通用扩展默认关闭，适配入口显式启用，保持完整证据来源及运行日志，不修复模型JSON。

计算工具在 `vendor/bid_audit_tools`，通用规则在 `collusion_audit/rules.json`，提示与任务适配在 `backend/app/experiments/collusion_audit`，HTML参考模板和离线脚本在其 `templates` 子目录。

新项目请使用显式PDF输入清单，核对企业、轮次和采购包；先完成全部文件一PDF一库的MinerU解析并持久化，再运行规则任务。历史分析和旧报告不进入输入清单或规则通用字段。
