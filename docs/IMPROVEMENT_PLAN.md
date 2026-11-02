# Verilog MCP Server 工程改进计划

## 1. 背景与当前基线

本文档整理当前工程的主要改进方向，重点关注功能完整性、索引正确性、性能、可维护性和工程质量。

本次检查得到的测试基线：

- 排除尚未接通的 UVM 相关测试后：`451 passed`
- 全量运行 `pytest -q` 时，在测试收集阶段出现 5 组 UVM 相关导入错误
- 当前工作区存在未跟踪文件：`scripts/build-centos8.sh.bak`

总体来看，现有 RTL 分析主链路较稳定，但 UVM 功能集成、增量索引一致性、数据库演进和构建性能仍有较明显的改进空间。

## 2. P0：优先修复的问题

### 2.1 完成 UVM 功能的端到端集成

#### 现状

工程中已经存在 UVM 相关 extractor、analysis、tools 和测试，但缺少完整的数据模型及注册链路。全量测试当前缺少以下模型：

- `ClassDef`
- `UvmComponentDef`
- `UvmConfigEntry`
- `UvmTlmPortDef`

同时存在以下集成缺口：

- `database/models.py` 中缺少 UVM 数据模型
- `tools/__init__.py` 没有导出 UVM tools
- `server.py` 没有注册 UVM tools
- `IndexBuilder` 没有接入 `ClassExtractor` 和 `UvmExtractor`
- SQLite 和 `IndexStore` 尚未形成完整的 UVM 持久化链路

#### 建议

按照以下垂直链路一次性接通：

```text
数据模型 → SQLite schema → IndexStore → Builder → MCP tools → 测试
```

在功能完成前，可临时隔离未完成的 UVM 测试，但不应长期让主分支测试停留在收集失败状态。

#### 验收标准

- 全量 `pytest -q` 能完成收集并全部通过
- UVM 数据能够从源文件提取、持久化、重新加载和查询
- UVM MCP tools 在服务器启动后完成注册
- UVM 模型具备完整的序列化及 SQLite 往返测试

### 2.2 保证增量索引不会残留过期数据

#### 现状

`IndexBuilder.build_incremental()` 会在重新解析文件前调用 `IndexStore.remove_file()`，但当前删除逻辑主要覆盖模块数据。文件发生修改或删除后，以下实体可能残留：

- package
- typedef/type
- function/task
- elaboration 数据
- 后续接入的 class/UVM 数据

#### 建议

- 所有索引实体统一保存来源 `file_path`
- 在数据库层提供统一的 `remove_entities_by_file(file_path)`
- 将单文件的删除、重新解析和写入放在同一事务中
- 文件解析失败时回滚，避免出现半更新状态
- 增加包含 package、typedef、function 和 class 删除场景的增量测试

#### 验收标准

- 删除源文件后，该文件产生的所有实体都从缓存和数据库中消失
- 修改文件后不存在旧实体与新实体并存
- 单文件更新失败时保留更新前的数据

### 2.3 将全量构建改为原子替换

#### 现状

全量构建开始时会立即清空现有索引。如果扫描、解析、提取或持久化中途异常，上一版可用索引也会丢失。

#### 建议

- 在临时数据库或临时索引中构建新版本
- 构建成功后原子替换当前数据库
- 构建失败时保留上一版本
- 构建结果中返回成功、失败、跳过文件及诊断统计

#### 验收标准

- 注入解析或数据库异常后，旧索引仍可查询
- 成功构建后数据库切换过程对查询方不可见或影响最小
- 临时文件在成功和失败路径中都能正确清理

## 3. P1：高收益改进

### 3.1 修复并行解析实现与文档不一致

#### 现状

`indexer/builder.py` 中存在以下判断：

```python
if True or len(file_strs) < PARALLEL_THRESHOLD:
```

因此并行分支永久不可达，与文档中“文件数不少于 10 时自动并行解析”的描述不一致。

#### 建议

