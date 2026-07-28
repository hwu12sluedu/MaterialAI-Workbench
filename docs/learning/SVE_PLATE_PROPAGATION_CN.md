# 未见 SVE 材料卡到三维带孔板：结构传播闭环

## 1. 为什么代理模型还要进入结构模型

材料代理的工程目标不是得到漂亮的 `R2`，而是用更低成本提供结构分析需要
的材料参数。即使九个工程常数各自误差不大，它们组合后仍可能：

- 形成非正定材料卡，Abaqus 无法使用。
- 改变孔边应力集中。
- 改变加载端反力和整体刚度。
- 在结构响应中放大某些材料常数误差。

因此，本阶段把挑战 SVE 的代理材料卡与 Abaqus 均匀化真值材料卡分别送入
完全相同的三维带孔板。

## 2. 固定题目

```text
已知：
  未见参数组中的两个随机周期 SVE
  每个 SVE 的六工况 Abaqus 均匀化九常数
  参数代理模型预测的九常数

求：
  在同一 120 x 40 x 2 mm、孔半径 5 mm 的三维板中，
  施加 0.3% 轴向应变后，代理材料卡相对真值材料卡造成的
  孔边 Mises 应力、总反力和最大位移误差。
```

默认网格尺寸为 2 mm。两个挑战微结构各有真值和代理两个结构模型，共
4 个真实 Abaqus Job。

## 3. 数据流

```text
sve_parameter_result.json
  -> 检查参数代理门
unseen_parameter_predictions.csv
  -> 按 sample_id 重建 9 常数代理卡
sve_parameter_dataset.csv
  -> 读取同一样本的 9 常数 FE 真值卡
  -> 正定性检查与不使用真值的可行域投影
  -> 生成 4 个相同几何/网格/载荷的带孔板
  -> Abaqus 求解与 ODB 提取
  -> 真值/代理响应误差
  -> 质量门、图、CSV 和中文报告
```

## 4. 材料卡可行性

九个目标由独立模型预测，组合后不一定构成正定柔度矩阵。流程按以下顺序
处理代理材料卡：

1. 模量限制在训练范围外的保守扩展区间。
2. 泊松比限制在 `[-0.45, 0.45]`。
3. 检查正交材料刚度矩阵正定性。
4. 若仍不可行，逐步向训练集均值材料卡混合。
5. 全程不读取挑战样本的真值来修正预测。

投影信息写入计划文件，包含裁剪项、混合权重和
`challenge_truth_used=false`。

## 5. 结构响应

ODB 后处理提取：

- `max_mises_near_hole_mpa`
- `max_mises_mpa`
- `reaction_force_x_magnitude`
- `max_axial_displacement`
- `max_displacement`

由于位移由边界条件施加，最大位移通常几乎相同。孔边应力和加载端反力更能
说明材料卡误差如何传播到结构响应。

## 6. 操作

准备研究：

```powershell
materialai-sve-plate-propagation `
  --create `
  --parameter-study-dir "<validated_parameter_study>" `
  --mesh-size 2.0 `
  --cpus 2
```

先跑一个结构 Job：

```powershell
materialai-sve-plate-propagation `
  --run-dir "<run_dir>" `
  --run-next
```

续跑全部并分析：

```powershell
materialai-sve-plate-propagation `
  --run-dir "<run_dir>" `
  --run-all
```

## 7. 断点恢复

每个结构 Job 的状态写入 `sve_plate_propagation_plan.json`。如果求解完成、
后处理进程却异常退出，只要 `plate_odb_summary.json` 的五项响应完整，续跑
会接管已有结果，不重复提交 Job。

## 8. 质量门

默认要求：

1. 参数代理研究已验证。
2. 四个 Abaqus 结构 Job 全部完成。
3. 四张材料卡均正定。
4. 每对模型使用相同几何、网格和载荷。
5. 所有应力响应相对误差不超过 10%。
6. 所有反力响应相对误差不超过 10%。
7. 所有位移响应相对误差不超过 2%。

## 9. 面试表述

> 我没有停在材料参数回归指标，而是将完全未见参数组的代理九常数与六工况
> Abaqus 均匀化真值分别映射到同一三维带孔板，比较孔边应力、反力与位移。
> 流程带正定材料卡约束、断点恢复和预声明误差门，因此能说明材料代理误差
> 是否会在结构模型中被放大。

必须补充：该传播验证仍是数值对数值，不是实验验证；线弹性模型也不能预测
复材失效载荷。
