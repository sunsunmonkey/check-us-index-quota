---
name: check-us-index-quota
description: 纳指/标普500 QDII 基金的每日申购合规校验 + 额度变化追踪 + 定投计划管理。读取本地 JSON 购买记录 + 实时跑 scripts/quota.py 取天天基金限额并与上次快照 diff，按基金名称逐一比对：超额抛异常、未超额输出报告，并单独呈现「额度变化」段。还支持用户增删改定投计划（即更新 data/purchases.json）。触发词包括"检查纳指额度""纳指额度今天有变化吗""哪些基金恢复申购了""对比上次额度""quota diff""走一下投资表校验""更新定投""加个定投""删掉定投""修改定投金额"等。
---

# check-us-index-quota

两个目标：

1. **合规校验**：今日购买金额 vs 今日限额，超了就 raise
2. **变化追踪**：今日限额 vs 上次快照，上调/下调/暂停/恢复/新增/下架
3. **定投管理**：增删改 `data/purchases.json` 中的定投计划

## 硬约束

- 每次都**重新读** JSON 购买记录 + **重新跑** `scripts/quota.py`，禁止缓存
- 按**基金名称**匹配（JSON 中只有 name，通过 quota.py 返回的 name 字段关联）
- 脚本默认自动落快照 + 自动 diff，**不要加 `--no-snapshot`**（除非用户明确要求）
- 判定：`金额 > 限额` 或 `状态=暂停申购 & 金额>0` → 异常（raise）；JSON 里出现脚本未返回的名称 → 警告

## 工作流

**Step 1. 读本地 JSON 购买记录**

- 文件路径：`data/purchases.json`（相对于 skill 目录）
- JSON 结构（纯数组，每条含 name/amount）：
  ```json
  [{ "name": "华安纳斯达克100ETF联接A", "amount": 1000 }]
  ```
- 如果文件不存在或为空数组，直接停止执行，并提示用户提供基金名称和金额来补充定投计划
- 同基金多笔按 `name` 聚合求和 `amount`
- 匹配方式：用 JSON 中的 `name` 与 quota.py 返回的 `name` 做子串匹配

**Step 2. 跑 `scripts/quota.py`**

```bash
python3 scripts/quota.py              # 默认：表格 + diff + 存档
python3 scripts/quota.py --json       # 合规校验推荐,字段:hits/diff/baseline
python3 scripts/quota.py --diff-only  # 只问变化
python3 scripts/quota.py --since YYYY-MM-DD  # 指定基线
python3 scripts/quota.py --history    # 列出最近 10 份快照
```

`diff` 分组：`limit_up` / `limit_down` / `to_paused` / `to_open` / `added` / `removed`，每项含 `prev_limit`、`prev_status`。快照落在 `data/snapshots/`。

**Step 3. 比对 & 结论**

- 异常行用 `❌` 前缀优先输出，再 raise / 非零退出
- 发现异常时，从 quota.py 返回的 hits 中筛选**可申购**（限额 > 0 且状态非暂停）的基金，组合推荐以补齐超额/不可申购的缺口金额；**替代方案必须同类替代：纳斯达克类基金只能用纳斯达克类替代，标普500类基金只能用标普500类替代，不可交叉推荐**；
- 全通过时输出紧凑汇总表 + 额度变化摘要（**diff 非空必须单独一段呈现**，不能藏在 ✅ 里）

**Step 4. 纯变化查询**：用户只问额度变化时，跳过 Step 1，直接 `--diff-only`。

## 定投计划管理（独立任务）

用户要求增删改定投时，直接编辑 `data/purchases.json`，不走 Step 1~4 流程。

- **新增定投**：向数组追加 `{ "name": "基金名称", "amount": 金额 }`
- **删除定投**：从数组中移除对应记录
- **修改金额**：更新对应记录的 `amount`
- 编辑后保持 JSON 格式合法（缩进 2 空格，末尾换行）
- 修改完成后可询问用户是否需要跑一次合规校验

## 脚本改造边界

- API URL / Headers / 过滤 / 排序 → **禁止改**
- 快照 & diff 相关函数 → 可按需扩展（CSV 导出、时间窗统计等）
- 改动只在 skill 目录内的 `scripts/quota.py`

## 输出样式（参考）

全通过 + 有变化：

```
✅ 纳指/标普500 QDII 今日申购合规校验通过
| 代码 | 名称 | 今日买入 | 当前限额 | 结果 |
...
📈 较上次快照的额度变化
- 上调：017894 ...  3,000 → 5,000 元/日
- 转暂停：159513 ...（原 200 元/日）
```

异常：

```
❌ 发现超额 / 不可申购
- 基金 040046 ...: 今日 2,000 > 限额 1,000，超 1,000 元
📊 额度变化（供替代方案）: ...
(raise / 非零退出)
```

## 误区

- ❌ 代码匹配（JSON 中无 code 字段）/ 复用上一轮输出 / 忽略"暂停申购"状态
- ❌ 无脑 `--no-snapshot`（断基线）
- ❌ 把 diff 藏在成功汇总里
