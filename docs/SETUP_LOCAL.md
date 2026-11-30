# Local setup guide — Strands + remote MCP code review

This guide runs the Strands agent and both MCP servers locally, while using Amazon Bedrock for model inference and GitHub for PR metadata. It is a developer/test setup, not a production security posture.

## 1. What you will run

- GitHub MCP server: FastMCP Streamable HTTP at `http://127.0.0.1:8101/mcp`.
- Analysis MCP server: FastMCP Streamable HTTP at `http://127.0.0.1:8102/mcp`.
- Strands CLI agent: `review_agent.py`, connecting to those servers through `mcp_transport.py`.
- Optional webhook API: `api.main:app`, which validates GitHub webhook HMAC and enqueues to SQS. You do not need it for a manual local review.

The analysis MCP server reads one local checkout. Ensure it is the exact PR head commit before running a PR review.

## 2. Prerequisites

- Python 3.11 or newer (the supplied Dockerfiles use Python 3.12).
- Git and a GitHub test repository.
- AWS CLI configured with credentials permitted to invoke the selected Amazon Bedrock model in your region.
- Model access enabled in Amazon Bedrock for the model/profile you configure.
- Optional scanners on PATH: `ruff`, `bandit`, `pip-audit`, `hadolint`, `trivy`, and `helm`.
- A GitHub App installed on the test repository is preferred. A fine-grained PAT with read-only repository and pull-request access is supported only as a local-development fallback.

## 3. Create a local checkout at the exact PR SHA

For an existing PR, fetch its head branch and check out the commit being reviewed. Example:

```bash
git clone https://github.com/OWNER/REPOSITORY.git
cd REPOSITORY
git fetch origin pull/PR_NUMBER/head:review-pr
 git checkout review-pr
git rev-parse HEAD
```

Record the 40-character SHA. It must match the PR head SHA reported by GitHub. Do not point the analysis server at a working tree containing unrelated or uncommitted files.

## 4. Create the Python environment

From the framework repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env              # Windows: copy .env.example .env
```

`requirements.txt` installs the agent and MCP dependencies. If you want to run the webhook API locally as well, install `requirements-webhook.txt` (the main requirements already include its core libraries).

## 5. Configure local environment

Edit `.env`. Minimum local settings:

```dotenv
AWS_REGION=ap-south-2
BEDROCK_MODEL_ID=global.anthropic.claude-sonnet-4-6
GITHUB_MCP_HOSTING=eks
ANALYSIS_MCP_HOSTING=eks
GITHUB_MCP_URL=http://127.0.0.1:8101/mcp
ANALYSIS_MCP_URL=http://127.0.0.1:8102/mcp
GITHUB_ALLOWED_REPOS=OWNER/REPOSITORY
GITHUB_MCP_AUTH_TOKEN=replace-with-a-long-random-local-token
ANALYSIS_MCP_AUTH_TOKEN=replace-with-a-different-long-random-local-token
GITHUB_API_URL=https://api.github.com
GITHUB_READ_TOKEN=replace-with-local-fine-grained-read-only-token
REVIEW_WORKSPACE=/absolute/path/to/REPOSITORY
```

Use two different random MCP tokens. The `GITHUB_READ_TOKEN` option is for local testing only; production must use a GitHub App installation token and must not use a developer PAT.

The servers read `MCP_AUTH_TOKEN`, so set it separately in each terminal. The agent reads the `GITHUB_MCP_AUTH_TOKEN` and `ANALYSIS_MCP_AUTH_TOKEN` variables through `mcp_transport.py`.

For local HTTP only, enable the explicit development exception:

```dotenv
ALLOW_INSECURE_LOCAL_MCP=true
```

Never enable that setting in a deployed environment. Local server URLs should bind to loopback where possible; the supplied server entrypoints bind to `0.0.0.0`, so do not expose the ports to an untrusted network.

### GitHub App alternative for local testing

Instead of `GITHUB_READ_TOKEN`, configure `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID`, and `GITHUB_APP_PRIVATE_KEY_FILE` pointing to a local private-key file. Keep that file outside the repository and never commit it. The GitHub App should have only repository metadata, contents read, and pull requests read permissions for the test repository.

## 6. Start the GitHub MCP server

Terminal 1, from the framework repository root:

```bash
source .venv/bin/activate
set -a; source .env; set +a
export MCP_AUTH_TOKEN="$GITHUB_MCP_AUTH_TOKEN"
python -m mcp_servers.github_server
```

The server exposes Streamable HTTP at port 8101, path `/mcp`.

## 7. Start the Analysis MCP server

Terminal 2:

```bash
source .venv/bin/activate
set -a; source .env; set +a
export MCP_AUTH_TOKEN="$ANALYSIS_MCP_AUTH_TOKEN"
export REVIEW_WORKSPACE="/absolute/path/to/REPOSITORY"
python -m mcp_servers.analysis_server
```

The server exposes Streamable HTTP at port 8102, path `/mcp`. It only reads the configured workspace and has fixed scanner commands. It deliberately does not execute target repository tests or project scripts.

Check the health routes:

```bash
curl http://127.0.0.1:8101/health
curl http://127.0.0.1:8102/health
```

## 8. Run a local workspace review

Terminal 3:

```bash
source .venv/bin/activate
set -a; source .env; set +a
python review_agent.py --output reports/local-review.md
```

The agent calls the analysis MCP tools, detects the stack, reads selected files, runs available allowlisted scanners, and writes a Markdown report. The agent's AWS identity needs permission to invoke the configured Bedrock model.

## 9. Run a GitHub PR review

Ensure `GITHUB_ALLOWED_REPOS` includes the repository and the GitHub App/PAT can read the PR. Ensure the local workspace is checked out at the exact PR head SHA.

```bash
python review_agent.py \
  --owner OWNER \
  --repo REPOSITORY \
  --pr PR_NUMBER \
  --output reports/pr-review.md
