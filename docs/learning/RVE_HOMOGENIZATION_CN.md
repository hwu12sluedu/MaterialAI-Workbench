# Abaqus RVE 周期均匀化与机器学习标签

本章回答一个核心问题：

> 如何把六个 Abaqus 微观 RVE 工况，变成可用于材料卡和机器学习的可信弹性标签？

这里的“可信”有严格边界。单次求解可以证明方程和数据链正确，但不能自动证明网格收敛、材料参数真实或实验预测准确。

## 1. 为什么不能直接把 `S11 / E11` 当作 `E1`

各向异性线弹性关系写成：

```text
sigma = C epsilon
```

Voigt 顺序固定为：

```text
sigma   = [S11, S22, S33, S12, S13, S23]
epsilon = [E11, E22, E33, G12, G13, G23]
```

Abaqus 报告的剪应变是工程剪应变 `G12/G13/G23`，不需要再次乘 2。参见 [Abaqus conventions](https://docs.software.vt.edu/abaqusv2025/English/SIMACAEMODRefMap/simamod-c-conventions.htm)。

旧式写法只读取每个工况的一个应力分量：

```python
E1_wrong = average_S11 / applied_E11
```

它有两个问题：

1. 实际工况可能同时产生泊松收缩或耦合应变，不能假设应变列只有一个非零分量。
2. 即使获得了 `C11`，通常也有 `C11 != E1`；工程常数必须先由刚度矩阵求柔度矩阵。

本项目现在对六个工况同时提取完整平均应力和应变：

```text
Sigma   = [sigma_EXX, sigma_EYY, ..., sigma_GYZ]
Epsilon = [eps_EXX,   eps_EYY,   ..., eps_GYZ]
C_raw   = Sigma inverse(Epsilon)
C_sym   = 0.5 (C_raw + transpose(C_raw))
S       = inverse(C_sym)
```

工程常数为：

```text
E1   = 1 / S11
E2   = 1 / S22
E3   = 1 / S33
nu12 = -S21 / S11
nu13 = -S31 / S11
nu23 = -S32 / S22
G12  = 1 / S44
G13  = 1 / S55
G23  = 1 / S66
```

## 2. 严格周期位移方程

当前生成器使用三个参考节点：

```text
REF_X：X 正负面位移跳量
REF_Y：Y 正负面位移跳量
REF_Z：Z 正负面位移跳量
```

每一对对应节点满足：

```text
u_plus - u_minus - u_reference = 0
```

面、边、角点采用无重复的配对树：

1. X 面配对全部 `j, k`；
2. Y 面只配对 `i < nx`；
3. Z 面只配对 `i < nx, j < ny`。

这样可以覆盖全部周期节点，同时避免在边和角点重复添加线性相关方程。

法向工况只给相应参考节点施加位移跳量。剪切工况采用对称小应变：

```text
G12:
  REF_X.U2 = 0.5 * G12 * Lx
  REF_Y.U1 = 0.5 * G12 * Ly
```

`G13` 和 `G23` 同理。

## 3. 体积平均

新生成的 INP 请求：

```text
*Element Output, directions=YES
S, E, IVOL
```

应力和应变按积分点体积加权：

```text
average(q) = sum(q_i * IVOL_i) / sum(IVOL_i)
```

`IVOL` 是 Abaqus/Standard 的积分点体积输出，参见 [Element integration point variables](https://docs.software.vt.edu/abaqusv2024/English/SIMACAEOUTRefMap/simaout-c-std-elementintegrationpointvariables.htm)。

旧 ODB 没有 `IVOL` 时，程序会使用等权平均并写入：

```text
averaging_method = equal_weight_fallback
```

该回退只适合等尺寸、等积分点的旧体素网格，不能无提示地用于一般非均匀网格。

## 4. 数值质量门

`assemble_homogenized_stiffness()` 会检查：

| 门禁 | 含义 |
|---|---|
| 六个独立工况 | 应变矩阵可逆且条件数合理 |
| 有限值 | 应力、应变和刚度没有 NaN/Inf |
| 互易对称 | `norm(C-C.T)/norm(C)` 不超过阈值 |
| 正定 | 对称刚度矩阵全部特征值为正 |
| 条件数 | 刚度矩阵不是数值病态 |
| 正交映射 | 法向与剪切耦合足够小 |

只有全部通过，`material_card_ready=true`，结果才会覆盖 Abaqus `ENGINEERING CONSTANTS` 材料卡。

有明显法向-剪切耦合的随机取向 RVE 不一定“算错了”，但它不能被九个正交工程常数完整表达。此时应保留完整各向异性刚度，或转换到材料主轴后再判断。

## 5. 微结构质量门

求解器通过不等于材料证据充分。程序另行检查：

1. 体素纤维体积分数是否接近目标值；
2. 对置体素层的相分布是否匹配；
3. 纤维直径跨越多少个单元；
4. 界面层是否至少有一个单元厚；
5. 是否完成网格收敛；
6. 是否有论文或实验验证。

证据分级：

| 状态 | 能说明什么 |
|---|---|
| `generated_only` | 只生成了模型和脚本 |
| `quality_gate_failed` | 已求解，但数值或微结构门禁未通过 |
| `solver_verified_pilot` | 可用于流程验证和试验性机器学习标签 |
| `production_training_label_ready` | 还需网格收敛和外部验证；单次运行不会自动达到 |

## 6. 已完成的两级验收

### 均质立方体

所有相均设为：

```text
E = 70000 MPa
nu = 0.30
G = 26923.0769 MPa
```

六个真实 Abaqus Job 回算结果：

```text
E1/E2/E3 = 69999.99 MPa
nu12/nu13/nu23 = 0.300000014
G12/G13/G23 = 26923.075 MPa
对称误差 = 5.3e-25
```

这证明周期方程、剪切约定、ODB 提取和矩阵换算链一致。

### 对齐 UD 三相 CFRP 试验算例

`2 x 8 x 8` 体素的快速验收结果：

```text
E1  = 136608.62 MPa
E2  = E3 = 52324.29 MPa
G12 = G13 = 18384.11 MPa
G23 = 10028.24 MPa
对称误差 = 1.15e-8
法向-剪切耦合 = 3.0e-18
```

该结果通过数值门禁，但只标记为 `solver_verified_pilot`。界面相比例偏高、纤维直径不足四个单元、界面厚度不足一个单元，也没有网格收敛和实验验证，因此不能称为真实 CFRP 工程常数。

## 7. 与机器学习的连接

每个合格 RVE 样本包括：

```text
输入：
  phase_map
  fiber/matrix/interphase properties
  volume fraction
  orientation tensor
  geometry and resolution

标签：
  full 6x6 stiffness
  E1/E2/E3
  nu12/nu13/nu23
  G12/G13/G23
  quality metrics
```

训练时必须先筛选：

```python
row["rve_pilot_training_label_ready"] is True
```

正式发表或工程预测还应要求网格收敛和独立验证，不能把所有成功生成的 ODB 都直接当作真值。

## 8. 复习问题

1. 为什么 `C11` 通常不等于 `E1`？
2. 为什么必须提取六个应力和六个应变分量？
3. 为什么随机取向 RVE 可能无法写成九个正交工程常数？
4. `IVOL` 体积加权解决了什么问题？
5. 数值门禁通过后，为什么还需要网格收敛和实验验证？
