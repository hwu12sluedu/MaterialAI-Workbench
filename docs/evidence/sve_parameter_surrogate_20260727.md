# SVE 参数空间真实 FE 代理模型证据记录

## 运行信息

- 日期：2026-07-27
- 研究目录：`workspace/sve_parameter_studies/20260727_195212_cfrp_parameter_surrogate`
- 状态：`validated`
- 训练参数组：6
- 每组随机结构：2
- 隔离挑战参数组：1
- 挑战随机结构：2
- SVE 总数：14
- 真实 Abaqus Job：84

## 数据划分

训练参数组由确定性 Latin hypercube 生成。每个参数组的两个随机微结构始终
在同一个 `design_point_id` 下。模型选择使用
`Leave-One-Design-Group-Out`，挑战参数组从标准化、交叉验证、模型选择和
最终拟合中完全隔离。

扫描变量：

- `Vf`
- 纤维数量和最小间隙
- 纤维 `E/nu`
- 基体 `E/nu`
- 每个参数点的随机微结构

## 分组交叉验证与挑战组

| 目标 | 选中模型 | 分组 CV 相对 MAE | 挑战组相对 MAE |
|---|---|---:|---:|
| E1 | Ridge | 1.591% | 1.625% |
| E2 | Ridge | 10.293% | 2.763% |
| E3 | Ridge | 6.343% | 0.557% |
| G12 | Random Forest | 14.204% | 5.733% |
| G13 | Ridge | 3.765% | 5.164% |
| G23 | Ridge | 11.010% | 4.778% |
| nu12 | Ridge | 3.142% | 0.657% |
| nu13 | Ridge | 3.545% | 1.311% |
| nu23 | Gradient Boosting | 4.550% | 2.023% |

- 9/9 个目标在设计组留一交叉验证中优于组外均值基线。
- 挑战组最大逐样本模量相对误差：`6.3389%`。
- 挑战组最大逐样本泊松比绝对误差：`0.015998`。
- 所有预声明质量门通过。

挑战参数点位于训练范围内部，且只有两个非常接近的随机实现，因此该组内
方差很小，挑战 `R2` 会出现负值，不能作为主要判据。本研究使用逐样本工程
误差与训练阶段分组 CV 作为验收依据，并保留完整 `R2`，不隐藏不利指标。

## 产物

```text
sve_parameter_dataset.csv
surrogate_model_comparison.csv
unseen_parameter_predictions.csv
surrogate_learning_curves.csv
models/*.pkl
sve_parameter_result.json
sve_parameter_surrogate_report_cn.md
```

## 质量门

- `all_real_fe_labels_available=true`
- `external_solver_protocol_verified=true`
- `training_and_challenge_groups_disjoint=true`
- `challenge_excluded_from_model_selection=true`
- `minimum_training_group_count_reached=true`
- `minimum_targets_beat_grouped_mean_baseline=true`
- `all_unseen_modulus_predictions_within_tolerance=true`
- `all_unseen_poisson_predictions_within_tolerance=true`

## 结论边界

该证据证明在当前线弹性、连续纤维、周期随机 SVE 和限定参数范围内，可以
建立可追溯的 FE 代理模型。14 个 SVE 仍是方法验证数据量，不支持宣称工业
材料数据库精度，也不覆盖塑性、损伤和界面脱粘。
