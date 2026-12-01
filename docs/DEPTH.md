# 社区种子图书馆配包的模块与故障回归

- 领域：AI/ML - 搜索与推荐
- 社区种子管理员根据园艺教学活动提交的育苗套餐草单生成按可播种期和品类限额生成的借种篮。

## 功能模块

| 模块 | 操作 | 入口 | 核心文件 | 测试 |
| --- | --- | --- | --- | --- |
| M1 seed_editions | 增量登记、发布、回滚并记录当前激活代际 | `POST /releases` | `src/seedround/seed_editions/contracts.py`  `src/seedround/seed_editions/service.py` | `tests/test_seed_editions.py` |
| M2 garden_facets | 按字典改写查询，分面路径可按祖先筛选，同字段并集跨字段交集 | `POST /recommend-seed` | `src/seedround/garden_facets/contracts.py` `src/seedround/garden_facets/field_index.py` `src/seedround/garden_facets/service.py` | `tests/test_garden_facets.py` |
| M3 sowing_proximity | 按半衰期折算观测信号，近期开场作小幅时效加成 | `POST /recommend-seed` | `src/seedround/sowing_proximity/contracts.py` `src/seedround/sowing_proximity/freshness.py` `src/seedround/sowing_proximity/service.py` | `tests/test_sowing_proximity.py` |
| M4 kit_check | 逐项校验配包件的有效期、总件数、必备项与禁止项 | `POST /recommend-seed` | `src/seedround/kit_check/contracts.py` `src/seedround/kit_check/kit.py` `src/seedround/kit_check/service.py` | `tests/test_kit_check.py` |
| M5 variety_basket | 按相关性、覆盖和截止时点重排，候选上限按品类约束 | `POST /recommend-seed` | `src/seedround/variety_basket/contracts.py` `src/seedround/variety_basket/mix.py` `src/seedround/variety_basket/service.py` | `tests/test_variety_basket.py` |
| M6 loan_manifest | 记录决定与后续结果，按窗口查阅去重后的观测 | `GET /activity` | `src/seedround/loan_manifest/contracts.py`  `src/seedround/loan_manifest/service.py` | `tests/test_loan_manifest.py` |
| M7 growing_calendar | 参考地温、仓储周期和借用份额核对种袋可领性 | `POST /recommend-seed` | `src/seedround/growing_calendar/contracts.py` `src/seedround/growing_calendar/growing_calendar_rules.py` | `tests/test_growing_calendar.py` |

## 边界回归

| 编号 | 故障 | 处理位置 | 测试 |
| --- | --- | --- | --- |
| TRAP-23 | 闭区间会重复纳入已经到期的记录 | `src/seedround/kit_check/service.py` | `tests/test_kit_check.py::TestVisibility::test_explicit_end_is_exclusive` |
| TRAP-26 | 陈旧激活代际覆盖新变动 | `src/seedround/seed_editions/service.py` | `tests/test_seed_editions.py::TestCatalog::test_adjacent_versions_compare_epoch` |
| TRAP-41 | 进程重启不能丢失已发布代际 | `src/seedround/seed_editions/service.py` | `tests/test_seed_editions.py::TestCatalog::test_commit_and_restart` |
| TRAP-42 | 未来的运营数据不能影响当前请求 | `src/seedround/sowing_proximity/service.py` | `tests/test_sowing_proximity.py::TestSignal::test_future_clock_does_not_enter_decay` |
| TRAP-43 | 空查询无候选也有确定结果 | `src/seedround/garden_facets/service.py` | `tests/test_garden_facets.py::TestRetrieval::test_empty_request_distinct_from_dirty_row` |
| TRAP-53 | 加入其他候选不改变已存在候选的信号 | `src/seedround/sowing_proximity/service.py` | `tests/test_sowing_proximity.py::TestSignal::test_candidate_invariance_in_mixed_batch` `tests/test_garden_facets.py::TestRetrieval::test_facet_mask_isolates_scores` |
| TRAP-54 | 修改字典后下游不复用上一份索引 | `src/seedround/garden_facets/service.py` | `tests/test_garden_facets.py::TestRetrieval::test_upstream_dictionary_replacement` |

发布安装同一个版本的索引、信号、限制与排序策略。服务以一次读取获得内容和实时限制，每张回执记录使用的版本与激活代际。

## 追加不变量（异常时钟仲裁与召回代际隔离）

| 编号 | 故障 | 处理位置 | 测试 |
| --- | --- | --- | --- |
| TRAP-61 | 多源同级同刻读数冲突时按列表顺序跳变，或直接坍缩为畸形基线 | `src/seedround/sowing_proximity/freshness.py::latest_authorized` | `tests/test_clock_arbitration.py::TestClockArbitration::test_same_level_same_time_conflict_resolves_without_order_jump` |
| TRAP-62 | 未来/过期/畸形退化固定吃高基线，反超老实衰减的批次；压谷底又让上报不齐的小站成片掉篮 | `src/seedround/sowing_proximity/service.py::batch_ordering_caps` | `tests/test_clock_arbitration.py::TestClockArbitration::test_future_expired_and_malformed_never_outrank_decayed_normal` `test_degraded_only_batch_keeps_calibrated_baseline` |
| TRAP-63 | 已开播档期（`slot_at<=at`）的权重可能高于未开播但衰减/弱值的观测 | `src/seedround/sowing_proximity/service.py::batch_ordering_caps` | `tests/test_clock_arbitration.py::TestClockArbitration::test_started_slot_does_not_outrank_upcoming_slot` |
| TRAP-64 | 并发发版携带召回禁件后，旧激活代际的运行回执仍可被 `recall_decision`/`replay` 读出 | `src/seedround/seed_editions/service.py::recall_findings`（流事件 `recall` 标记） `src/seedround/loan_manifest/service.py::Receipts`（`generation_guard` 闸门） `src/seedround/flow.py::Desk`（装配） | `tests/test_recall_receipt_isolation.py` |

仲裁与打分规则：

- 时钟为单映射时按原形状透传；为列表时先按 `(observed_at, priority)` 取最高（时间优先、同级同刻再比优先级），并列冲突用与顺序无关的全序决胜：稳定来源标识（`source/origin/station/...`）→ 规范 JSON 载荷。
- 批次评分分三层：`TIME_DECAY`（未开播/无档期的正常观测）、`SLOT_ALREADY_STARTED`（已开播）、其余退化原因。同批存在上层观测时，下层信号上限钳到上层最弱值的 `0.9` 倍，保证严格不倒挂且仍为正；批次只有单一退化层时保留 `signal.baseline=.72`，上报不齐的站点仍能出篮。
- 发版变更集中的配包件命中生效 `guard.prohibited`，或本次策略新增禁种且已被在册配包使用，即写 `recall=true` 的 publish 事件（随 SQLite 流持久化，重启可查）。回执读取时若存在 offset 大于该回执代际的召回发版，`recall_decision` 按 `RUN_NOT_FOUND` 处理、`replay` 返回 `None`；当前召回代际自身的回执不受影响。
