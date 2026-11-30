# Kestra, Argo, DolphinScheduler, Jenkins, GitLab, Flyte, Mage, Windmill

Every scheduler that can run a container or a command can run odcr: a broken contract exits with code 1 and fails
the step. Ready-made templates are in [`templates/`](https://github.com/sulfibashy/odcr/tree/main/templates); they
use the image `ghcr.io/sulfibashy/odcr`, so nothing is installed on the workers.

## Kestra

A `Commands` task with the odcr image, between the load and the transform
([template](https://github.com/sulfibashy/odcr/blob/main/templates/kestra/odcr-contract-gate.yaml)):

```yaml
  - id: contract_gate
    type: io.kestra.plugin.scripts.shell.Commands
    taskRunner: {type: io.kestra.plugin.scripts.runner.docker.Docker}
    containerImage: ghcr.io/sulfibashy/odcr:latest
    namespaceFiles: {enabled: true}          # odcr.yaml and contracts/ as namespace files
    env:
      PGPASSWORD: "{{ secret('PGPASSWORD') }}"
    commands:
      - odcr run --contract-id orders --batch-id "{{ inputs.batch_id }}" --where "load_id = '{{ inputs.batch_id }}'"
```

## Argo Workflows

A reusable `WorkflowTemplate` (`odcr-contract-gate`) with parameters `contract-id`, `batch-id`, `where` and
`extra-args`; the project comes from a ConfigMap and credentials from a Secret
([template](https://github.com/sulfibashy/odcr/blob/main/templates/argo/odcr-workflowtemplate.yaml)). Use it from
any workflow:

```yaml
        - - name: contract-gate
            templateRef: {name: odcr-contract-gate, template: contract-gate}
            arguments:
              parameters:
                - {name: contract-id, value: orders}
                - {name: batch-id, value: "{{workflow.parameters.batch-id}}"}
                - {name: where, value: "load_id = '{{workflow.parameters.batch-id}}'"}
```

## Apache DolphinScheduler

A **Shell** task between the load and the transform
([template](https://github.com/sulfibashy/odcr/blob/main/templates/dolphinscheduler/odcr_gate.sh)):

```bash
cd /opt/odcr/project
odcr run --contract-id orders --batch-id "${batch_id}" --where "load_id = '${batch_id}'"
```

Install odcr on the workers (`pip install odcr-postgres`), or call the Docker image from the script.

## Jenkins

A stage with the odcr image as its agent
([template](https://github.com/sulfibashy/odcr/blob/main/templates/jenkins/Jenkinsfile)):

```groovy
    stage('Contract gate') {
      agent { docker { image 'ghcr.io/sulfibashy/odcr:latest'; args '--entrypoint=' } }
      steps { sh 'odcr run --contract-id orders --batch-id "$BATCH_ID" --where "load_id = \'$BATCH_ID\'"' }
    }
```

## GitLab CI/CD

([template](https://github.com/sulfibashy/odcr/blob/main/templates/gitlab/.gitlab-ci.yml))

```yaml
contract_gate:
  stage: contract
  image: {name: "ghcr.io/sulfibashy/odcr:latest", entrypoint: [""]}
  script:
    - odcr run --contract-id orders --batch-id "$BATCH_ID" --where "load_id = '$BATCH_ID'"
```

## Flyte

```python
from flytekit import task, workflow
from odcr.integrations.core import check, contract_gate

@task(container_image="ghcr.io/sulfibashy/odcr:latest")
def orders_contract(day: str) -> str:
    result = check(contract_gate("/work/odcr.yaml", contract_id="orders", batch_id=day,
                                 where=f"load_id = '{day}'"))
    return result.status

@workflow
def orders(day: str):
    loaded = load_orders(day=day)
    gate = orders_contract(day=day)
    loaded >> gate
    gate >> transform(day=day)
```

## Mage

A **custom** block after the loader:

```python
from odcr.integrations.core import check, contract_gate

@custom
def orders_contract(*args, **kwargs):
    day = kwargs["execution_date"].strftime("%Y-%m-%d")
    return check(contract_gate("odcr/odcr.yaml", contract_id="orders", batch_id=day,
                               where=f"load_id = '{day}'")).to_dict()
```

## Windmill

A Python script step (add `odcr-postgres` to its requirements):

```python
from odcr.integrations.core import check, contract_gate

def main(batch_id: str):
    return check(contract_gate("/odcr/odcr.yaml", contract_id="orders", batch_id=batch_id,
                               where=f"load_id = '{batch_id}'")).to_dict()
```

## Any other Python orchestrator

`odcr.integrations.core` is what all integrations use:

| Function | Does |
| --- | --- |
| `contract_gate(config_path, contract_id=..., batch_id=..., where=..., window=..., mode=...)` | `odcr run`, returns the result |
| `reconcile_gate(config_path, spec_path=..., batch_id=...)` | `odcr reconcile` |
| `check(result, fail_on_warn=False)` | raises `ContractBroken` when the pipeline should stop |
| `markdown(result)`, `metadata(result)` | a report and key figures for the orchestrator's UI |
