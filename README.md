# Enterprise AI Code Review Platform
**Strands Agents + Amazon Bedrock AgentCore Runtime + remote FastMCP over Streamable HTTP**

This repository is the enterprise-oriented reference implementation for a read-only AI code reviewer. It builds on the earlier Strands-only / local-stdio prototype and changes the runtime boundary:

- The **Strands agent** is hosted on Amazon Bedrock AgentCore Runtime.
- The agent connects to **remote MCP servers over Streamable HTTP** through `mcp_transport.py`, which supports private EKS endpoints or AgentCore Runtime MCP endpoints without changing review logic.
- The **GitHub MCP service** uses a GitHub App to mint short-lived installation tokens scoped to an approved repository.
- The **analysis MCP facade** maps each review to an ephemeral worker (EKS Job or ECS Fargate task) with one immutable source snapshot mounted read-only.
- A webhook API validates GitHub signatures and enqueues review events to SQS.
- PR comment publishing and all write/deploy capabilities remain separate from the reviewer.

> This is an enterprise deployment reference and code scaffold, not a one-command production installer. You must provision the VPC routing and internal load balancers, identity provider, per-review sandbox controller, secrets, IAM roles and deployment-specific networking described in `docs/`.

## AWS architecture diagram

![AWS code review architecture](docs/AWS_ARCHITECTURE_DIAGRAM.png)

Editable Mermaid source: `docs/AWS_ARCHITECTURE_DIAGRAM.mmd`; scalable vector: `docs/AWS_ARCHITECTURE_DIAGRAM.svg`.

## Architecture at a glance

```mermaid
flowchart TD
    GH[GitHub PR event] --> WH[Webhook API]
    WH -->|HMAC validation| Q[SQS + DLQ]
    Q --> ORCH[Review Orchestrator]
    ORCH --> SNAP[Immutable source snapshot]
    ORCH --> JOB[Create isolated review sandbox]
    ORCH --> AC[Invoke AgentCore Runtime]
    AC --> STRANDS[Strands Agent + Bedrock]
    STRANDS <-->|Streamable HTTP / MCP| GHMCP[GitHub MCP service]
    STRANDS <-->|Streamable HTTP / MCP| ROUTER[Private MCP review router]
    ROUTER --> JOB
    GHMCP --> GHAPI[GitHub API]
    GHMCP --> APP[GitHub App / short-lived read token]
    JOB --> SCAN[Ruff / Bandit / pip-audit / Trivy / Hadolint / Helm]
    STRANDS --> REPORT[Structured review report]
    REPORT --> VALIDATE[Deterministic report validator]
    VALIDATE --> PUB[Separate PR publisher]
    PUB --> GH
    AC --> OBS[CloudWatch / OpenTelemetry]
```

## Repository layout

```text
.
├── agentcore_app.py                 # AgentCore HTTP runtime entrypoint (/ping, /invocations)
├── review_agent.py                  # Local CLI runner using remote Streamable HTTP MCP
├── mcp_transport.py                 # Hosting/auth adapter: EKS or AgentCore Runtime MCP
├── mcp_servers/
│   ├── github_server.py             # Read-only GitHub MCP + GitHub App token minting
│   ├── analysis_server.py           # Fixed-workspace analysis MCP; run per review
│   └── security.py                  # Sensitive path checks and output redaction
├── api/
│   └── main.py                      # GitHub webhook HMAC validation + SQS enqueue
├── skills/                          # Trusted Agent Skills, shipped with agent image
├── deploy/
│   ├── docker/
│   ├── k8s/
│   └── helm/
└── docs/
    ├── README.md
    ├── ARCHITECTURE.md
    ├── MCP_HOSTING_OPTIONS.md
    ├── AWS_AGENTCORE_EKS.md
    ├── AWS_AGENTCORE_FARGATE.md
    ├── AWS_ARCHITECTURE_DIAGRAM.png / .svg / .mmd
    ├── SECURITY_MODEL.md
    ├── IAM_POLICIES.md
    ├── OPERATIONS.md
    └── REFERENCES.md
```

## Key design choices

