# Pathan 2019 方法对照：Abaqus RVE 到机器学习代理模型

## 1. 这道题要解决什么

传统复合材料 CAE 的困难不只是“求解慢”，还包括：

- 微结构几何、组分参数和边界条件稍有变化，等效性能就会变化；
- 少量规则模型可能给出看似稳定、实际不具代表性的结果；
- 代理模型很容易把有限元输出列误当输入，形成标签泄漏；
- 材料常数误差较小，也可能在孔边应力等局部响应中被放大。

本先导题目建立一条可审计闭环：

```text
两相三维 RVE
-> Abaqus 严格周期边界六工况
-> IVOL 体积平均
-> 6 x 6 刚度重构与质量门
-> 二点相关函数 / 工程特征
-> LOOCV 选模
-> 未见 16 纤维外部测试
-> 九常数正交材料卡
-> 三维带孔板传播验证
```

它回答的是“这条 FE-ML 软件与方法链是否跑通”，不是“12 个样本是否已经解决复合材料预测精度问题”。

## 2. 对照文献

参考文献：

> Pathan et al., *Predictions of the mechanical properties of unidirectional
> fibre composites by supervised machine learning*, Scientific Reports, 2019.
> [原文](https://www.nature.com/articles/s41598-019-50144-w)

论文的主要设置：

- 1800 个二维单向纤维统计体元；
- 纤维体积分数为 10% 到 60%，纤维半径为 4、5、6 微米；
- 每个参数组合生成 100 个随机周期微结构；
- 采用二点相关函数描述微结构，再降到 50 个 PCA 主成分；
- 纤维为 30 GPa、泊松比 0.2 的各向同性材料；
- 基体为 3 GPa、泊松比 0.3、屈服强度 120 MPa 的理想弹塑性材料；
- 平面应变、周期边界，预测 `E22`、`E33`、`G23` 和横向屈服强度；
- 使用嵌套 10 折交叉验证和 Gradient Boosting Regression；
- 论文报告的预测误差最高约为 5%。

本项目不能把下面的先导结果称为论文复现。差异如下：

| 项目 | Pathan 2019 | 当前先导题目 |
|---|---|---|
| 微结构 | 1800 个二维随机周期 SVE | 12 个三维规则阵列 RVE |
| 材料行为 | 基体理想弹塑性 | 两相均为线弹性 |
| 数据规模 | 每组 100 个随机实现 | 8 个训练、4 个外部测试 |
| 特征 | 2PC + 50 PCA | 2PC + 折内最多 5 PCA；另有严格工程白名单 |
| 验证 | 嵌套 10 折 | 训练组 LOOCV + 未见纤维数外部测试 |
| 可预测目标 | 弹性和横向屈服强度 | 九个正交各向异性弹性常数 |

## 3. 为什么这样设计 12 个样本

训练组：

```text
纤维数 = 4, 9
目标 Vf = 0.15, 0.30, 0.45, 0.60
总计 8 个样本
```

外部测试组：

```text
纤维数 = 16
目标 Vf = 0.08, 0.18, 0.33, 0.50
总计 4 个样本
```

关键点不是随机留出 25% 数据，而是让训练阶段完全看不到“16 根纤维”这一几何复杂度。外部测试因而检查从 4/9 根规则阵列向 16 根规则阵列的迁移，而不是同一分布中的随机拆分。

纤维数与体积分数仍不足以描述一般随机微结构。因此代码还从真实 `phase_map.csv` 计算二点自相关：

```python
F = fft2(fiber_phase)
S2 = ifft2(F * conjugate(F)) / number_of_pixels
```

PCA 必须在每个 LOOCV 训练折内部拟合。若先对完整数据做 PCA，再交叉验证，会让测试样本的信息进入特征空间。

## 4. 有限元标签如何进入数据集

每个 RVE 运行六个宏观应变工况：

```text
EXX, EYY, EZZ, GXY, GXZ, GYZ
```

每个工况提取完整六分量平均应力与应变，并用 `IVOL` 做积分点体积加权。随后求解：

```text
Sigma = C Epsilon
C_raw = Sigma inverse(Epsilon)
C_sym = 0.5 (C_raw + transpose(C_raw))
S = inverse(C_sym)
```

只有以下条件全部通过，工程常数才进入训练数据集：

- 六个独立工况全部完成；
- 应力、应变矩阵有限且应变矩阵可逆；
- 刚度矩阵互易对称误差小于阈值；
- 对称刚度矩阵正定；
- 条件数不超限；
- 法向与剪切耦合满足正交材料卡要求；
- 相图在相对面周期匹配；
- 实际纤维体积分数与目标误差不超过 0.03。

`pilot_training_label_ready=true` 只表示可用于方法试验。由于没有网格收敛与实验验证，所有样本仍为：

```text
production_training_label_ready=false
```

## 5. 如何避免标签泄漏

本流程没有自动收集“所有数值列”作为输入，而是使用两个固定特征视图：

```text
engineering_tabular:
  actual_vf
  fiber_count
  fiber_radius_normalized

two_point_pca:
  phase_map -> 2PC -> fold-local StandardScaler/PCA
```

下列字段永远不能作为输入：

- `E1/E2/E3/G12/G13/G23/nu12/nu13/nu23`；
- `abaqus_homogenized_*`；
- 应力、位移、反力等响应；
- 质量门的刚度对称误差等由标签计算得到的字段。

外部样本 RVE 真值也不参与模型选择或材料卡正定投影。九常数预测若不是正定材料，只能用训练集统计量做可行性回退，不能偷看外部真值。

## 6. 本轮真实结果

本地验收运行：

```text
12 个 RVE
72 个 Abaqus/Standard 工况
12/12 通过先导质量门
0 个求解失败
0 个质量门拒绝
```

可公开审计的 CSV、JSON、特征和图见
[先导研究证据包](../evidence/pathan_rve_pilot_20260724/README_CN.md)。

核心论文对齐目标：

| 目标 | LOOCV 选中模型 | 特征 | 训练 LOOCV MAPE | 未见 16 纤维 MAPE |
|---|---|---|---:|---:|
| `E2` | Ridge | 2PC + PCA | 3.35% | 4.40% |
| `E3` | Ridge | 2PC + PCA | 3.35% | 4.40% |
| `G23` | Ridge | 2PC + PCA | 4.91% | 2.77% |

这些误差与论文报告的约 5% 处于相似数量级，但二者证据强度完全不同。当前结果可能主要反映规则阵列的平滑体积分数关系，不能证明模型已经学会一般随机复合材料微结构。

## 7. 未见样本与材料卡

选择外部样本：

```text
sample_id = rve_11_n16_vf33
target Vf = 0.33
actual Vf = 0.320988
fiber_count = 16
```

训练集只包含 4 和 9 根纤维。冻结模型后，九个常数的单样本误差为：

| 常数 | 相对误差 |
|---|---:|
| `E1` | +12.24% |
| `E2/E3` | -8.92% |
| `nu12/nu13` | -1.26% |
| `nu23` | +5.15% |
| `G12/G13` | -5.07% |
| `G23` | +5.11% |

预测材料卡不需要与训练均值混合即可通过正定检查。这只能说明九常数组合在数值上可被 Abaqus 接受，不表示其已经通过实验验证。

## 8. 三维带孔板传播验证

代理材料卡与该外部 RVE 的真值材料卡分别进入相同的三维带孔板。左端面三向固定，右端施加 `0.36 mm` 轴向位移；反力只在右端加载面求和。

| 指标 | 代理材料卡 | RVE 真值材料卡 | 相对误差 |
|---|---:|---:|---:|
| 孔区最大 Mises / MPa | 138.157 | 118.333 | +16.75% |
| 最大轴向位移 / mm | 0.360000 | 0.360000 | 0.00% |
| 最大总位移 / mm | 0.360260 | 0.360276 | -0.004% |
| 右端反力幅值 / N | 2947.672 | 2636.169 | +11.82% |

位移受位移边界直接控制，因此不能用“轴向位移误差为零”证明材料代理准确。更有意义的是反力和孔区应力：材料常数约 1% 到 12% 的误差，在孔区最大应力上放大到约 16.75%。

## 9. 如何运行

新建并完整运行：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_rve_pilot
```

指定输出目录：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_rve_pilot `
  --output-dir workspace\rve_pilots
```

断点续跑：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_rve_pilot `
  --resume workspace\rve_pilots\<pilot_dir>
```

只重跑两套带孔板，不重算 RVE、不重训：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_rve_pilot `
  --resume workspace\rve_pilots\<pilot_dir> `
  --plate-only
```

## 10. 主要输出

```text
pilot_plan.json                    断点续跑状态
samples.csv                        12 个样本计划与求解状态
pilot_dataset.csv                  质量门控有限元标签
two_point_features.npz             二点相关函数特征
model_metrics.json/csv             所有模型和协议指标
model_predictions.csv              每个样本的 OOF/外部预测
selected_models.pkl                冻结模型，仅本地使用
unseen_material_prediction.json    未见样本九常数与误差
plate_validation_summary.json      两套带孔板 ODB 对照
pathan_method_comparison_cn.md      自动生成研究报告
```

大型 ODB、CAE 和模型二进制不会提交到 Git。公开发布时只保留可审计的小型 CSV/JSON、图、方法说明和生成代码。

## 11. 面试时怎么说

可以这样表述：

> 我实现了一个复合材料 FE-ML 小样本闭环。Abaqus 端用严格周期位移方程运行六个宏观应变工况，以 IVOL 体积平均重构 6×6 刚度，并设置对称性、正定性、耦合和周期相图质量门。机器学习端从相图计算二点相关函数，在每个 LOOCV 折内做 PCA，对比 Ridge、RF、GBR、MLP 和均值基线；模型只用 4/9 根纤维样本训练，再用未见 16 根纤维规则阵列外部测试。最后预测完整九常数材料卡并映射到三维带孔板，与 RVE 真值材料卡比较应力和反力。当前 12 个样本证明的是软件与方法闭环，不冒充论文复现或工业精度。

## 12. 下一步才是科学复现

1. 生成二维随机且几何周期的 SVE，而不是只使用规则阵列。
2. 采用 Pathan 论文的基体理想弹塑性与 120 MPa 屈服强度。
3. 提取 `E22/E33/G23` 和 0.2% 塑性应变偏移屈服强度。
4. 扩展到至少数百个独立随机实现，并绘制学习曲线。
5. 执行 RVE 网格和尺寸收敛。
6. 用公开实验或自有试验做独立验证。
7. 针对碳纤维使用横观各向同性组分材料，不再用各向同性高模量近似。
