# 未见 SVE 材料卡三维带孔板传播证据记录

## 运行信息

- 日期：2026-07-28
- 运行目录：`workspace/sve_plate_propagations/20260728_134432_unseen_sve_plate_propagation`
- 来源参数研究：`20260727_195212_cfrp_parameter_surrogate`
- 挑战 SVE：2
- 三维带孔板模型：4
- 状态：`validated`

## 固定结构题目

- 板长：120 mm
- 板宽：40 mm
- 厚度：2 mm
- 孔半径：5 mm
- 施加轴向应变：0.003
- 网格尺寸：2 mm
- 每个挑战微结构分别使用代理九常数和 RVE 真值九常数
- 几何、网格、边界、载荷和后处理完全一致

## 真实结果

| 挑战 SVE | 指标 | RVE 真值卡 | 代理卡 | 相对误差 |
|---|---|---:|---:|---:|
| 1 | 孔边最大 Mises / MPa | 1007.614 | 980.243 | 2.716% |
| 1 | 加载端反力 / N | 15266.263 | 15042.973 | 1.463% |
| 1 | 最大位移 / mm | 0.360261 | 0.360264 | 0.001% |
| 2 | 孔边最大 Mises / MPa | 1004.364 | 976.065 | 2.818% |
| 2 | 加载端反力 / N | 15176.586 | 14973.490 | 1.338% |
| 2 | 最大位移 / mm | 0.360266 | 0.360262 | 0.001% |

汇总：

- 最大应力相对误差：`2.8176%`
- 最大反力相对误差：`1.4626%`
- 最大位移相对误差：`0.000964%`
- 4/4 个 Abaqus Job 完成
- 全部结构传播质量门通过

## 恢复验证

第一个 Job 求解和核心 ODB 摘要已经完成，但旧兼容输出目录缺失导致后处理
进程返回 1。修复后，同一研究目录识别已有完整
`plate_odb_summary.json`，直接接管该结果，并继续其余三个 Job。没有重复提交
首个模型，也没有将非零后处理返回码伪装成成功。

## 质量门

- `parameter_surrogate_verified=true`
- `all_paired_abaqus_cases_completed=true`
- `all_material_cards_positive_definite=true`
- `same_geometry_mesh_and_load_for_each_pair=true`
- `all_stress_responses_within_tolerance=true`
- `all_reaction_responses_within_tolerance=true`
- `all_displacement_responses_within_tolerance=true`

## 结论边界

该算例证明：在当前线弹性参数范围内，代理模型的材料常数误差没有在这一固定
三维带孔板中明显放大。它属于数值传播验证，不是独立实验验证，不预测损伤、
极限载荷、界面脱粘或真实复材失效。