tree-sitter 的 Parser/Tree 对象存在跨线程限制，可考虑：

- 使用进程池，每个 worker 独立创建 parser
- worker 直接返回可序列化的提取结果，不返回 Tree 对象
- 如果并行收益不足，则删除死代码并修正文档
- 使用 100、1000 和更大规模文件集进行基准测试后确定阈值

#### 验收标准

- 实现与文档一致
- 串行和并行解析结果完全一致
- 大型工程有可量化的耗时改善
- worker 异常能转换成文件级诊断，而不是中断整个构建

### 3.2 修复配置浅拷贝及运行时污染

#### 现状

`load_config()` 对 `DEFAULT_CONFIG` 使用浅拷贝，随后修改嵌套字典，可能污染全局默认配置。`rtl_build_index()` 还会直接修改应用持有的配置对象，使一次 MCP 调用影响后续调用。

#### 建议

- 使用 `copy.deepcopy(DEFAULT_CONFIG)`
- 实现明确的递归配置合并函数
- 区分应用级配置和请求级配置
- 每次构建使用独立配置副本
- 对配置进行 schema 校验和类型检查

#### 验收标准

- 连续多次调用 `load_config()` 互不影响
- 一次指定 `paths`、`filelist` 或 `top_module` 的调用不会意外改变后续调用
- 非法配置能在启动或构建前给出明确错误

### 3.3 改进 pyslang 增量触发判断

#### 现状

当前逻辑只读取变更文件前 32 KB 并搜索关键词。这会产生以下问题：

- 大文件后半部分的接口变化可能检测不到
- 注释和字符串中的关键词可能误触发
- 文件删除未必触发重新 elaboration
- 关键词无法准确区分内部逻辑变化和结构变化

#### 建议

为每个文件保存结构化的“接口指纹”，内容可包括：

- module/interface 定义
- ports
- parameters/localparams
- instances
- generate 结构
- include 和 define 依赖

新旧指纹发生变化时重跑 elaboration；文件新增、删除及预处理依赖变化时强制重跑。

#### 验收标准

- 端口、参数、例化和 generate 变化能够稳定触发 elaboration
- 仅修改组合表达式时可按预期跳过
- 大文件、注释关键词和文件删除场景均有测试覆盖

### 3.4 建立 SQLite schema migration 机制

#### 现状

当前数据库初始化主要依赖 `CREATE TABLE IF NOT EXISTS`，无法处理已有表增加字段、约束变化或数据转换。

#### 建议

- 使用 `PRAGMA user_version` 保存 schema 版本
- 为每个版本提供顺序 migration
- migration 在事务中执行
- 迁移前进行备份或提供可恢复策略
- 对过新、损坏或不兼容数据库给出明确错误

#### 验收标准

- 可以从每个受支持的旧版本升级到当前版本
- 迁移失败不会破坏原数据库
- CI 中包含旧数据库 fixture 的升级测试

### 3.5 优化 SQLite 批量写入

#### 现状

部分 elaboration instance、resolved signal 等数据采用逐条写入，单条 CRUD 又可能分别开启事务，大型工程中会产生明显写放大。

#### 建议

- 使用 `executemany()` 批量写入
- 提供 module、signal、instance、elaboration 数据的批量 API
- 使用文件级或构建级事务
- 记录 scan、parse、extract、SQLite、pyslang 各阶段耗时

#### 验收标准

- 数据写入结果与原实现一致
- 大数据集写入耗时有明确下降
- 事务失败时不产生部分写入

## 4. P2：工程质量与可维护性

### 4.1 为 MCP tools 提供结构化返回值

#### 现状

多数 tools 只返回 Markdown 字符串，适合直接阅读，但客户端难以稳定过滤、组合和二次分析。

#### 建议

逐步统一为类似结构：

```json
{
  "ok": true,
  "data": {},
  "diagnostics": [],
  "summary": "供人阅读的文本"
}
```

优先覆盖 search、hierarchy、fan-in/fan-out 和 elaboration tools，并视兼容性保留文本展示模式。

