# CFRP 严格嵌套调参与神经网络对比

本章接续 [CFRP 分组基线](CFRP_GROUPED_BASELINES_CN.md) 和
[验证协议审计](CFRP_VALIDATION_AUDIT_CN.md)。前两步先固定数据、分组和评价口径，本章才允许调参并加入 MLP。

目标不是证明“神经网络一定优于传统模型”，而是用同一套防泄漏规则回答：面对一种训练时从未见过的 CFRP 材料类型，哪种模型更可靠？

## 1. 学完本章应掌握什么

1. 能解释外层验证与内层调参各自负责什么。
2. 能说明为什么测试材料不能参与选参和预测区间校准。
3. 能读懂 Ridge、Random Forest、SVR 和 MLP 的候选空间。
4. 能从逐样本 OOF 证据判断模型是否真的胜过 Mean 基线。
5. 能解释本轮 MLP 的成功部分、失败部分和下一轮数据需求。
6. 能沿源码追踪一次训练如何生成模型、图、报告和哈希清单。

## 2. 任务边界

输入仍是公开数据中的四个数值特征：

```text
CNT 体积分数
层间材料体积分数
玻璃化转变温度
制造压力
```

输出是弯曲强度、源标签弯曲模量、拉伸强度或源标签 II 型能量释放率中的一个标量。

本章没有训练应力-应变历史，也没有学习增量应力更新。因此这里的 MLP 是**材料性能代理模型**，不是可直接写入 Abaqus UMAT 的**神经网络本构**。后者还需要路径相关训练数据、客观性约束、热力学约束和增量级验证。

## 3. 为什么普通调参会泄漏

假设外层完整留出材料 A。如果先用全部数据选择最好的 `alpha`、网络宽度或激活函数，再报告 A 的成绩，A 的真实值已经间接参与了模型设计。

严格流程是：

```text
外层留出材料 A
  外层训练集：材料 B...I
  外层测试集：材料 A

  只在材料 B...I 内部做第二层留一材料验证
    比较候选参数的 pooled inner OOF MAE
    选择内层 MAE 最小的参数
    用选中参数在 B...I 上重训
    预测从未参与选参的材料 A

对 A...I 依次重复，拼成完整 outer OOF 预测
```

外层测试真实值只在最后计算误差时出现。它不能参与：

- 超参数选择；
- 模型拟合；
- 特征或目标缩放器拟合；
- 预测区间宽度校准；
- 失败后手工挑选更好参数。

这正是 `tests/test_experimental_baselines.py` 中“把外层材料真实值整体增加 10000 后，该折参数、预测和区间不变”回归测试要证明的事情。

## 4. 五个模型族在检查什么

| 模型族 | 核心假设 | 本轮作用 |
|---|---|---|
| Mean | 输入没有可迁移信息 | 最低基线；复杂模型至少应降低 MAE |
| Ridge | 标准化特征与目标近似线性相关 | 小样本、共线特征下的低方差基线 |
| Random Forest | 存在阈值、非线性和变量交互 | 检查树模型能否发现局部规则 |
| SVR | 小样本中存在平滑非线性关系 | 通过 RBF 核检查非线性映射 |
| MLP | 多层非线性组合可稳定迁移 | 检查神经网络是否获得真实外层提升 |

SVR 和 MLP 同时标准化输入与目标。MLP 使用确定性随机种子和 `lbfgs` 求解器，适合当前小型表格数据；候选网络保持很小，避免把参数量堆到样本量无法支撑的程度。

## 5. 候选空间

`smoke` 只验证程序闭环，不能用于最终结论。`standard` 用于正式比较：

| 模型族 | `standard` 候选 |
|---|---|
| Mean | 1 个训练均值模型 |
| Ridge | `alpha = 0.01, 0.1, 1, 10, 100` |
| Random Forest | 深度 `None/4` 与叶节点最小样本 `1/2` 的 4 种组合 |
| SVR | `C = 1/10/100` 与 `gamma = scale/0.1` 的 6 种组合 |
| MLP | `[4]`、`[8]`、`[16]`、`[16,8]` 等小网络，`tanh/relu` 与两档 L2 正则，共 8 个候选 |

所有候选按内层逐样本 OOF MAE 排序。若 MAE 相同，依次比较收敛警告数、RMSE 和稳定候选 ID，保证选择可重复。

## 6. 运行

先确保已准备受控数据：

```powershell
conda run -n pylabfea materialai-cfrp-data --accept-license
```

运行四目标、五模型正式实验：

```powershell
conda run -n pylabfea materialai-cfrp-nested-models
```

只学习弯曲强度和三个模型：

```powershell
conda run -n pylabfea materialai-cfrp-nested-models `
  --target flexural_strength_mpa `
  --family mean `
  --family ridge `
  --family mlp `
  --search-profile standard
```

快速检查 CLI 和产物契约：

```powershell
conda run -n pylabfea materialai-cfrp-nested-models `
  --target flexural_strength_mpa `
  --family mean `
  --family mlp `
  --search-profile smoke
