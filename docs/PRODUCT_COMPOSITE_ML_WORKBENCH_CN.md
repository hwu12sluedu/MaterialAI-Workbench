# MaterialAI Workbench：复合材料微观结构 + 有限元 + 机器学习产品说明

## 1. 产品定位

MaterialAI Workbench 是一个围绕机器学习构建的本地 CAE+AI 工作台。它不是替代 Abaqus，也不是只做一个 pyLabFEA notebook 展示，而是把你的日常仿真案例沉淀为可训练数据，把材料本构、微观结构、Abaqus 验证和代理模型放进同一个闭环。

当前主线：

```text
pyLabFEA 材料学习
-> 复合材料 Fiber / Interface / Matrix 微观 RVE 建模
-> Abaqus 微观/宏观仿真脚本生成
-> ODB/CSV 特征提取
-> 机器学习数据集
-> 代理模型 / 迁移学习 / 自然语言仿真客户端
```

## 2. 为什么必须围绕机器学习

有限元负责产生可信标签，机器学习负责把昂贵仿真经验压缩成可复用能力。

本项目的核心学习任务不是单纯求一个等效模量，而是逐步学习如下映射：

```text
微观相分布 phase_map
+ 纤维/界面/基体材料参数
+ 宏观几何、孔、载荷、边界
+ 历史 Abaqus 案例特征
-> 等效弹性/塑性参数、云图特征、最大 Mises、PEEQ、反力、允许载荷或失效因子
```

因此当前代码会导出：

- `phase_map.csv`：未来 CNN/3D CNN 的结构化输入。
- `micro_rve_voxel.inp`：真实 Fiber/Interface/Matrix 三相体素 RVE。
- `pbc_loadcase_plan.json`：六个微观 RVE 周期边界工况。
- `rve_homogenization_summary.json`：完整刚度、柔度、工程常数和数值质量门。
- `rve_training_quality.json`：微结构周期性、体积分数、分辨率和训练资格。
- `pylabfea_material_summary.json`：pyLabFEA 材料对象摘要。
- `effective_orthotropic_material.inp`：宏观 Abaqus 验证材料卡。
- `build_plate_with_hole.py`：Abaqus 3D 带孔板自动建模脚本。
- `composite_plate_dataset_row.csv`：机器学习表格样本。

## 3. 当前 MVP 已实现

### 3.1 pyLabFEA 结合点

当前流程调用 `pylabfea.Material.elasticity()` 定义三相材料：

- `fiber_phase`
- `interface_phase`
- `matrix_phase`

这一步的意义是让产品从一开始就有清晰的材料对象边界。后续可以继续接入 pyLabFEA 已有的 J2、Hill、Barlat、ML flow rule 和 notebook 教学体系。

### 3.2 复合材料微观 RVE

当前生成的是微观尺度体素模型，不只是等效材料：

- 纤维模式：对齐 UD、带角度长纤维和短切纤维入口。
- 默认基准：全局 X 对齐、Y-Z 平面对称圆形纤维。
- 相定义：`FIBER_PHASE`、`INTERFACE_PHASE`、`MATRIX_PHASE`。
- 单元：`C3D8R` 体素网格。
- 输出：节点位移、反力、单元应力、应变和积分点体积 `IVOL`。

当前 RVE 已生成两类 Abaqus 输入：

- `micro_rve_voxel.inp`：最小单轴拉伸 sanity case。
- `pbc_jobs/micro_rve_pbc_*.inp`：EXX、EYY、EZZ、GXY、GXZ、GYZ 六个严格周期位移方程工况。

当前代码已经覆盖面、边、角节点的无重复周期配对，并从六组完整平均应力/应变恢复 `6 x 6` 刚度矩阵。只有互易对称、正定、条件数和正交耦合门禁通过后，工程常数才会写入宏观材料卡。算法与验收说明见 [Abaqus RVE 周期均匀化](learning/RVE_HOMOGENIZATION_CN.md)。

### 3.3 宏观带孔板验证

宏观模型采用 3D 带孔板拉伸：

- 几何参数：长度、宽度、厚度、孔半径。
- 材料：微观流程得到的工程常数材料卡。
- Abaqus 脚本：自动建模、划分网格、施加位移边界、写入 job。
- 后处理脚本：从 ODB 提取 Mises、位移、反力等摘要。

这个模型对应复合材料资料中“缺口/带孔结构 + 允许载荷空间 + 迁移学习”的路线，是后续最小闭环验证题目。

## 4. 本地运行

在仓库根目录运行：

```powershell
conda run -n pylabfea python -m material_ai_workbench.run_composite_workflow --name demo_composite
```

启动 App：

```powershell
conda run -n pylabfea streamlit run material_ai_workbench/streamlit_app.py --server.port 8501
```

进入 `复合材料RVE` 页面，点击 `生成复合材料闭环案例`。

## 5. 代码模块