#### 验收标准

- 返回结构具有稳定 schema
- 结构化数据和文本摘要来源一致
- 旧客户端有明确兼容策略

### 4.2 统一错误与降级诊断

#### 现状

工程中存在多处宽泛的 `except Exception` 和静默 `pass`。允许 pyslang 等可选引擎降级是合理的，但静默失败可能使结果表现为“成功但不完整”。

#### 建议

建立统一诊断模型：

- `severity`
- `engine`
- `file` / `line`
- `message`
- `recoverable`
- `fallback_used`

让 `rtl_index_status` 和 `rtl_elab_report` 能展示最近一次构建的诊断摘要。

#### 验收标准

- 可恢复错误仍允许构建完成，但会留下可查询诊断
- 不再无记录地吞掉关键异常
- 日志和 MCP 报告使用一致的错误分类

### 4.3 建立 CI 和质量门禁

建议增加：

- Ruff 格式和静态检查
- mypy 或 pyright，优先覆盖 models、database 和 indexer 接口
- pytest coverage
- Python 3.10、3.12 测试矩阵
- pyslang 安装和未安装两种环境
- SQLite migration 测试
- PyInstaller smoke test
- `verilog-mcp-server --version` smoke test
- MCP tool registration smoke test

建议第一阶段只阻止新增问题，不必一次性清零所有历史静态检查告警。

### 4.4 清理仓库并同步文档

#### 当前问题

- 存在未跟踪的 `scripts/build-centos8.sh.bak`
- 架构文档尚未完整反映 `eda/`、Yosys、UVM 和参数传播模块
- 并行解析说明与实际实现不一致

#### 建议

- 删除无用备份文件，或明确其版本管理用途
- 更新 README 和 AGENTS.md 中的实际架构
- 将支持状态区分为“稳定”“实验性”“开发中”
- 在发布前自动校验版本号、CLI 版本输出和包元数据一致性

## 5. 推荐实施路线

### 第一阶段：恢复主干完整性

1. 补齐 UVM 数据模型和注册链路
2. 恢复全量测试通过
3. 修复配置浅拷贝问题
4. 修复增量删除导致的过期数据

### 第二阶段：保证索引可靠性

1. 实现全量构建原子替换
2. 建立 SQLite schema migration
3. 将单文件增量更新纳入事务
4. 改用接口指纹判断 pyslang elaboration

### 第三阶段：性能优化

1. 建立不同工程规模的性能基线
2. 批量化 SQLite 写入
3. 验证进程池解析方案
4. 增加阶段耗时及缓存命中率统计

### 第四阶段：接口与工程化

1. 推进 MCP 结构化返回
2. 统一诊断模型
3. 建立 CI、覆盖率和静态检查门禁
4. 清理仓库并同步用户及开发文档

## 6. 建议跟踪指标

后续优化应通过指标验证，而不仅依靠功能测试：

| 指标 | 说明 |
|---|---|
| 全量测试通过率 | 主分支必须能够完成测试收集并通过 |
| 全量索引耗时 | 按 100、1000、10000 文件分档记录 |
| 增量索引耗时 | 分别记录内部逻辑、接口和文件删除场景 |
| SQLite 写入耗时 | 单独统计持久化阶段 |
| pyslang elaboration 耗时 | 同时记录触发原因和缓存命中情况 |
| 峰值内存 | 重点观察并行解析和 elaboration |
| 诊断数量 | 按 engine 和 severity 分类 |
| 索引一致性 | 全量构建结果与增量构建最终结果一致 |

## 7. 完成定义

本轮工程改进可在满足以下条件时视为完成：

- 全量测试稳定通过，不存在测试收集错误
- 全量与增量构建得到一致索引
- 构建失败不会破坏上一版可用索引
- SQLite 支持受控的版本升级
- 大型工程的性能变化有基准数据支撑
- MCP 客户端能获取明确的结果状态和诊断信息
- README、AGENTS.md 与实际实现保持一致
