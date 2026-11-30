# Architecture and component design

## 1. Logical architecture

```mermaid
flowchart TB
  subgraph GITHUB[GitHub Organization]
    PR[Pull Request]
    APP[GitHub App]
  end

  subgraph CONTROL[Control plane - private AWS VPC]
    WEB[Webhook API]
    SQS[SQS review queue + DLQ]
    DDB[DynamoDB idempotency / review state]
    ORCH[Review orchestrator]
    SNAP[S3 encrypted immutable source snapshot]
    ROUTER[Internal ALB + MCP router]
    PUB[PR publisher service]
  end

  subgraph AGENTCORE[Amazon Bedrock AgentCore]
    RUNTIME[AgentCore Runtime - HTTP protocol]
    STRANDS[Strands Agent]
    SKILLS[Trusted SKILL.md bundle]
    BEDROCK[Amazon Bedrock model]
  end

  subgraph MCP[Private MCP services]
    GH_MCP[GitHub MCP - read-only]
    ANALYSIS[Per-review analysis MCP endpoint]
    SANDBOX[Ephemeral EKS Job or ECS Fargate task]
    SCANNERS[Static analysis tools]
  end

  PR -->|pull_request webhook| WEB
  WEB -->|HMAC validate| SQS
  WEB --> DDB
  SQS --> ORCH
  ORCH -->|fetch exact commit| SNAP
  ORCH -->|create sandbox + router route| SANDBOX
  ORCH -->|InvokeAgentRuntime| RUNTIME
  RUNTIME --> STRANDS
  STRANDS --> SKILLS
  STRANDS <--> BEDROCK
  STRANDS <-->|MCP Streamable HTTP| GH_MCP
  STRANDS <-->|MCP Streamable HTTP| ROUTER
  ROUTER --> ANALYSIS
  ANALYSIS --> SANDBOX
  SANDBOX --> SCANNERS
  GH_MCP --> APP
  GH_MCP -->|GitHub REST API| PR
  STRANDS -->|report| RUNTIME
  RUNTIME --> ORCH
  ORCH -->|schema + SHA + diff validation| PUB
  PUB -->|review comments/check run| PR
```

## 2. Runtime responsibilities

### Webhook API

- Receives GitHub `pull_request` events: `opened`, `reopened`, `synchronize`.
- Validates `X-Hub-Signature-256` using constant-time comparison.
- Validates repository installation and allowlist.
- Publishes only a small event to SQS: review ID, repository, PR number, head SHA and installation ID.
- Does not run LLM calls or scanners in the webhook request.

### Review orchestrator

This is a trusted control-plane service. It is deliberately separate from the LLM.

1. Deduplicates by `repository + PR number + head SHA`.
2. Fetches the exact PR head commit through a GitHub App installation token.
3. Creates a source snapshot with commit SHA metadata.
4. Stores the snapshot encrypted and immutable.
5. Starts one isolated analysis worker for that review.
6. Registers a temporary route: `/reviews/{review_id}/mcp` -> that worker's `/mcp`.
7. Invokes AgentCore Runtime with a validated payload.
8. Checks that the returned repository, PR number and head SHA still match the current PR.
9. Sends the report to the separate PR publisher.
10. Deletes the worker, route and source snapshot according to retention policy.

The orchestrator must not pass credentials to the LLM or include them in the invocation payload.

### AgentCore Runtime and Strands

The included `agentcore_app.py` implements the AgentCore HTTP container contract:

- `GET /ping` health check.
- `POST /invocations` for review requests.
- Port `8080`.
- Strands Agent calls Amazon Bedrock.
- Strands connects through `mcp_transport.py`; the same tool contract can be reached via private EKS Streamable HTTP or AgentCore Runtime MCP Streamable HTTP.
- Trusted skills are loaded from the agent image.
- The AgentCore execution role can invoke the model and retrieve only the secrets it needs.

The AgentCore Runtime itself is not an MCP server in this design. It hosts an HTTP-invoked Strands agent; the tools are remote MCP services using Streamable HTTP.

### GitHub MCP service

- Exposes only `github_get_pr_context` and `github_get_file_content`.
- Does not expose commit, merge, approve, comment, Actions, deployment or repository-write tools.
- Validates repository allowlist on every tool call.
- Mints GitHub App installation tokens scoped to one repository and read-only permissions.
- The GitHub App private key is mounted from Secrets Manager/Secrets Store CSI or fetched by a dedicated token broker.
- Tokens stay inside the GitHub MCP service and are never returned as tool results.

