# 随机周期 SVE：从几何到机器学习特征

## 1. 为什么规则 RVE 不够

当前 12 样本先导研究使用规则纤维阵列。它适合验证周期边界、刚度重建和 FE-ML 软件链，却不能表示真实复合材料中纤维位置的统计波动。

随机统计体元 SVE 需要同时满足：

1. 纤维中心随机；
2. 任意两根纤维不重叠；
3. 一根纤维跨出右边界后，从左边界连续出现；
4. 跨边界的两根纤维也不能重叠；
5. 相同随机种子能复现相同几何；
6. 能转换为有限元网格和机器学习特征。

## 2. 周期最小镜像距离

在边长为 `L` 的周期单胞中，两个坐标分量的距离不是普通差值，而是：

```text
delta = abs(x1 - x2)
delta_periodic = min(delta, L - delta)
```

二维中心距离为：

```text
d = sqrt(delta_y_periodic^2 + delta_z_periodic^2)
```

若纤维半径为 `r`、最小间隙为 `g`，无重叠条件为：

```text
d >= 2r + g
```

例如两根纤维中心位于 `x=0.02` 和 `x=0.98`，普通距离为 `0.96`，周期距离却只有 `0.04`。只检查主单胞内部距离会漏掉这类跨边界碰撞。

## 3. 当前生成算法

`periodic_sve.py` 使用周期随机顺序吸附：

1. 根据目标 Vf 和纤维数计算统一半径；
2. 在主单胞中随机提出一个中心；
3. 用最小镜像距离检查它与全部已有纤维；
4. 通过则接受，否则重新采样；
5. 达到尝试上限仍无法放置时明确失败。

分析体积分数满足：

```text
Vf = n * pi * r^2 / L^2
```

高体积分数下，简单随机顺序吸附可能效率很低。当前实现把这种情况报告为失败，不会静默允许重叠。后续可加入基于优化或事件驱动压缩的高密度生成器。

## 4. 周期相图

栅格化每个像素时同样使用最小镜像距离，因此位于边界附近的圆会自动在对边连续。输出 `phase_map.csv` 的相编码与现有 RVE 特征链保持一致：

```text
phase_code = 2  -> fiber
phase_code = 0  -> matrix
```

分析 Vf 与栅格 Vf 会有离散化误差。提高 `raster_size` 能减小误差，但不会改变解析几何中心和半径。

## 5. 二点相关函数

二值纤维相 `I(x)` 的周期二点自相关由 FFT 计算：

```python
F = fft2(I)
S2 = ifft2(F * conjugate(F)) / number_of_pixels
```

零位移处：

```text
S2(0) = mean(I^2) = mean(I) = raster Vf
```

该恒等式已作为自动测试。二点相关函数比单独的 Vf 多保留了纤维间距和空间分布信息，后续可在每个交叉验证训练折内部做标准化与 PCA。

## 6. 运行

客户端：

```text
复合材料 RVE
-> FE-ML 研究闭环
-> 阶段 2：随机周期 SVE 生成器
```

命令行：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_periodic_sve `
  --vf 0.30 `
  --fibers 20 `
  --raster 128 `
  --seed 20260726
```

输出：

```text
periodic_sve_layout.json
phase_map.csv
two_point_features.npz
periodic_sve_preview.png
```

## 7. 质量字段

| 字段 | 含义 |
|---|---|
| `centers_in_primary_cell` | 所有解析中心位于主单胞 |
| `minimum_periodic_center_distance` | 考虑跨边界后的最小中心距 |
| `minimum_surface_gap` | 最小中心距减去两倍半径 |
| `no_overlap` | 是否满足无重叠要求 |
| `analytical_vf` | 解析圆面积计算的体积分数 |
| `raster_vf` | 离散相图中的纤维像素比例 |
| `two_point_zero_lag` | 二点相关零位移值，应等于栅格 Vf |
| `abaqus_labels_available` | 当前固定为 `false` |

## 8. 当前边界与下一步

今天完成的是**几何与特征入口**，不是论文复现。下一步按顺序实现：

1. 把二维周期相图转换为 Abaqus 平面应变网格；
2. 加入纤维线弹性和基体理想弹塑性；
3. 运行横向拉伸与剪切工况；
4. 提取 `E22/E33/G23` 和 0.2% 偏移屈服强度；
5. 对网格、SVE 尺寸和随机实现数量做收敛；
6. 批量生成数百个独立实现；
7. 绘制样本量学习曲线并与规则阵列模型比较；
8. 最后用公开实验或自有试验做独立校准。