```

## 7. 如何读产物

```text
workspace/experiments/cfrp_nested_models/<run_id>/
├─ inner_search.csv
├─ predictions.csv
├─ fold_metrics.csv
├─ model_comparison.csv
├─ summary.json
├─ run_manifest.json
├─ REPORT_CN.md
├─ figures/
├─ models/
└─ model_cards/
```

建议按以下顺序阅读：

1. `run_manifest.json`：确认数据哈希、参数、运行库和外层测试未参与选择。
2. `inner_search.csv`：查看每个外层折的候选排名和选中参数。
3. `predictions.csv`：检查每个样本的 outer OOF 预测、区间和留出材料。
4. `fold_metrics.csv`：找出最难迁移的材料类型。
5. `model_comparison.csv`：最后才看全局排名。
6. `models/`：仅用于后续推理；不能用训练拟合成绩替代 OOF 证据。

## 8. 本轮官方数据实测结果

配置为官方数据 v1、`random_state=42`、标准候选空间、100 棵随机森林和 90% 名义区间。所有指标均来自外层整类材料留出的 OOF 预测。

| 目标 | 最佳模型 | 最佳 MAE | 最佳 R2 | MLP MAE | MLP R2 | 结论 |
|---|---|---:|---:|---:|---:|---|
| 弯曲强度 | Ridge | 24.413 MPa | 0.955 | 54.749 MPa | 0.742 | MLP 学到信号但明显不如 Ridge |
| 源标签弯曲模量 | Ridge | 2.834 | 0.853 | 7.618 | -0.110 | MLP MAE 胜过 Mean，但跨材料排序不可靠 |
| 拉伸强度 | Random Forest | 5.996 MPa | -0.096 | 10.687 MPa | -2.345 | 现有特征不足，复杂模型没有稳定价值 |
| 源标签 II 型能量释放率 | Ridge | 198.731 | 0.471 | 1631.733 | -25.300 | MLP 对留出材料发生严重外推失稳 |

与固定 `alpha=1` 的上一轮基线相比，嵌套选择把弯曲强度 Ridge MAE 从约 40.676 降到 24.413，也让 II 型指标的 Ridge 超过 Mean。这说明**严格调参有价值，但收益首先出现在低容量模型上**。

MLP 没有赢不是需要隐藏的失败。它说明 62 行、9 类材料和 4 个宏观输入不足以稳定支持神经网络迁移，尤其 II 型断裂能缺少界面、铺层、裂纹和试验条件信息。

本轮弯曲强度和 II 型目标的选中 MLP 外层重训没有收敛警告；弯曲模量与拉伸强度的部分选中拟合触及迭代上限。警告计数分别写入选参表、模型比较表和模型卡。它们不会被静默吞掉，也不能被解释成可直接部署的模型。

## 9. 预测区间为什么仍需谨慎

每个外层折使用该折训练材料内部、选中候选的内层 OOF 绝对残差计算有限样本分位数，再给外层测试材料生成对称区间。测试材料真实值不参与区间校准。

名义 90% 不等于实际一定覆盖 90%。例如本轮弯曲强度 MLP 的经验覆盖率约 64.5%，II 型 MLP 约 42.9%。欠覆盖是模型对分布外材料过度自信的直接证据，应触发补数据或回到 Abaqus/试验，而不是只扩大图的坐标轴。

## 10. 源码阅读路线

1. `train_cfrp_nested_models()`：外层循环、模型保存和产物编排。
2. `build_search_spaces()`：两档候选空间及确定性候选 ID。
3. `_select_candidate()`：内层按材料留一、汇总 OOF MAE 和选参。
4. `_make_candidate_estimator()`：缩放、模型和随机性的实际定义。
5. `_fit_with_warning_count()`：捕获而不隐藏 MLP 收敛警告。
6. `_outer_prediction_rows()`：逐样本证据与区间字段。
7. `_rank_families()` 和 `_build_summary()`：只用外层 OOF 排名。
8. `_save_full_model()`：全数据模型、模型卡和 pickle 哈希。
9. `_render_report()`：把机器可读结果变成中文结论。
10. `run_experimental_nested_models.py`：CLI 参数、错误码和 JSON 输出。

## 11. 动手练习

1. 先用 `smoke` 跑弯曲强度，手工在 `inner_search.csv` 核对一个外层折的最优候选。
2. 从 `predictions.csv` 按 `test_group` 汇总 MAE，并与 `fold_metrics.csv` 对照。
3. 修改随机种子重复实验，观察 Random Forest/MLP 结果稳定性；不要挑最好的一次报告。
4. 增加一个 MLP 候选，但必须先写下物理或统计理由，再用同一外层协议比较。
5. 为 II 型目标列出缺失特征清单，并标注可来自文献、试验、RVE 或 Abaqus 的字段。

## 12. 面试表述

可以这样讲：

> 我在公开 CFRP 试验数据上没有直接随机切分，而是把一种材料类型完整留作外层测试，并只在剩余材料内部做第二层分组调参。Mean、Ridge、随机森林、SVR 和小型 MLP 使用相同外层折比较，逐样本 OOF 预测、候选排名、区间和数据哈希全部落盘。结果中调参后的 Ridge 对弯曲强度达到约 24.4 MPa MAE 和 0.955 的跨材料 R2，优于 MLP；MLP 对 II 型断裂能明显失稳。这说明当前瓶颈是界面、铺层和断裂条件等物理特征，而不是网络不够大。下一步会把经质量门控的 RVE、Abaqus 和试验数据接入同一验证协议。

这段话的重点是你理解了任务定义、泄漏风险、模型选择和失败诊断，而不是背诵一个最高分。

## 13. 通往原创项目的下一步

下一阶段不应继续在 62 行数据上堆网络，而应建立可扩展的数据合同：

```text
微观参数与制造参数
-> 真实 RVE/PBC Abaqus 求解
-> 有效刚度、强度或损伤特征
-> 宏观带孔板响应
-> 严格分组代理模型
-> 不确定性触发新的仿真或试验
```

当样本扩展到不同铺层、纤维角度、界面参数和载荷路径后，再比较表格 MLP、残差多保真模型以及面向场数据的 CNN/GNN。评价门槛仍是对未见材料体系、几何或载荷工况的外层验证，而不是训练集拟合。