| Concern | Design |
|---|---|
| Agent framework | Strands Agents |
| Model | Amazon Bedrock model via AgentCore-hosted agent |
| Agent hosting | Amazon Bedrock AgentCore Runtime, HTTP protocol |
| MCP transport | Streamable HTTP; no stdio in deployed topology |
| MCP framework | FastMCP 2.x / MCP Python SDK 1.x compatibility set in requirements |
| GitHub auth | GitHub App installation token, one repository per token, read-only permissions |
| Source execution | Never execute target repository code in the agent runtime |
| Static analysis | Separate disposable per-review analysis worker |
| Source snapshot | Immutable commit SHA; read-only mount |
| Network | Private subnets, internal router, AgentCore Runtime VPC connectivity, egress allowlists |
| PR comments | Separate publisher identity and service |
| Deployment | No deploy, merge, commit or approval tools available to the reviewer |

## Run locally

### 1. Prerequisites

- Python 3.11+
- AWS credentials with permission to invoke the chosen Bedrock model.
- A GitHub App installed on a test repository, or a fine-grained read-only PAT for local development.
- Private MCP endpoints reachable from your workstation, or locally started MCP servers.
- Optional scanners: Ruff, Bandit, pip-audit, Hadolint, Trivy and Helm.

### 2. Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 3. Start MCP services

For a local test, start the GitHub MCP server and analysis MCP server in separate terminals. Load the `.env` values in each terminal (`set -a; source .env; set +a` on Bash). The analysis server must have `REVIEW_WORKSPACE` pointing to a clean checkout of the exact PR head commit.

```bash
# Terminal 1: GitHub MCP server
set -a; source .env; set +a
export MCP_AUTH_TOKEN="$GITHUB_MCP_AUTH_TOKEN"
python -m mcp_servers.github_server
```

```bash
# Terminal 2: analysis MCP server
set -a; source .env; set +a
export MCP_AUTH_TOKEN="$ANALYSIS_MCP_AUTH_TOKEN"
export REVIEW_WORKSPACE=/absolute/path/to/clean/pr-checkout
python -m mcp_servers.analysis_server
```

FastMCP serves Streamable HTTP at `/mcp`; the example ports are 8101 and 8102. Use HTTPS for any remote deployment; the local HTTP URLs are only for loopback development. The deployed environment must put these endpoints behind authenticated private ingress/service-mesh controls. Do not expose them directly to the public internet.

### 4. Run the Strands CLI agent

```bash
python review_agent.py \
  --owner my-org \
  --repo my-python-service \
  --pr 123 \
  --output reports/pr-123.md
```

For local-only analysis, configure `ANALYSIS_MCP_URL` and omit PR parameters.

### 5. Run project tests

```bash
pytest
```

These are tests for this code-review platform, not the untrusted target repository.

## Deploy to AWS

Read these runbooks in order:

1. `docs/ARCHITECTURE.md` — full components, trust boundaries and sequence.
2. `docs/AWS_AGENTCORE_EKS.md` — AgentCore Runtime + EKS MCP services and per-review Jobs.
3. `docs/AWS_AGENTCORE_FARGATE.md` — AgentCore Runtime + ECS Fargate MCP services and per-review tasks.
4. `docs/SECURITY_MODEL.md` — identity, permissions, prompt injection and sandbox boundaries.
5. `docs/OPERATIONS.md` — observability, scaling, idempotency, retention and incident response.
6. `docs/IAM_POLICIES.md` — least-privilege IAM policy boundaries for AgentCore, webhook, orchestrator, MCP and publisher.
7. `docs/REFERENCES.md` — official Strands, FastMCP, AWS and GitHub documentation.

## Important implementation boundary

The transport adapter supports both EKS and AgentCore Runtime MCP endpoint formats. For AgentCore-hosted analysis, deploy a review-aware MCP facade that validates `X-Review-ID` and delegates to the per-review worker. The included fixed-workspace `analysis_server.py` is the EKS worker-side implementation and must not be deployed as one shared AgentCore analysis server for multiple repositories.


The included webhook API validates GitHub's HMAC signature and enqueues a minimal event to SQS. The **review orchestrator/controller** that consumes SQS, snapshots the commit, creates the ephemeral sandbox, configures the private router mapping, invokes AgentCore Runtime and calls the separate publisher is a deployment-specific control-plane component. It is described in the AWS runbooks but is not falsely represented as completed code here.

The included Helm chart is a starting point for the EKS MCP control-plane services; the analysis worker must remain a per-review Job/task, not a shared long-lived scanner pod with access to multiple repositories. AgentCore-hosted MCP servers are an alternative; see `docs/MCP_HOSTING_OPTIONS.md`. The AgentCore analysis option requires a review-aware facade that dispatches to the isolated worker and is not a direct lift-and-shift of the current fixed-workspace analysis server.
