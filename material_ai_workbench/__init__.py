"""MaterialAI Workbench built on top of the bundled pyLabFEA fork."""

from importlib.metadata import PackageNotFoundError, version

from .composite_workflow import (
    CompositePlateConfig,
    CompositePlateResult,
    refresh_rve_training_evidence,
    run_composite_plate_workflow,
)
from .composite_dataset import (
    CompositeBatchConfig,
    create_composite_batch_plan,
    run_composite_batch_plan,
    train_composite_surrogate,
)
from .composite_benchmarks import composite_benchmark_rows, load_composite_benchmarks
from .experimental_datasets import (
    ExperimentalDatasetResult,
    prepare_cfrp_experimental_dataset,
)
from .experimental_baselines import (
    ExperimentalBaselineRun,
    train_cfrp_grouped_baselines,
)
from .experimental_validation import (
    ExperimentalValidationAudit,
    run_cfrp_validation_audit,
)
from .experimental_nested_models import NestedModelRun, train_cfrp_nested_models
from .pipeline import WorkbenchConfig, WorkbenchResult, run_material_workbench
from .job_queue import JobQueue, QueuedJob
from .multi_fidelity import MultiFidelityResult, train_multi_fidelity
from .periodic_sve import (
    PeriodicSVEConfig,
    PeriodicSVEResult,
    generate_periodic_sve,
)
from .periodic_sve_abaqus import (
    PeriodicSVEAbaqusConfig,
    PeriodicSVEAbaqusRun,
    apply_external_validation_evidence,
    apply_mesh_convergence_evidence,
    apply_statistical_convergence_evidence,
    list_periodic_sve_abaqus_runs,
    load_periodic_sve_abaqus_run,
    load_periodic_sve_task_status,
    prepare_periodic_sve_abaqus,
    run_periodic_sve_abaqus,
    solve_periodic_sve_abaqus,
    start_periodic_sve_solve,
    wait_for_periodic_sve_task,
)
from .rve_external_validation import (
    RVEExternalValidationConfig,
    RVEExternalValidationStudy,
    create_rve_external_validation,
    list_rve_external_validations,
    load_rve_benchmarks,
    load_rve_external_validation,
    load_rve_external_validation_task_status,
    promote_external_validation_to_statistical_study,
    run_rve_external_validation,
    start_rve_external_validation,
)
from .sve_parameter_surrogate import (
    SVEParameterStudy,
    SVEParameterStudyConfig,
    analyze_sve_parameter_study,
    create_sve_parameter_study,
    list_sve_parameter_studies,
    load_sve_parameter_study,
    run_sve_parameter_study,
    start_sve_parameter_action,
)
from .sve_plate_propagation import (
    SVEPlatePropagationConfig,
    SVEPlatePropagationRun,
    analyze_sve_plate_propagation,
    create_sve_plate_propagation,
    list_sve_plate_propagations,
    load_sve_plate_propagation,
    run_sve_plate_propagation,
    start_sve_plate_propagation_action,
)
from .periodic_sve_convergence import (
    MeshConvergenceConfig,
    MeshConvergenceStudy,
    analyze_mesh_convergence,
    create_mesh_convergence_study,
    list_mesh_convergence_studies,
    load_mesh_convergence_study,
    run_mesh_convergence_study,
    start_mesh_convergence_action,
)
from .periodic_sve_statistics import (
    SVEStatisticalConfig,
    SVEStatisticalStudy,
    analyze_sve_statistics,
    create_sve_statistical_study,
    list_sve_statistical_studies,
    load_sve_statistical_study,
    run_sve_statistical_study,
    start_sve_statistical_action,
)
from .rve_pilot import (
    RVEPilotConfig,
    RVEPilotRun,
    analyze_rve_elastic_pilot,
    create_rve_elastic_pilot_plan,
    rerun_rve_pilot_plate_validation,
    run_rve_elastic_pilot_plan,
)
from .rve_study_service import (
    RVEStudySnapshot,
    build_rve_evidence_archive,
    create_rve_study,
    list_rve_studies,
    load_rve_study,
    start_rve_study_action,
)
from .release_evidence import load_release_evidence

