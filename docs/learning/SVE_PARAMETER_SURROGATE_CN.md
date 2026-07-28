# SVE 参数空间代理模型：真实 FE 标签与无泄漏验证

## 1. 从“随机种子实验”升级到工程参数研究

只改变随机种子，可以估计同一参数点的微结构离散性，却不能训练一个能够
回答“材料参数或体积分数变化后会怎样”的代理模型。本阶段同时改变：

- 目标纤维体积分数 `Vf`
- 纤维数量
- 最小纤维间隙
- 纤维杨氏模量与泊松比
- 基体杨氏模量与泊松比
- 每个参数点内的随机微结构实现

每个样本都实际运行六个 Abaqus 均匀化 Job，不使用混合律或合成公式冒充
FE 标签。

## 2. 设计空间

默认训练设计使用确定性 Latin hypercube，范围为：

| 参数 | 默认范围 |
|---|---:|
| `Vf` | 0.22 到 0.38 |
| 纤维数量 | 8 到 18 |
| 最小间隙 | 0.001 到 0.004 |
| 纤维 `E` / MPa | 205000 到 245000 |
| 纤维 `nu` | 0.18 到 0.22 |
| 基体 `E` / MPa | 2800 到 4200 |
| 基体 `nu` | 0.32 到 0.38 |

默认研究包含 6 个训练参数组，每组 2 个随机实现；另有 1 个完全隔离的
挑战参数组和 2 个随机实现，共 14 个 SVE、84 个 Abaqus Job。

## 3. 特征与目标

模型只使用求解前可获得的信息：

```text
参数特征
  target_vf, fiber_count, minimum_gap,
  fiber_e, fiber_nu, matrix_e, matrix_nu

几何与统计特征
  solver_raster_vf, fiber_radius, minimum_surface_gap,
  S2(0), S2(y/4), S2(z/4), S2(diagonal/4), S2_mean
```

预测目标为 9 个工程常数：

```text
E1 E2 E3 G12 G13 G23 nu12 nu13 nu23
```

## 4. 防止数据泄漏

同一参数点的两个随机实现高度相关，不能把一个放训练集、另一个放验证集。
本项目采用 `LeaveOneGroupOut`：

1. `design_point_id` 是分组键。
2. 每折完整留出一个参数组。
3. 标准化器只在当前折训练数据上拟合。
4. 模型比较只看分组折外预测。
5. 挑战参数组在特征缩放、模型选择和最终拟合期间完全不可见。
6. 全部训练结束后才打开挑战组，与真实 Abaqus 结果比较。

这比普通随机划分更严格，也更接近“预测一个没算过的材料参数点”。

## 5. 候选模型

每个目标独立比较：

- Ridge：线性、可解释、适合小样本基线。
- Random Forest：捕捉参数非线性和交互。
- Gradient Boosting：小样本表格数据的强基线。
- 小型 MLP：验证神经网络链路，但不预设它一定最好。

模型按分组交叉验证 RMSE 选择。报告同时给出组外均值基线，避免只展示
看似较小、实际上没有信息增益的误差。

## 6. 不确定性

对每个目标，工作台从分组折外残差计算 90% 绝对残差分位数，并为挑战
预测输出：

```text
prediction_lower_90
prediction
prediction_upper_90
interval_contains_truth
```

这是适合当前小样本阶段的模型无关区间，不等于严格的工业可靠性区间。
样本扩大后应升级为分组 conformal calibration 或显式概率模型。

## 7. 操作步骤

前置条件是已经通过的外部验证结果：

```powershell
materialai-sve-parameter-surrogate `
  --create `
  --external-validation-result "<external_result.json>" `
  --design-points 6 `
  --realizations 2 `
  --challenge-realizations 2 `
  --mesh 48 `
  --cpus 2
```

返回研究目录后，可以先跑一个样本：

```powershell
materialai-sve-parameter-surrogate `
  --study-dir "<study_dir>" `
  --run-next
```

确认 Abaqus 环境正常后续跑全部样本并自动训练：

```powershell
materialai-sve-parameter-surrogate `
  --study-dir "<study_dir>" `
  --run-all
```

如果样本已完成，只重新训练和出报告：

```powershell
materialai-sve-parameter-surrogate `
  --study-dir "<study_dir>" `
  --analyze
```

## 8. 输出物

| 文件 | 用途 |
|---|---|
| `sve_parameter_plan.json` | DOE、样本和断点状态 |
| `sve_parameter_dataset.csv` | 14 条真实 FE 数据 |
| `surrogate_model_comparison.csv` | 每目标、每模型的分组 CV 指标 |
| `unseen_parameter_predictions.csv` | 挑战组预测、误差和区间 |
| `surrogate_learning_curves.csv` | 训练组数量与误差 |
| `models/*.pkl` | 9 个最终模型及特征元数据 |
| `sve_parameter_result.json` | 全部质量门 |
| `sve_parameter_surrogate_report_cn.md` | 中文报告 |

## 9. 通过标准

默认质量门包括：

1. 全部样本具有真实六工况 FE 标签。
2. 全部标签带有外部求解协议验证。
3. 训练组与挑战组完全分离。
4. 至少 4 个独立训练参数组。
5. 至少 6/9 个目标在分组 CV 中优于均值基线。
6. 挑战组所有模量相对误差不超过 12%。
7. 挑战组所有泊松比绝对误差不超过 0.035。

若结果为 `needs_more_data`，应保留失败指标，扩大参数组或改进特征；不能
为了得到绿色状态而事后放宽容差。

## 10. 面试时如何讲

可以用下面这条主线：

> 我先用公开 PBC 文献验证 Abaqus 均匀化协议，再用 Latin hypercube
> 扫描体积分数、微结构和组分弹性参数。每个参数组保留多个随机 SVE，
> 用 Leave-One-Design-Group-Out 避免同组微结构泄漏，比较线性、树模型
> 和 MLP，最后对完全未见参数组做 Abaqus 对照并输出不确定区间。

需要主动说明：当前结论只适用于限定的线弹性、连续纤维、周期 SVE 参数
空间。它证明了可追溯代理建模方法，不代表已经解决所有复材失效预测。
