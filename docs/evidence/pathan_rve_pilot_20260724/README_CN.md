# Pathan RVE-ML 先导研究公开证据包

该目录是 `2026-07-24` 本地 Abaqus 验收运行的小型、可 Git 审计输出。完整运行包含：

- 12 个三维规则阵列两相 RVE；
- 每个 RVE 六个严格周期边界工况，共 72 个 Abaqus ODB；
- 8 个 4/9 纤维训练样本；
- 4 个训练阶段不可见的 16 纤维外部样本；
- Ridge、Random Forest、Gradient Boosting、MLP 和均值基线；
- 工程白名单与二点相关函数/PCA 两种特征视图；
- 外部 `Vf=0.33` 样本的九常数材料卡；
- 代理材料卡与 RVE 真值材料卡的两套三维带孔板。

## 文件

| 文件 | 用途 |
|---|---|
| [pilot_dataset.csv](pilot_dataset.csv) | 12 个质量门控 RVE 标签与审计字段 |
| [two_point_features.npz](two_point_features.npz) | 从真实相图计算的二点相关函数 |
| [model_metrics.csv](model_metrics.csv) / [JSON](model_metrics.json) | 全部目标、模型、特征和验证协议指标 |
| [model_predictions.csv](model_predictions.csv) | 每个样本的 LOOCV 或外部预测 |
| [unseen_material_prediction.json](unseen_material_prediction.json) | 未见 16 纤维样本九常数预测与真值后验评分 |
| [plate_validation_summary.json](plate_validation_summary.json) | 修复边界条件和反力作用域后的两套带孔板结果 |
| [selected_model_prediction_vs_truth.png](selected_model_prediction_vs_truth.png) | 核心 `E2/E3/G23` 预测图 |
| [pathan_method_comparison_cn.md](pathan_method_comparison_cn.md) | 自动生成的中文研究报告 |

## 未包含

- ODB、CAE、INP、日志等大型或 Abaqus 版本相关文件；
- `selected_models.pkl` 等不宜直接从 Git 反序列化的模型二进制；
- 旧版带孔板后处理失败结果。

完整 ODB 与中间脚本保存在本地忽略目录 `workspace/rve_pilots`。仓库中的代码和配置可以重新生成它们。

## 证据边界

这是 12 个规则阵列线弹性 RVE 的方法先导研究，不是 Pathan 2019 的 1800 样本随机弹塑性 SVE 复现，不是碳纤维复合材料实验验证，也不是生产代理模型精度声明。