### Analysis MCP facade and worker

- The stable MCP endpoint is a control-plane facade; it maps a validated `review_id` to a single disposable worker.
- One review worker handles one repository snapshot and one commit SHA.
- Source is mounted read-only at `/workspace/repository`.
- Tools expose repository inventory, safe file reads and a fixed scanner allowlist.
- Runs as non-root with read-only root filesystem, no Linux capabilities, seccomp and CPU/memory/time limits.
- No AWS task role, no GitHub token, no Docker socket, no kubeconfig, no production credentials.
- No unrestricted network egress.
- With EKS hosting, the analysis MCP endpoint is routed through an internal router and is not publicly reachable.
- With AgentCore MCP hosting, use a dedicated review-aware facade Runtime; it receives a validated `X-Review-ID` and resolves the worker through trusted controller state. The current fixed-workspace `analysis_server.py` is not by itself a shared multi-review facade.
- Worker is destroyed after review.

### PR publisher

The publisher is a different service and identity.

- Accepts only schema-validated findings.
- Confirms repository, PR, head SHA, file path and line position against the current GitHub diff.
- Publishes comments or check-run output only.
- Has no repository contents-write, commit, merge or deployment permission.
- Does not execute any LLM-generated code or shell command.

## 3. Sequence diagram

```mermaid
sequenceDiagram
  participant GH as GitHub
  participant WH as Webhook API
  participant Q as SQS
  participant O as Orchestrator
  participant S as Sandbox controller
  participant AC as AgentCore Runtime
  participant A as Strands Agent
  participant GM as GitHub MCP
  participant AM as Analysis MCP
  participant P as PR Publisher

  GH->>WH: pull_request webhook
  WH->>WH: Verify HMAC + allowlist
  WH->>Q: Enqueue review_id, repo, PR, head SHA
  Q->>O: Consume event
  O->>GH: Fetch exact commit via GitHub App
  O->>S: Create per-review sandbox
  S-->>O: Private MCP route ready
  O->>AC: InvokeAgentRuntime(review payload)
  AC->>A: Run Strands review
  A->>GM: get PR context
  GM-->>A: PR diff + head SHA
  A->>AM: workspace overview + source reads + scans
  AM-->>A: files + scanner output
  A-->>AC: Structured report
  AC-->>O: Report + reviewed SHA
  O->>GH: Re-fetch current PR head
  O->>O: Validate SHA + report schema + diff lines
  O->>P: Approved findings only
  P->>GH: Publish PR review/check
  O->>S: Delete sandbox + route + workspace
```

## 4. Network trust boundaries

- GitHub webhook API: public HTTPS endpoint, WAF/rate limits, signature validation.
- SQS and DynamoDB: private AWS service APIs via VPC endpoints where appropriate.
- AgentCore Runtime: VPC connectivity enabled; outbound access only to the internal MCP router and required AWS services.
- MCP endpoints: private DNS, no public listener for EKS. For AgentCore-hosted MCP, configure the Runtime's supported inbound authorizer and network path; do not assume an ALB URL is IAM/SigV4 compatible.
- EKS: private cluster endpoint; Kubernetes NetworkPolicies and security groups for pods.
- ECS: tasks in private subnets; security groups allow only required service-to-service paths.
- GitHub MCP egress: allow only GitHub API endpoints through controlled egress proxy/NAT/firewall.
- Analysis sandbox: deny internet egress. No credentials in the container.

## 5. Availability and scaling

- SQS decouples GitHub event bursts from review execution.
- SQS DLQ captures poison events and repeated failures.
- Idempotency key prevents duplicate review for the same PR head SHA.
- AgentCore Runtime scales agent sessions independently from MCP service replicas.
- GitHub MCP is a horizontally scalable stateless service.
- Analysis worker is per-review and ephemeral; scale by queue depth and account quotas.
- Cancel/supersede an older review when a newer PR head SHA arrives.
- Publish results only if the reviewed SHA is still the current PR head.


## 6. MCP hosting alternatives

See `MCP_HOSTING_OPTIONS.md` for the decision matrix, pricing drivers and environment configuration. The agent code uses a transport adapter so the Strands review workflow is not coupled to EKS or AgentCore Runtime hosting.
