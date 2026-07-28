# MaterialAI Workbench 中文文档

MaterialAI Workbench 是面向材料与仿真工程师的本地工作台。它由两层组成：

1. `pyLabFEA`：材料模型、轻量有限元、等效应力、机器学习屈服函数与均匀化教学内核。
2. `material_ai_workbench`：Windows 客户端、Abaqus 工作流、案例库、数据导入、后处理和代理模型。

v0.4.0 已形成一条可审计的复合材料研究闭环：公开周期 RVE 基准、
随机 SVE 六工况 Abaqus 标签、按设计组隔离的代理模型，以及未见材料卡在
三维带孔板中的结构响应传播。参见
[项目学透与面试讲解指南](PROJECT_MASTERY_AND_INTERVIEW_CN.md)。

![MaterialAI Workbench 客户端](assets/materialai-workbench-app.png)

![v0.4.0 复合材料代理模型验证总览](assets/materialai-rve-validation.png)

## 按使用目的进入

### 直接使用客户端

- [v0.4.0 发布说明](RELEASE_NOTES_V040_CN.md)
- [Windows 客户端使用与排错](DESKTOP_CLIENT_CN.md)
- [功能边界与验收说明](CAPABILITY_BOUNDARIES_CN.md)
- [Abaqus MCP 使用指南](ABAQUS_MCP_WORKBENCH_CN.md)
- [案例库使用指南](CASE_LIBRARY_USER_GUIDE_CN.md)
- [v0.4 案例智能与批量仿真](V04_CASE_INTELLIGENCE_CN.md)
- [RVE 代理模型研究工作台](RVE_RESEARCH_WORKBENCH_CN.md)
- [项目学透与面试讲解指南](PROJECT_MASTERY_AND_INTERVIEW_CN.md)

### 理解材料与仿真流程

- [产品与复合材料闭环](PRODUCT_COMPOSITE_ML_WORKBENCH_CN.md)
- [技术架构](TECHNICAL_ARCHITECTURE_CN.md)
- [最小闭环案例](MINIMUM_CLOSED_LOOP_CASE_CN.md)
- [pyLabFEA 学习总览](PYLABFEA_NOTEBOOK_STUDY_GUIDE_CN.md)

### 学源码和 API

- [教学入口](learning/README_CN.md)
- [复合材料代理模型：从会用到学透](learning/COMPOSITE_SURROGATE_MASTERY_CN.md)
- [Abaqus RVE 周期均匀化与机器学习标签](learning/RVE_HOMOGENIZATION_CN.md)
- [Pathan 2019 方法对照：12 个真实 RVE 到代理材料卡](learning/PATHAN_RVE_ML_PILOT_CN.md)
- [随机周期 SVE：从几何到机器学习特征](learning/PERIODIC_SVE_GENERATOR_CN.md)
- [随机周期 SVE：从显式 Abaqus 网格到机器学习标签](learning/PERIODIC_SVE_ABAQUS_LABELS_CN.md)
- [随机周期 SVE：四级 Abaqus 网格收敛](learning/PERIODIC_SVE_MESH_CONVERGENCE_CN.md)
- [随机周期 SVE：多种子统计收敛](learning/PERIODIC_SVE_STATISTICAL_CONVERGENCE_CN.md)
- [RVE 外部文献验证：从论文表格到可审计质量门](learning/RVE_EXTERNAL_VALIDATION_CN.md)
- [SVE 参数空间代理模型：真实 FE 标签与无泄漏验证](learning/SVE_PARAMETER_SURROGATE_CN.md)
- [未见 SVE 材料卡到三维带孔板：结构传播闭环](learning/SVE_PLATE_PROPAGATION_CN.md)
- [复合材料机器学习：任务定义与可信验证](learning/COMPOSITE_ML_VALIDATION_CN.md)
- [pyLabFEA Notebook 与源码精读](learning/PYLABFEA_NOTEBOOK_SOURCE_WALKTHROUGH_CN.md)
- [从 pyLabFEA 到有限元深度学习](learning/PYLABFEA_TO_FE_DEEP_LEARNING_TUTORIAL_CN.md)
- [API 入口](api/README_CN.md)
- [源码开发与 Windows 打包](DEVELOPMENT_CN.md)

### 当前真实运行证据

- [RVE 外部文献基准](evidence/rve_external_validation_20260727.md)
- [14 个 SVE、84 个 Abaqus Job 的参数代理研究](evidence/sve_parameter_surrogate_20260727.md)
- [4 个三维带孔板 Job 的材料卡传播验证](evidence/sve_plate_propagation_20260728.md)

## 文档原则

- 区分已实现代码、需要本机 Abaqus 验证的功能和研究路线。
- 不把生成脚本写成真实求解结果。
- 不把小样本模型指标写成工业泛化精度。
- 教学文档保留 pyLabFEA notebook 和底层代码解释，用户文档只说明可直接操作的流程。

本地预览：

```powershell
conda run -n pylabfea mkdocs serve
```
