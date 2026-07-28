# RVE 外部文献验证证据记录

## 运行信息

- 日期：2026-07-27
- 研究目录：`workspace/external_validations/20260727_193602_ye_wang_external_validation`
- Abaqus 运行目录：`runs/20260727_193603_published_benchmark`
- 基准：`ye_wang_2017_boron_aluminum_square_vf047`
- 来源：[Ye and Wang, 2017, arXiv:1703.03930](https://arxiv.org/abs/1703.03930)
- 文献位置：Table 1 和 Table 3
- 状态：`validated`

## 输入一致性

| 项目 | 文献 | 本次运行 |
|---|---:|---:|
| 目标纤维体积分数 | 0.47 | 0.47 |
| 求解器栅格体积分数 | 不适用 | 0.46875 |
| 纤维 E / MPa | 379300 | 379300 |
| 纤维 nu | 0.1 | 0.1 |
| 基体 E / MPa | 68300 | 68300 |
| 基体 nu | 0.3 | 0.3 |
| 宏观应变 | 0.0001 | 0.0001 |

## 数值对照

| 指标 | 文献 | Abaqus | 误差 | 门限 | 结果 |
|---|---:|---:|---:|---:|---|
| 纤维方向 E / MPa | 213000 | 214955.392 | 0.918% | 5% | 通过 |
| 横向 E / MPa | 143000 | 144187.249 | 0.830% | 5% | 通过 |
| 纵向 G / MPa | 53800 | 54402.882 | 1.121% | 5% | 通过 |
| 横向 G / MPa | 45400 | 45744.390 | 0.759% | 5% | 通过 |
| 纤维加载 nu | 0.194 | 0.194682 | 0.000682 | 0.03 | 通过 |
| 横向面 nu | 0.256 | 0.253148 | 0.002852 | 0.03 | 通过 |

## 质量门

- `six_quality_gated_abaqus_labels_available=true`
- `benchmark_volume_fraction_reproduced=true`
- `all_reported_moduli_within_tolerance=true`
- `all_reported_poisson_ratios_within_tolerance=true`
- `external_validation_verified=true`

## 证据提升

验证结果已以 `solver_protocol` 范围写入现有六种子统计研究：

```text
workspace/periodic_sves/20260727_093256_daily_validation_20260727/
  statistical_studies/20260727_155517_sve_statistics
```

- 提升标签：6
- 生产训练标签：6

## 结论边界

该结果验证匹配的两相圆柱纤维 PBC 均匀化协议。它不构成当前 CFRP 参数
空间的实验验证，也不覆盖塑性、损伤、界面失效和结构级破坏。
