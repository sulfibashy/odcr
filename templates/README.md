# Scheduler templates

Ready-made templates for running odcr as a quality gate. Copy one, change the contract id, batch id and
connection settings. All of them use the container image `ghcr.io/sulfibashy/odcr`, so nothing has to be installed
on the workers; a failing contract fails the step (exit code 1).

| Folder | Scheduler |
| --- | --- |
| `kestra/` | Kestra flow |
| `argo/` | Argo Workflows `WorkflowTemplate` (Kubernetes) |
| `dolphinscheduler/` | Apache DolphinScheduler Shell task |
| `jenkins/` | Jenkins declarative pipeline |
| `gitlab/` | GitLab CI/CD |

Native Python integrations: Airflow, Dagster, Prefect and Luigi (`odcr.integrations.*`). Docs:
https://sulfibashy.github.io/odcr/integrations/
