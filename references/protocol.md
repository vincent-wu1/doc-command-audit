# 扫描协议

多仓范围 YAML 可使用如下结构。路径参数由调用者提供，仓库路径应为 Git 根目录。

```yaml
schema: 1
name: docs-audit
strategy: independent-head
include_prefixes: [docs/]
chunk_lines: 180
repos:
  - id: source
    path: /path/to/repo
```

结果模板的任务编号、指纹、行号区间不能手改。证据字段为 `doc_id`、`commit`、`path`、`sha256`、`start`、`end`、`quote`；独立文件的 `commit` 字段保存冻结内容的 SHA-256。原文引用使用 LF 连接逻辑行，并保留缩进。

候选字段：`title`、`check_ids`、`category`、`severity`、`impact`、`recommendation`、`evidence`；另填 `description`（原因及触发条件）和 `example`（文案或命令改写）。摘要失败项需有自己的候选或继承分片候选。缺证据时用 `pending` 或阻塞记录，不能编造原文。

相同结果可重导入。用 `ingest --revise` 显式修订并使依赖旧结论的任务失效。输出目录中的账本和回执不要手工修改。