| 模块 | 作用 |
|---|---|
| `material_ai_workbench/composite_workflow.py` | 复合材料 RVE、phase map、pyLabFEA 摘要、Abaqus 带孔板脚本、报告生成 |
| `material_ai_workbench/rve_homogenization.py` | 六工况应力-应变矩阵、刚度/柔度、工程常数和物理质量门 |
| `material_ai_workbench/composite_dataset.py` | 复合材料批量样本生成、数据集合并、代理模型训练 |
| `material_ai_workbench/run_composite_workflow.py` | 命令行入口，适合批量生成样本 |
| `material_ai_workbench/run_composite_batch.py` | 复合材料批量计划和代理模型命令行入口 |
| `material_ai_workbench/streamlit_app.py` | 可视化工作台入口 |
| `material_ai_workbench/rve_study_service.py` | RVE 研究发现、状态快照、后台互斥执行与审计证据导出 |
| `material_ai_workbench/periodic_sve.py` | 随机周期纤维几何、跨边界无重叠校验、相图与二点相关特征 |
| `material_ai_workbench/surrogate_model.py` | RandomForest/MLP baseline 代理模型 |
| `material_ai_workbench/case_library.py` | 日常 Abaqus 案例管理 |
| `material_ai_workbench/odb_postprocess.py` | ODB 场变量和帧曲线提取 |
| `src/pylabfea/material.py` | 材料定义、塑性、ML yield function 基础 |

## 6. 文献与资料映射

| 技术线 | 参考 | 对本项目的映射 |
|---|---|---|
| pyLabFEA ML 屈服函数 | Shoghi & Hartmaier, 2022, Frontiers in Materials, DOI `10.3389/fmats.2022.868248` | 支撑 J2/Hill/Barlat 到 ML flow rule 的材料本构学习 |
| Abaqus RVE 周期边界 | EasyPBC, *Engineering with Computers*, DOI `10.1007/s00366-018-0616-4` | 已实现六工况周期方程、完整刚度重建和自动后处理，并完成 Ye/Wang 公开数值基准；具体材料仍需实验验证 |
| 微结构描述 + 监督学习 | Pathan et al., 2019, *Scientific Reports*, DOI `10.1038/s41598-019-50144-w` | 已完成 12 个三维规则阵列弹性 RVE 的方法对照先导研究；不是 1800 个随机弹塑性 SVE 的论文复现 |
| 体素 RVE + 神经网络 | Chuang & Tsai, 2025, *Journal of Mechanics*, DOI `10.1093/jom/ufaf026` | 当前 `phase_map.csv` 是未来 3D CNN 输入的第一版 |
| 缺口复合材料迁移学习 | Li et al., 2024, *Composites Science and Technology*, DOI `10.1016/j.compscitech.2024.110432` | 带孔板验证案例将扩展成允许载荷/失效因子迁移学习 |
| TexGen + Abaqus 体素网格 | TexGen 官方资料：Voxel Meshing and Abaqus | 后续从随机圆纤维扩展到编织/织物复合材料 |
| Abaqus 后处理自动化 | Abaqus2Matlab, DOI `10.1016/j.advengsoft.2017.01.006` | 支撑 ODB/结果文件批量提取、统计分析和训练数据生成思想 |

## 7. 下一阶段产品任务

已完成：

1. 首批 12 个三维规则阵列 RVE、72 个严格 PBC Abaqus 工况，12/12 通过先导质量门。
2. 用 `phase_map -> 二点相关函数/PCA` 和严格工程特征白名单训练 Ridge/RF/GBR/MLP/均值基线。
3. 用训练阶段不可见的 16 纤维规则阵列做外部测试，并把九常数代理材料卡映射到三维带孔板。
4. 已将完整研究接入桌面工作台，可创建/续跑研究、查看质量门与模型指标、独立重跑板级验证并导出证据包。
5. 已建立随机几何周期 SVE、四级网格收敛、多种子统计收敛和外部文献验证。
6. 已完成 14 个参数 SVE、84 个真实 Abaqus Job，以及设计组留一和隔离挑战组代理验证。
7. 已将两个挑战 SVE 的代理/真值材料卡映射到 4 个三维带孔板 Job，最大孔边应力误差为 `2.818%`。

下一阶段：

1. 扩展到数百个独立随机 SVE，并增加独立材料或实验验证集。
2. 引入基体弹塑性并提取 0.2% 塑性应变偏移屈服强度。
3. 增加 Hashin / Tsai-Wu 失效因子字段。
4. 带孔板宏观模型增加铺层角、孔径、厚度、载荷类型参数扫描。
5. 案例库支持“复合材料案例”分类和相似案例检索。
6. 将 Abaqus MCP 的生成模型、提交 Job、抓云图和读 ODB 接入同一任务状态。
7. 完成 Windows 便携客户端黑盒测试、仓库清理和最终 GitHub Release。

## 8. GitHub 发布目标

发布时仓库必须让别人做到三件事：

1. 看懂：README、中文产品文档、源码教学文档完整。
2. 跑通：一条命令生成复合材料 RVE + 带孔板验证脚本。
3. 复现：测试通过，示例数据小而完整，大型 Abaqus 结果不进入 Git。
