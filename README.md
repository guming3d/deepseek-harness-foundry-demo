# DeepSeek Harness Python SDK on Microsoft Foundry

This sample packages the [DeepSeek Harness Python SDK](https://github.com/deepseek-ai/deepseek-harness) as a container-based [Microsoft Foundry Hosted Agent](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents).

Microsoft Foundry manages the deployed agent, versions, endpoints, and sessions. The container exposes the Foundry `invocations` protocol and passes each request to `DeepSeekHarness.run()`.

> [!IMPORTANT]
> Microsoft Foundry Hosted Agents and the `azd` Foundry extensions are in preview. This repository uses pre-release DeepSeek Harness packages and is intended for demos and development, not production workloads.

## Architecture

```mermaid
flowchart LR
    Client[azd or HTTP client]
    Foundry[Microsoft Foundry Agent Service]
    Adapter[main.py<br/>invocations adapter]
    Harness[DeepSeek Harness Python SDK]
    API[DeepSeek API]
    Workspace[Container workspace and session files]

    Client --> Foundry
    Foundry -->|POST /invocations| Adapter
    Adapter --> Harness
    Harness --> API
    Harness --> Workspace
```

The adapter:

- accepts `{"message": "..."}` at `/invocations`;
- derives a filesystem-safe Harness session ID from the Foundry session and user IDs;
- stores Harness sessions under `$HOME/.dsh-sessions`;
- limits file operations to `$HOME/workspace`;
- returns the final response, finish reason, and paths changed during the turn.

## Repository layout

```text
azure.yaml                              # azd service and Hosted Agent definition
infra/                                  # Bicep for Foundry, ACR, and monitoring
src/deepseek-harness-agent/
  main.py                               # Foundry-to-Harness adapter
  agent.yaml                            # Hosted Agent metadata
  hosted.cordis.yml                     # Hosted-compatible Harness composition
  Dockerfile                            # Python 3.13 Linux container
  requirements.txt                      # Runtime dependencies
  requirements-dev.txt                  # Test dependencies
  .env.example                          # DeepSeek and Harness settings
  request.json                          # File-editing example request
  smoke-request.json                    # API connectivity smoke test
  tests/test_main.py                    # Adapter unit tests
```

## Prerequisites

| Requirement | Details |
| --- | --- |
| Azure subscription | The template provisions a Foundry account and project, Azure Container Registry, Application Insights, and Log Analytics. |
| Azure permissions | Use an account with `Contributor` on the target subscription and `Foundry Owner` when creating a Foundry project. Deploying to an existing project requires `Foundry Project Manager` on that project. Your organization may also require permission to create the role assignments defined in `infra/`. |
| Azure Developer CLI | Install [`azd` 1.25.2 or later](https://learn.microsoft.com/azure/developer/azure-developer-cli/install-azd). |
| DeepSeek API key | Create a key in the [DeepSeek platform](https://platform.deepseek.com/api_keys). |
| Git | Required by DeepSeek Harness inside the container. The Dockerfile installs it. |
| Docker | Required only for local container testing. Deployment uses an Azure Container Registry remote build. |

Python is not required for deployment. Install Python 3.13 if you want to run the unit tests.

## Deploy from a fresh clone

Run these commands from the repository root.

### 1. Install the Foundry extensions and sign in

Microsoft recommends the `microsoft.foundry` extension bundle:

```powershell
azd ext install microsoft.foundry
azd auth login
```

Confirm that `azure.ai.agents` appears in the installed extension list:

```powershell
azd ext list
```

### 2. Create an azd environment

The `.azure` environment used by the original author is not committed. Create your own environment after cloning:

```powershell
azd env new deepseek-harness-demo --location eastus2
azd env set ENABLE_HOSTED_AGENTS true
```

Choose your Azure subscription when prompted. You can replace `eastus2` with another region supported by Microsoft Foundry Hosted Agents.

### 3. Configure DeepSeek Harness

Create a local environment file.

PowerShell:

```powershell
Copy-Item src\deepseek-harness-agent\.env.example src\deepseek-harness-agent\.env
```

Bash:

```bash
cp src/deepseek-harness-agent/.env.example src/deepseek-harness-agent/.env
```

Open `src/deepseek-harness-agent/.env` and replace:

```dotenv
DEEPSEEK_API_KEY=replace-with-your-deepseek-api-key
```

Review `DSH_MODEL` at the same time. The adapter checks the configured model against `GET /models` before each Harness turn.

Import the file into the active azd environment:

```powershell
azd env set --file src\deepseek-harness-agent\.env
```

The agent reads values from the active azd environment. Re-run the import command after editing `.env`. Both `.env` and `.azure` are ignored by Git. Do not commit your DeepSeek API key.

### 4. Provision and deploy

```powershell
azd up
```

`azd up` provisions the Azure resources, builds the Linux `amd64` image in Azure Container Registry, and creates the Hosted Agent version. Local Docker is not used because `azure.yaml` sets `remoteBuild: true`.

Inspect the deployed agent:

```powershell
azd ai agent show deepseek-harness-agent
```

### 5. Invoke the deployed agent

Start with the smoke request. It checks the DeepSeek credential and model without using file tools:

```powershell
azd ai agent invoke deepseek-harness-agent `
  --protocol invocations `
  --new-session `
  --input-file src\deepseek-harness-agent\smoke-request.json
```

Then run the file-editing example:

```powershell
azd ai agent invoke deepseek-harness-agent `
  --protocol invocations `
  --new-session `
  --input-file src\deepseek-harness-agent\request.json
```

The response body contains:

```json
{
  "session_id": "<foundry-session-id>",
  "response": "<final DeepSeek Harness response>",
  "finish_reason": "completed",
  "files_changed": [
    "hello.txt"
  ]
}
```

Consecutive invocations reuse the last Foundry session. Pass `--new-session` when you want a clean Harness conversation.

## Deploy an update

After changing the code, Dockerfile, Harness composition, or azd environment values, deploy a new agent version:

```powershell
azd deploy deepseek-harness-agent
azd ai agent show deepseek-harness-agent
```

## Run locally

Local execution uses the same Dockerfile as the Hosted Agent deployment. Start Docker Desktop with Linux containers before running these commands on Windows.

The local host receives its settings from the active azd environment, so complete the configuration and import steps above first.

Terminal 1:

```powershell
azd ai agent run deepseek-harness-agent --no-client
```

Terminal 2:

```powershell
azd ai agent invoke deepseek-harness-agent `
  --local `
  --protocol invocations `
  --new-session `
  --input-file src\deepseek-harness-agent\request.json
```

The agent listens on `http://localhost:8088` and serves `POST /invocations`.

## Run the unit tests

The tests replace the Harness runtime with a fake module, so they run on Windows without Docker:

```powershell
python -m venv src\deepseek-harness-agent\.venv
src\deepseek-harness-agent\.venv\Scripts\python.exe -m pip install `
  -r src\deepseek-harness-agent\requirements-dev.txt
src\deepseek-harness-agent\.venv\Scripts\python.exe -m pytest `
  src\deepseek-harness-agent\tests
```

## Configuration

`azure.yaml` passes these values to the Hosted Agent container:

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `DEEPSEEK_API_KEY` | Yes | None | Authenticates with the DeepSeek API. |
| `DEEPSEEK_BASE_URL` | No | `https://api.deepseek.com` | Selects the DeepSeek or compatible API endpoint. |
| `DSH_MODEL` | No | `deepseek-v4-flash` | Selects a model returned by the endpoint's `/models` API. |
| `DSH_MAX_TOKENS` | No | `8192` | Sets the positive output-token limit for a Harness turn. |
| `DSH_TIMEOUT_SECONDS` | No | `180` | Sets the positive DeepSeek request timeout in seconds. |
| `DSH_SYSTEM_PROMPT` | No | See `.env.example` | Sets the agent persona in `hosted.cordis.yml`. |

Edit `.env` and run `azd env set --file src\deepseek-harness-agent\.env` to update the active environment. Run `azd deploy deepseek-harness-agent` to apply the new values to a deployed agent version.

## Hosted composition and limitations

The sample pins `deepseek-harness-sdk==0.1.0rc7` and its matching runtime package. The runtime wheel contains the Harness executable, so the container does not need Node.js.

`hosted.cordis.yml` omits Bash and background-job plugins. The rc7 Linux single-file runtime cannot load its bundled `node-pty` module in this Hosted Agent image. The sample retains the PTY-free `str_replace_editor`, which can create and edit UTF-8 files inside the workspace.

Other limits:

- `RUN_LOCK` allows one Harness turn at a time in each container process.
- Harness conversation state is scoped by the hashed Foundry user and session IDs.
- The container filesystem is ephemeral. Do not use it as durable application storage.
- `$HOME/workspace` is shared by sessions served by the same container. Do not use this demo for untrusted multi-user file workloads.
- The API key is passed as a container environment variable for demo simplicity. Use a Foundry project connection or another managed secret pattern for production.

## Troubleshooting

### `DSH_MODEL '<name>' is unavailable`

Set `DSH_MODEL` to an ID returned by your configured DeepSeek endpoint, then deploy a new version:

```powershell
azd env set DSH_MODEL "<available-model-id>"
azd deploy deepseek-harness-agent
```

### Local connection refused on port 8088

Check that Docker is running with Linux containers and keep `azd ai agent run` open in the first terminal.

### Hosted Agent deployment fails

Confirm your Azure roles, inspect the deployed version, and read system events:

```powershell
azd ai agent show deepseek-harness-agent
azd ai agent monitor deepseek-harness-agent --type system
```

After an invocation creates a session, read the container logs:

```powershell
azd ai agent monitor deepseek-harness-agent --tail 100
```

## Clean up

This demo provisions billable Azure resources. Delete them when you finish:

```powershell
azd down
```

Review the resources in the confirmation prompt before deletion.

## References

- [DeepSeek Harness repository](https://github.com/deepseek-ai/deepseek-harness)
- [DeepSeek Harness Python SDK guide](https://deepseek-harness.github.io/deepseek-harness/en/guide/python-sdk)
- [DeepSeek Harness SDK 0.1.0rc7 on PyPI](https://pypi.org/project/deepseek-harness-sdk/0.1.0rc7/)
- [Install the azd Foundry extensions](https://learn.microsoft.com/azure/foundry/agents/how-to/install-cli-foundry-extensions)
- [Deploy a Microsoft Foundry Hosted Agent](https://learn.microsoft.com/azure/foundry/agents/how-to/deploy-hosted-agent)
- [Invoke a Hosted Agent with azd](https://learn.microsoft.com/azure/foundry/agents/how-to/invoke-hosted-agent)
