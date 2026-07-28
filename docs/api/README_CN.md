# API 使用文档入口

API 文档分两层：

1. 自动清单：列出 `src/pylabfea` 和 `material_ai_workbench` 的公开函数、类和方法。
2. 使用指南：按业务流程说明应该调用哪些 API。

v0.4 案例包、可解释检索、历史案例约束和带孔板批量接口见
[案例智能 API](CASE_INTELLIGENCE_API_CN.md)。

CFRP 公开实验数据的下载校验、标准化、质量报告与分组折见
[CFRP 实验数据 API](EXPERIMENTAL_DATASET_API_CN.md)。

固定材料类型留一训练、逐样本 OOF 预测、模型卡和分组残差区间见
[CFRP 分组基线 API](EXPERIMENTAL_BASELINE_API_CN.md)。

整类材料留出、逐行 LOOCV、完全去重敏感性和重复泄漏标记见
[CFRP 验证协议审计 API](EXPERIMENTAL_VALIDATION_API_CN.md)。

外层按材料留出、内层按材料调参、MLP 对比和完整选参证据见
[CFRP 嵌套模型选择 API](EXPERIMENTAL_NESTED_MODELS_API_CN.md)。

六工况 RVE 刚度重建、工程常数换算、质量门禁和已有运行证据刷新见
[RVE 均匀化 API](RVE_HOMOGENIZATION_API_CN.md)。

12 样本质量门控批量、二点相关特征、LOOCV/外部测试、断点续跑和双带孔板验证见
[RVE 机器学习先导 API](RVE_PILOT_API_CN.md)。

桌面端研究发现、统一快照、后台互斥执行、掉线恢复和证据 ZIP 见
[RVE 研究任务服务 API](RVE_STUDY_SERVICE_API_CN.md)。

随机周期纤维放置、最小镜像距离、相图和二点相关特征见
[随机周期 SVE API](PERIODIC_SVE_API_CN.md)。

随机周期 SVE 的显式 Abaqus 网格、六工况后台求解与标签分级见
[随机周期 SVE Abaqus API](PERIODIC_SVE_ABAQUS_API_CN.md)。

随机 SVE 的多分辨率续跑、收敛判据和标签证据回写见
[随机周期 SVE 收敛 API](PERIODIC_SVE_CONVERGENCE_API_CN.md)。

多随机种子生成、Abaqus 续跑、Student t 置信区间和统计标签升级见
[随机周期 SVE 统计 API](PERIODIC_SVE_STATISTICS_API_CN.md)。

公开论文基准、六工况数值比较、后台任务和证据提升见
[RVE 外部文献验证 API](RVE_EXTERNAL_VALIDATION_API_CN.md)。

参数空间 DOE、真实 Abaqus 标签、分组模型选择和未见参数验证见
[SVE 参数空间代理模型 API](SVE_PARAMETER_SURROGATE_API_CN.md)。

未见参数代理材料卡与 RVE 真值材料卡的三维带孔板传播对照见
[SVE 材料卡结构传播 API](SVE_PLATE_PROPAGATION_API_CN.md)。

## 生成自动 API 清单

```powershell
conda run -n pylabfea python tools/generate_api_inventory.py
```

输出：

```text
docs/api/API_INVENTORY_CN.md
```

每次新增函数、类或模块后都应该重新运行。

## API 学习顺序

1. 先读 `pylabfea.basic`：应力应变基础。
2. 再读 `pylabfea.material`：材料与屈服模型。
3. 再读 `pylabfea.model`：有限元模型。
4. 再读 `pylabfea.training`：训练样本生成。
5. 再读 `material_ai_workbench.pipeline`：产品化材料训练。
6. 再读 `material_ai_workbench.abaqus_bridge`：Abaqus 验证。
7. 再读 `material_ai_workbench.case_library`：案例库。
8. 再读 `material_ai_workbench.dataset_export` 和 `surrogate_model`：数据集与代理模型。
9. 再读 `material_ai_workbench.experimental_datasets`：公开数据来源治理与防泄漏划分。
10. 最后读 `material_ai_workbench.experimental_baselines`：固定折训练、分组评估和模型落盘。
11. 再读 `material_ai_workbench.experimental_validation`：验证协议对照和重复样本敏感性。
12. 最后读 `material_ai_workbench.experimental_nested_models`：严格嵌套选参、MLP 和外层 OOF 比较。
13. 再读 `material_ai_workbench.rve_homogenization`：从 Abaqus 六工况恢复完整弹性张量。
14. 最后读 `material_ai_workbench.rve_pilot`：从质量门控 RVE 数据训练代理并做未见微结构与零件传播验证。
15. 再读 `material_ai_workbench.rve_study_service`：把长时间 RVE 研究接入非阻塞客户端。
16. 最后读 `material_ai_workbench.periodic_sve_abaqus`：把随机周期几何转成真实 Abaqus 训练标签。
17. 再读 `material_ai_workbench.periodic_sve_convergence`：验证网格离散误差并升级标签证据。
18. 再读 `material_ai_workbench.periodic_sve`：从规则阵列升级到随机周期微结构。
19. 再读 `material_ai_workbench.rve_external_validation`：把公开论文变成可执行质量门。
20. 最后读 `material_ai_workbench.sve_parameter_surrogate`：完成参数 DOE、分组验证和未见参数预测。
21. 最后读 `material_ai_workbench.sve_plate_propagation`：把材料代理误差传播到同一三维结构模型。

## API 稳定性约定

| 层级 | 稳定性 | 用法 |
|---|---|---|
| `src/pylabfea` | 上游学习库，尽量不改接口 | 用于学习和底层算法 |
| `material_ai_workbench` 顶层函数 | 当前产品服务层雏形 | 可以被 CLI、Streamlit、未来客户端调用 |
| 下划线开头函数 | 内部实现 | 不作为公开 API |
| 运行目录中的生成脚本 | 临时产物 | 不作为 API |

## 最小 API 调用样例

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_workbench --material j2 --name api_doc_j2 --with-curves
```

Python 中调用：

```python
from material_ai_workbench.pipeline import WorkbenchConfig, run_material_workbench

config = WorkbenchConfig(material_type="j2", name="api_doc_j2")
summary = run_material_workbench(config)
print(summary.run_dir)
```