```

The agent compares GitHub PR context with the workspace SHA and stops if they differ. In this CLI mode, the analysis workspace is local; it is not dynamically provisioned per PR.

## 10. Optional: run the webhook API locally

The webhook receiver requires a reachable SQS queue and a configured GitHub webhook secret. Set:

```dotenv
GITHUB_WEBHOOK_SECRET=local-test-webhook-secret
REVIEW_QUEUE_URL=https://sqs.REGION.amazonaws.com/ACCOUNT/QUEUE
AWS_REGION=ap-south-2
```

Then run:

```bash
uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Configure a GitHub webhook to a secure HTTPS tunnel URL ending in `/webhooks/github`, with exactly the same secret. Do not expose the local service without HTTPS. For production, retrieve the secret from AWS Secrets Manager and implement delivery-id idempotency, repository/installation allowlisting, body-size limits and rate controls.

## 11. Tests and troubleshooting

```bash
pytest -q
```

Common problems:

- `MCP_AUTH_TOKEN must be injected`: export the corresponding token in that MCP server terminal.
- `Remote EKS MCP endpoints must use HTTPS`: set `ALLOW_INSECURE_LOCAL_MCP=true` only for local loopback testing.
- `Repository is not in GITHUB_ALLOWED_REPOS`: use the exact `owner/repo` slug.
- GitHub 401/403: verify the PAT/App installation and read-only permissions.
- Bedrock access denied/model not found: verify model access, region/profile ID and IAM permissions.
- Stale checkout error: fetch the PR head again and compare `git rev-parse HEAD` with the GitHub PR head SHA.
- Scanner unavailable: install the scanner locally; the report should state that it was unavailable rather than claiming it ran.

## 12. Local security limitations

Local development uses a static bearer token between MCP processes and may use a fine-grained PAT fallback. These are not production deployment choices. Do not use real production credentials, do not expose MCP ports publicly, and do not run untrusted PR scripts. The local analysis server's workspace is a fixed directory, not a dynamically isolated per-review sandbox.
