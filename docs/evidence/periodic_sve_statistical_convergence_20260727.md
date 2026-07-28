# 随机周期 SVE 多种子统计收敛证据

## 结论

2026-07-27 完成 6 个随机周期 SVE 的真实 Abaqus 六工况均匀化研究。
模板种子复用已通过网格收敛的 48 网格标签，其余 5 个随机结构新增完成
30 个 Abaqus Job。全部新运行均生成 `.odb` 和 `.sta` 文件。

研究结果：

```text
status = converged
statistical_convergence_verified = true
sample_count = 6
```

## 固定协议

- 模板 SVE：
  `workspace/periodic_sves/20260727_093256_daily_validation_20260727`
- 网格收敛证据：
  `convergence_studies/20260727_120910_mesh_convergence/mesh_convergence_result.json`
- 目标纤维体积分数：`0.30`
- 周期圆纤维数：`12`
- 纤维：`E=230000 MPa, nu=0.20`
- 基体：`E=3500 MPa, nu=0.35`
- 网格：`48 x 48 x 2`
- 宏观应变：`0.001`
- 随机种子：`20260727` 至 `20260732`

## 真实求解计数

| 内容 | 数量 |
|---|---:|
| 统计样本 | 6 |
| 每个样本的 PBC 工况 | 6 |
| 研究覆盖的 Job 等价数 | 36 |
| 复用的历史 Job | 6 |
| 本阶段新增 Job | 30 |
| 新增 ODB | 30 |
| 新增 STA | 30 |

## 统计结果

| 量 | 均值 | CV (%) | 95% CI 半宽 | 相对半宽 (%) |
|---|---:|---:|---:|---:|
| E1 | 71545.15097 | 0.62752 | 471.22795 | 0.65864 |
| E2 | 7262.49787 | 4.51319 | 344.02980 | 4.73707 |
| E3 | 7079.81285 | 2.78675 | 207.08362 | 2.92499 |
| G12 | 2702.13996 | 7.21707 | 204.68933 | 7.57508 |
| G13 | 2562.66795 | 3.29330 | 88.58298 | 3.45667 |
| G23 | 2391.66631 | 3.60050 | 90.38357 | 3.77910 |
| nu12 | 0.290366 | 1.06514 | 0.003246 | 1.11798 |
| nu13 | 0.294863 | 0.86405 | 0.002674 | 0.90691 |
| nu23 | 0.468038 | 2.09760 | 0.010305 | 2.20165 |
| solver Vf | 0.300275 | 0.65551 | 0.002066 | 0.68803 |

## 质量门

| 质量门 | 结果 |
|---|---|
| 全部计划样本具有有效 Abaqus 标签 | 通过 |
| 全部样本使用已验证网格协议 | 通过 |
| 样本数不少于 5 | 通过 |
| 六个模量相对 95% CI 半宽不超过 10% | 通过 |
| 三个泊松比绝对 95% CI 半宽不超过 0.02 | 通过 |
| 求解器 Vf 绝对 95% CI 半宽不超过 0.01 | 通过 |

最大模量相对半宽为 `G12 = 7.57508%`；最大泊松比绝对半宽为
`nu23 = 0.010305`；Vf 绝对半宽为 `0.002066`。

## 标签状态

6 条机器学习标签均写入：

```text
pilot_training_label_ready = true
mesh_convergence_verified = true
statistical_convergence_verified = true
external_validation_available = false
production_training_label_ready = false
```

模板标签的网格证据范围为 `sample_specific`；其余 5 条标签明确记录为
`representative_protocol`，没有伪装成每个随机结构都单独做过四级网格研究。

## 产物

研究目录：

```text
workspace/periodic_sves/20260727_093256_daily_validation_20260727/
  statistical_studies/20260727_155517_sve_statistics/
```

关键文件：

- `sve_statistical_plan.json`
- `sve_statistical_result.json`
- `sve_statistical_samples.csv`
- `sve_statistical_summary.csv`
- `sve_training_dataset.csv`
- `sve_statistical_convergence.png`
- `sve_statistical_report_cn.md`

## 证据边界

本证据支持当前随机生成器、材料参数、体积分数和网格协议下，
线弹性均匀化均值的统计稳定性。它不验证实验准确度，不覆盖界面损伤、
非线性基体、铺层、编织、短纤维、孔隙或强度失效。