try:
    __version__ = version("materialai-workbench")
except PackageNotFoundError:
    __version__ = "0.4.0"

__all__ = [
    "CompositePlateConfig",
    "CompositePlateResult",
    "CompositeBatchConfig",
    "ExperimentalDatasetResult",
    "ExperimentalBaselineRun",
    "ExperimentalValidationAudit",
    "NestedModelRun",
    "WorkbenchConfig",
    "WorkbenchResult",
    "JobQueue",
    "QueuedJob",
    "MultiFidelityResult",
    "PeriodicSVEConfig",
    "PeriodicSVEResult",
    "PeriodicSVEAbaqusConfig",
    "PeriodicSVEAbaqusRun",
    "RVEExternalValidationConfig",
    "RVEExternalValidationStudy",
    "SVEParameterStudy",
    "SVEParameterStudyConfig",
    "SVEPlatePropagationConfig",
    "SVEPlatePropagationRun",
    "MeshConvergenceConfig",
    "MeshConvergenceStudy",
    "SVEStatisticalConfig",
    "SVEStatisticalStudy",
    "RVEPilotConfig",
    "RVEPilotRun",
    "RVEStudySnapshot",
    "create_composite_batch_plan",
    "composite_benchmark_rows",
    "load_composite_benchmarks",
    "prepare_cfrp_experimental_dataset",
    "train_cfrp_grouped_baselines",
    "run_cfrp_validation_audit",
    "train_cfrp_nested_models",
    "run_composite_batch_plan",
    "train_composite_surrogate",
    "refresh_rve_training_evidence",
    "run_composite_plate_workflow",
    "run_material_workbench",
    "train_multi_fidelity",
    "generate_periodic_sve",
    "apply_external_validation_evidence",
    "apply_mesh_convergence_evidence",
    "apply_statistical_convergence_evidence",
    "list_periodic_sve_abaqus_runs",
    "load_periodic_sve_abaqus_run",
    "load_periodic_sve_task_status",
    "prepare_periodic_sve_abaqus",
    "run_periodic_sve_abaqus",
    "solve_periodic_sve_abaqus",
    "start_periodic_sve_solve",
    "wait_for_periodic_sve_task",
    "create_rve_external_validation",
    "list_rve_external_validations",
    "load_rve_benchmarks",
    "load_rve_external_validation",
    "load_rve_external_validation_task_status",
    "promote_external_validation_to_statistical_study",
    "run_rve_external_validation",
    "start_rve_external_validation",
    "analyze_sve_parameter_study",
    "create_sve_parameter_study",
    "list_sve_parameter_studies",
    "load_sve_parameter_study",
    "run_sve_parameter_study",
    "start_sve_parameter_action",
    "analyze_sve_plate_propagation",
    "create_sve_plate_propagation",
    "list_sve_plate_propagations",
    "load_sve_plate_propagation",
    "run_sve_plate_propagation",
    "start_sve_plate_propagation_action",
    "analyze_mesh_convergence",
    "create_mesh_convergence_study",
    "list_mesh_convergence_studies",
    "load_mesh_convergence_study",
    "run_mesh_convergence_study",
    "start_mesh_convergence_action",
    "analyze_sve_statistics",
    "create_sve_statistical_study",
    "list_sve_statistical_studies",
    "load_sve_statistical_study",
    "run_sve_statistical_study",
    "start_sve_statistical_action",
    "analyze_rve_elastic_pilot",
    "create_rve_elastic_pilot_plan",
    "rerun_rve_pilot_plate_validation",
    "run_rve_elastic_pilot_plan",
    "build_rve_evidence_archive",
    "create_rve_study",
    "list_rve_studies",
    "load_rve_study",
    "start_rve_study_action",
    "load_release_evidence",
    "__version__",
]
