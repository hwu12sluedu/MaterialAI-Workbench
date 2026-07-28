# MaterialAI Workbench v0.4.0 发布说明

发布日期：2026-07-28

v0.4.0 是第一个完成“微观有限元标签 -> 防泄漏代理模型 -> 三维结构传播”
三道质量门的研究版发布。它同时提供 Windows 便携客户端、Python 包、可恢复的
Abaqus 研究工作流、中文教学/API 文档和可审计运行证据。

## 下载与校验

Windows x64 便携版：

```text
MaterialAI-Workbench-Windows-x64-v0.4.0.zip
MaterialAI-Workbench-Windows-x64-v0.4.0.zip.sha256
```

两个文件应从同一个 GitHub Release 下载，并以该 Release 附带的 `.sha256`
文件为准。PowerShell 校验：

```powershell
$actual = (Get-FileHash .\MaterialAI-Workbench-Windows-x64-v0.4.0.zip -Algorithm SHA256).Hash.ToLowerInvariant()
$expected = (Get-Content .\MaterialAI-Workbench-Windows-x64-v0.4.0.zip.sha256).Split()[0].ToLowerInvariant()
$actual -eq $expected
```

完整解压后双击 `MaterialAIWorkbench\MaterialAIWorkbench.exe`。基础材料训练、
数据导入、案例管理和证据浏览不要求安装 Python。Abaqus 求解、ODB 读取和 MCP
实时连接需要用户自己的 Abaqus 安装、有效许可证与 Socket Bridge。

## 本次核心能力

### 1. 随机周期 SVE 与真实 Abaqus 标签

- 生成满足周期距离和最小间隙约束的随机连续纤维 SVE；
- 写出显式纤维/基体网格和六个周期边界载荷工况；
- 从 ODB 的体积平均应力应变重建 `6 x 6` 有效刚度；
- 计算九个正交弹性工程常数；
- 保存几何、单位、网格、求解状态、标签等级和文件指纹。

### 2. 网格、统计与外部基准

- 可恢复的 16/24/32/48 网格收敛研究；
- 多随机种子 Student t 95% 置信区间；
- Ye/Wang 2017 方形周期单纤维六项数值基准；
- 只有满足证据范围和质量门的结果才能升级为训练标签。

### 3. 防数据泄漏的参数代理模型

- Latin hypercube 设计材料和微结构参数点；
- 每个设计点包含多个随机实现；
- 按设计参数组完整留出，不把近似副本拆进训练和测试；
- 比较分组均值、Ridge、随机森林、梯度提升和小型 MLP；
- 保存 OOF 预测、学习曲线、隔离挑战组、90% 预测区间和失败指标。

### 4. 三维结构传播

- 为两个未见 SVE 分别生成代理材料卡和 RVE 真值材料卡；
- 四张材料卡进入几何、网格、载荷和后处理完全相同的三维带孔板；
- 比较孔边应力、加载反力和位移；
- 兼容已完成 ODB 的后处理恢复，不因报告中断重复提交已求解 Job。

### 5. 客户端与学习系统

- 复合材料页面先展示发布证据和能力边界，再进入研究控制；
- Streamlit 全界面迁移到当前宽度 API；
- 内置发布证据随 wheel 和 Windows 客户端分发；
- 新增从产品、物理、机器学习到源码的中文学透与面试指南；
- 扩展随机 SVE、均匀化、外部验证、参数代理和结构传播 API 文档。
- 修复 Python 3.10/3.11 解析 Streamlit 主程序时的 f-string 兼容问题。

## 发布验证结果

| 验证 | 结果 |
|---|---|
| 全量 Python 测试 | 210 passed，5 skipped |
| MkDocs 严格构建 | passed |
| wheel 与 sdist | 构建成功，Twine check passed |
| wheel 隔离安装 | Python 3.11 仓库外安装与核心自检通过 |
| Windows EXE 版本 | 0.4.0 |
| Windows 便携包 | 139.3 MiB，解压 329.3 MiB |
| Windows 黑盒自检 | 清除 Conda/venv/PYTHONPATH 后通过 |
| Streamlit 黑盒检查 | 0 console errors |

复合材料闭环包含 94 个真实 Abaqus Job：

| 质量门 | Job | 结果 |
|---|---:|---|
| 外部文献基准 | 6 | 最大模量相对误差 1.121% |
| 参数空间代理 | 84 | 9/9 目标在设计组留一中优于分组均值；挑战最大模量误差 6.339% |
| 三维结构传播 | 4 | 最大孔边应力误差 2.818%，最大反力误差 1.463% |

## 重要边界

- 当前复合材料证据限定在有界线弹性参数空间。
- 未验证损伤、界面脱粘、断裂、疲劳或极限载荷。
- 隔离挑战组只有两个相近随机实现，多项目标的挑战集 `R²` 为负；结果证明
  当前误差门内的可行性，不代表获得广泛材料空间的通用高精度模型。
- 外部文献基准验证求解协议，不等于独立实验验证当前随机 SVE 数据集。
- 外部 LLM 只能生成受约束、可复核的任务计划，不能绕过用户确认执行任意脚本
  或自动提交 Abaqus Job。
- 本项目不分发 Abaqus，也不绕过许可证。

## 推荐阅读

1. [Windows 客户端使用与排错](DESKTOP_CLIENT_CN.md)
2. [RVE 代理模型研究工作台](RVE_RESEARCH_WORKBENCH_CN.md)
3. [项目学透与面试讲解指南](PROJECT_MASTERY_AND_INTERVIEW_CN.md)
4. [功能边界与验收说明](CAPABILITY_BOUNDARIES_CN.md)
5. [完整变更日志](https://github.com/hwu12sluedu/MaterialAI-Workbench/blob/main/CHANGELOG.md)
