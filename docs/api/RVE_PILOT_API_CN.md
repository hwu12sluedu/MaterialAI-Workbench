# RVE 机器学习先导流程 API

## 1. 核心对象

```python
from material_ai_workbench.rve_pilot import (
    RVEPilotConfig,
    RVEPilotRun,
    analyze_rve_elastic_pilot,
    build_rve_pilot_dataset,
    create_rve_elastic_pilot_plan,
    rerun_rve_pilot_plate_validation,
    run_rve_elastic_pilot_plan,
    run_pathan_elastic_pilot,
)
```

`RVEPilotConfig` 的默认值对应 12 样本 Pathan 方法对照先导研究：

```python
config = RVEPilotConfig(
    training_fiber_counts=(4, 9),
    training_volume_fractions=(0.15, 0.30, 0.45, 0.60),
    external_fiber_count=16,
    external_volume_fractions=(0.08, 0.18, 0.33, 0.50),
    fiber_e_mpa=30_000.0,
    fiber_nu=0.20,
    matrix_e_mpa=3_000.0,
    matrix_nu=0.30,
    micro_nx=2,
    micro_ny=18,
    micro_nz=18,
)
```

## 2. 创建计划

```python
created = create_rve_elastic_pilot_plan(config)
print(created.run_dir)
print(created.plan_path)
```

该函数不提交 Abaqus，只创建：

```text
pilot_plan.json
samples.csv
runs/
two_point_features/
```

`pilot_plan.json` 是断点续跑的唯一状态源。样本状态包括：

| 状态 | 含义 |
|---|---|
| `pending` | 尚未处理 |
| `completed` | 求解完成且通过先导质量门 |
| `quality_rejected` | 求解完成但不能进入训练集 |
| `failed` | 生成、求解或后处理发生异常 |

## 3. 运行或续跑

```python
result = run_rve_elastic_pilot_plan(
    created.run_dir,
    max_samples=None,
    analyze=True,
    run_plate_validation=True,
)
```

调试时可限制本次处理数量：

```python
run_rve_elastic_pilot_plan(
    created.run_dir,
    max_samples=1,
    analyze=False,
)
```

再次调用同一目录时，`completed` 和 `quality_rejected` 样本不会重复提交。

## 4. 一条函数完整运行

```python
result = run_pathan_elastic_pilot(
    RVEPilotConfig(output_dir=Path("workspace/rve_pilots"))
)
```

该调用会依次执行：

1. 创建计划；
2. 运行 12 个 RVE 的 72 个 Abaqus 工况；
3. 构建质量门控数据集；
4. 训练并评估五类模型；
5. 冻结每个目标的 LOOCV 最优模型；
6. 预测未见 16 纤维样本；
7. 运行代理材料卡与 RVE 真值材料卡的两套带孔板。

## 5. 单独重建数据集

```python
rows = build_rve_pilot_dataset(created.run_dir)
```

该函数从每个样本的 `manifest.json`、`rve_training_quality.json`、`fiber_layout.json` 和 `phase_map.csv` 重建：

- `pilot_dataset.csv`；
- 每个样本的 `.npy` 二点相关特征；
- 汇总的 `two_point_features.npz`。

未通过 `pilot_training_label_ready` 的样本会保留审计信息，但九个工程常数字段为空，不会成为训练标签。

## 6. 单独训练与分析

```python
result = analyze_rve_elastic_pilot(
    created.run_dir,
    run_plate_validation=False,
)
```

模型集合：

```text
mean
ridge
random_forest
gradient_boosting
mlp
```

特征视图：

```text
engineering_tabular
two_point_pca
```

模型选择只使用训练组 LOOCV RMSE。外部 16 纤维样本不参与 PCA、调参、选模或材料卡可行性投影。

## 7. 只重跑带孔板

```python
result = rerun_rve_pilot_plate_validation(
    "workspace/rve_pilots/<pilot_dir>"
)
```

该函数读取已冻结的：

```text
unseen_material_prediction.json
model_metrics.json
pilot_dataset.csv
```

然后创建新的版本目录：

```text
plate_validation/
plate_validation_v2/
plate_validation_v3/
```

旧 ODB 与失败证据不会被覆盖。

## 8. `RVEPilotRun`

```python
result.run_dir
result.plan_path
result.dataset_path
result.metrics_path
result.predictions_path
result.report_path
result.result
```

`result.result["status"]` 的正常终态为 `completed`。若只处理部分样本且未分析，状态为 `samples_processed`。

## 9. CLI

完整运行：

```powershell
materialai-rve-pilot --output-dir workspace\rve_pilots
```

断点续跑：

```powershell
materialai-rve-pilot --resume workspace\rve_pilots\<pilot_dir>
```

只重跑带孔板：

```powershell
materialai-rve-pilot `
  --resume workspace\rve_pilots\<pilot_dir> `
  --plate-only
```

跳过宏观板验证：

```powershell
materialai-rve-pilot --skip-plate
```

## 10. 不能误解的边界

- `completed` 不等于实验验证完成；
- `pilot_training_label_ready` 不等于生产标签；
- 外部 16 纤维测试仍属于规则阵列同类问题；
- 九常数正定只表示 Abaqus 材料卡数值可用；
- 位移控制模型的施加位移不能作为预测精度指标；
- 应优先解释右端反力和孔区应力误差；
- 碳纤维应用需要横观各向同性纤维参数和独立实验校准。
