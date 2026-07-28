# CFRP 嵌套模型选择 API

模块：`material_ai_workbench.experimental_nested_models`

## 训练入口

```python
from material_ai_workbench.experimental_nested_models import (
    train_cfrp_nested_models,
)

run = train_cfrp_nested_models(
    "workspace/datasets/alsheghri_2025_cfrp_experiment/v1",
    targets=("flexural_strength_mpa",),
    families=("mean", "ridge", "svr", "mlp"),
    search_profile="standard",
    random_state=42,
    interval_coverage=0.90,
    rf_estimators=100,
    mlp_max_iter=1500,
)

print(run.run_dir)
print(run.summary["targets"]["flexural_strength_mpa"])
```

## 参数

| 参数 | 含义 |
|---|---|
| `dataset_dir` | 受控 CFRP 数据版本根目录 |
| `output_root` | 输出根目录；默认 `workspace/experiments/cfrp_nested_models` |
| `targets` | `TARGET_COLUMNS` 子集；省略时训练四个目标 |
| `families` | `mean`、`ridge`、`random_forest`、`svr`、`mlp` 的子集 |
| `search_profile` | `smoke` 或 `standard`；前者只用于快速闭环检查 |
| `random_state` | Random Forest 和 MLP 的确定性随机种子 |
| `interval_coverage` | 分组残差预测区间名义覆盖率，范围 `[0.5, 1.0)` |
| `rf_estimators` | 每个随机森林候选的树数量，至少 10 |
| `mlp_max_iter` | 每个 MLP 候选的最大迭代数，至少 100 |

## 返回对象

`NestedModelRun` 包含：

| 属性 | 说明 |
|---|---|
| `run_dir` | 原子落盘后的实验目录 |
| `manifest_json` | 输入哈希、配置、运行库、评价规则和产物哈希 |
| `summary_json` | 按目标组织的最优模型与 MLP 对比 |
| `comparison_csv` | 模型族级 outer OOF 指标和排名 |
| `fold_metrics_csv` | 外层材料留出折级指标和选中候选 |
| `predictions_csv` | 逐样本 outer OOF 预测、区间和选参来源 |
| `inner_search_csv` | 每个外层折及全数据阶段的全部候选成绩 |
| `report_md` | 自动生成的中文报告 |
| `figure_paths` | 每目标预测图和模型比较图 |
| `model_paths` | 全数据内层选参后重训的本地模型 |
| `summary` | 已解析的摘要字典 |

## 候选空间

```python
from material_ai_workbench.experimental_nested_models import build_search_spaces

spaces = build_search_spaces(
    "standard",
    rf_estimators=100,
    mlp_max_iter=1500,
)
for candidate in spaces["mlp"]:
    print(candidate.candidate_id, candidate.params)
```

`HyperparameterCandidate` 的 `candidate_id` 在同一配置下稳定，可在 `inner_search.csv`、`fold_metrics.csv`、`predictions.csv` 和模型卡之间追踪。

## 外层与内层契约

- 外层：`leave_one_material_type_out`。
- 内层：只在当前外层训练行上再次 `leave_one_material_type_out`。
- 选参指标：所有内层 OOF 样本汇总后的 MAE。
- 汇报指标：只来自外层 OOF 预测。
- 区间校准：只使用选中候选在外层训练材料中的内层 OOF 绝对残差。
- 全数据模型：只用于后续推理，不参与模型排名。

`run_manifest.json` 中的 `evaluation.outer_test_used_for_selection` 必须为 `false`。

## `inner_search.csv` 关键字段

| 字段 | 含义 |
|---|---|
| `scope` | `outer_fold` 或 `full_data` |
| `outer_fold_id` | 外层折 ID；全数据阶段为固定标识 |
| `candidate_id` / `params_json` | 候选 ID 与完整参数 |
| `inner_sample_count` / `inner_group_count` | 内层 OOF 样本数与材料组数 |
| `inner_mae` / `inner_rmse` / `inner_r2` | 候选内层 OOF 指标 |
| `rank_by_inner_mae` / `selected` | 当前作用域内的排名与选择结果 |
| `fit_warning_count` | 该候选所有内层拟合捕获的收敛警告数 |

`model_comparison.csv` 还汇总 `selected_inner_fit_warning_count`、`outer_fit_warning_count`、`full_data_inner_fit_warning_count` 和 `full_data_fit_warning_count`。任何非零值都应进入部署门禁，而不是只看 MAE 排名。

## `predictions.csv` 关键字段

| 字段 | 含义 |
|---|---|
| `fold_id` / `test_group` | 当前样本的外层留出折和材料类型 |
| `truth` / `prediction` / `residual` | 实测值、outer OOF 预测和残差 |
| `selected_candidate_id` / `selected_params_json` | 仅由当前外层训练材料选中的参数 |
| `inner_selection_mae` | 该候选在当前内层 OOF 上的 MAE |
| `prediction_lower` / `prediction_upper` | 不含外层测试真实值的残差区间 |
| `calibration_sample_count` | 区间校准所用内层 OOF 残差数量 |

## 模型文件

模型是 pickle 字典，包含估计器、特征顺序、目标、区间宽度、选中参数和训练数据哈希。只加载自己生成或已校验来源的 pickle：

```python
import pickle
import numpy as np

with open(model_path, "rb") as handle:
    bundle = pickle.load(handle)

x = np.array([[0.01, 0.08, 120.0, 30.0]])
prediction = bundle["estimator"].predict(x)
lower = prediction - bundle["prediction_interval_half_width"]
upper = prediction + bundle["prediction_interval_half_width"]
```

输入列顺序必须与 `bundle["feature_columns"]` 一致。部署前应再次核对模型卡中的 `pickle_sha256`。

## CLI

```powershell
materialai-cfrp-nested-models `
  --dataset-dir workspace/datasets/alsheghri_2025_cfrp_experiment/v1 `
  --target flexural_strength_mpa `
  --family ridge `
  --family mlp `
  --search-profile standard
```

可重复使用 `--target` 和 `--family`。成功时输出 JSON、退出码为 `0`，状态固定为 `completed_with_warnings`，用于提醒小样本和单位限制。输入、哈希、参数或训练错误写入标准错误 JSON，并返回退出码 `2`。

## 稳定性边界

公开 API：

- `train_cfrp_nested_models`
- `NestedModelRun`
- `HyperparameterCandidate`
- `build_search_spaces`
- `DEFAULT_FAMILIES`
- `SEARCH_PROFILES`

以下划线开头的候选选择、估计器构造、绘图和报告函数属于内部实现。模型输出不能直接解释为设计允许值、认证结论或神经网络本构。
