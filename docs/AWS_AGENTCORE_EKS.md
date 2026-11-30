# AWS deployment: AgentCore Runtime + EKS-hosted MCP services

This runbook uses Amazon Bedrock AgentCore Runtime for the Strands agent and Amazon EKS for the remote MCP services. The AgentCore agent uses Streamable HTTP to connect to private MCP endpoints.

## 1. Target topology

```mermaid
flowchart TB
  subgraph AWS[Customer AWS account / VPC]
    subgraph AGC[Amazon Bedrock AgentCore Runtime]
      A[Strands Agent container\nHTTP :8080 /invocations]
    end
    subgraph VPC[VPC private subnets across 2+ AZs]
      LATTICE[Internal ALB + private MCP router]
      subgraph EKS[Private EKS cluster]
        G[GitHub MCP Deployment\n2+ replicas]
        ROUTE[Review-ID router/controller]
        JOB[Ephemeral analysis MCP Job\none Job per PR SHA]
      end
      SQS[SQS + DLQ]
      WH[Webhook API]
      ORCH[Review orchestrator]
      S3[S3 encrypted snapshots]
      PUB[PR Publisher]
    end
  end
  GH[GitHub] --> WH --> SQS --> ORCH
  ORCH --> S3
  ORCH --> JOB
  ORCH --> A
  A <-->|Streamable HTTP| LATTICE
  LATTICE --> G
  LATTICE --> ROUTE --> JOB
  G --> GH
  A --> BR[Amazon Bedrock]
  ORCH --> PUB --> GH
```

## 2. Prerequisites

- AWS account and region with AgentCore Runtime and desired Bedrock model availability.
- VPC with at least two private subnets in supported Availability Zones.
- Private EKS cluster with managed node groups or Fargate profiles, private API endpoint and cluster logging.
- ECR repositories for agent and MCP images.
- SQS queue + DLQ, S3 bucket, KMS key, Secrets Manager secrets.
- GitHub App installed only on approved repositories.
- internal load balancer/router/configuration or a private internal load balancer/router that AgentCore VPC connectivity can reach.
- Kubernetes NetworkPolicy support (for example, VPC CNI network policy or a supported CNI).

## 3. Build and push images

Build from the repository root:

```bash
docker buildx build --platform linux/arm64 -f deploy/docker/Dockerfile.agent -t code-review-agent:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.mcp -t code-review-github-mcp:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.analysis -t code-review-analysis:1.0.0 --load .
```

Authenticate to ECR and push immutable tags:

```bash
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"

docker tag code-review-agent:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-agent:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-agent:1.0.0"

docker tag code-review-github-mcp:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-github-mcp:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-github-mcp:1.0.0"

docker tag code-review-analysis:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-analysis:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-analysis:1.0.0"
```

Use immutable ECR tags and preferably deploy by digest. Scan images before promotion.

## 4. Deploy AgentCore Runtime

The included `agentcore_app.py` is an HTTP-protocol AgentCore runtime application:
- Port `8080`.
- `GET /ping`.
- `POST /invocations`.
- Strands uses `mcp_transport.py` to connect to remote MCP. EKS mode uses a private HTTPS URL and bearer token; AgentCore MCP mode uses a Runtime ARN and OAuth client credentials. See `MCP_HOSTING_OPTIONS.md`.

Install and configure the AgentCore starter toolkit using the current AWS getting-started guide. A typical workflow is:

```bash
pip install bedrock-agentcore-starter-toolkit
agentcore configure --entrypoint agentcore_app.py
agentcore launch
```

The exact generated configuration and CLI flags can vary by toolkit version; review the generated runtime configuration before deployment. For container deployment, point the runtime artifact at the agent image in ECR and configure the runtime protocol as HTTP.

Configure:
- AgentCore execution role with `bedrock:InvokeModel` / required model actions for the selected model.
- CloudWatch log permissions.
- `secretsmanager:GetSecretValue` for only the separate per-service per-service MCP client credentialss.
- VPC network configuration using two or more private subnets and a dedicated security group.
- Runtime environment variables: `AWS_REGION`, `BEDROCK_MODEL_ID`, `GITHUB_MCP_URL`, `ANALYSIS_MCP_ROUTER_URL`, `ANALYSIS_MCP_ALLOWED_HOSTS`, `GITHUB_ALLOWED_REPOS`.
- Never add the GitHub App private key to the AgentCore runtime.

AgentCore Runtime uses its HTTP protocol for the Strands agent. Do not configure the agent runtime itself as MCP unless you intentionally want the agent to be an MCP server. Here it is an HTTP-invoked agent calling external MCP tools.

## 5. Private connectivity from AgentCore to EKS MCP

Preferred private patterns:

### Pattern A — AgentCore Runtime VPC connectivity + internal load balancer

1. Enable VPC connectivity for AgentCore Runtime using at least two private subnets in supported Availability Zones and a dedicated security group.
2. Deploy the MCP router behind an internal ALB/NLB in the same VPC or a connected VPC with a supported routing path.
3. Allow inbound TCP 443 on the load-balancer security group only from the AgentCore Runtime VPC ENI security group.
4. Configure private DNS and TLS certificates for the router hostname.
5. Configure the router to forward `/github/mcp` to the GitHub MCP service and `/reviews/{review_id}/mcp` to the matching ephemeral analysis worker.

This gives AgentCore Runtime private connectivity to the EKS-hosted MCP endpoint through its VPC ENIs without making it internet-facing.

### Pattern B — Internal load balancer

This is the baseline design: use an internal ALB/NLB and tightly scoped security groups. AgentCore Runtime VPC connectivity creates ENIs in the configured subnets, which can reach private VPC resources. Validate subnet/AZ support and routing in the selected region. Do not create an internet-facing load balancer for MCP.

## 6. Deploy GitHub MCP as a long-lived EKS service

The GitHub MCP service is stateless and can have multiple replicas. It:
- Mints short-lived GitHub App installation tokens scoped to one repo.
- Exposes only repository/PR read tools.
- Has egress only to GitHub API through an egress proxy/NAT allowlist.
- Reads its GitHub App private key from Secrets Manager through Secrets Store CSI Driver or a dedicated token broker.
- Does not share its private key or installation token with the Strands agent.

Create a Kubernetes Secret or CSI-mounted file for the GitHub App credentials. Avoid committing secrets into Helm values or ConfigMaps. Use IRSA/Pod Identity only for the narrow secret read if required; the analysis sandbox must not inherit that service account.

The supplied Helm chart deploys the long-lived GitHub MCP service only. Build and deploy the analysis worker from `Dockerfile.analysis` using the per-review Job template. Review the chart, configure private ingress, add the required ConfigMap and secrets, and apply:

```bash
helm upgrade --install code-review deploy/helm/code-review \
  --namespace code-review --create-namespace \
  --set image.repository="$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-mcp" \
  --set image.tag="1.0.0"
```

Do not expose the Kubernetes Service publicly.

## 7. Per-review analysis MCP Job

Do not run the analysis MCP server as a shared multi-repository deployment. The controller should create one worker per review:

- Generate a unique `review_id`.
- Download the exact commit archive to an encrypted S3 object.
- Verify archive SHA/commit metadata.
- Materialize it into a per-review EBS/EFS/PVC workspace.
- Mount `/workspace/repository` read-only into one Job.
- Start `python -m mcp_servers.analysis_server` on port 8102, `/mcp`.
- Register a route `/reviews/{review_id}/mcp` on the internal router to that Job's Service.
- Send the review ID and exact SHA to AgentCore Runtime.
- Destroy the Job, Service, route and workspace after result validation.

Use `deploy/k8s/review-analysis-job.yaml` as the Job + Service template; the orchestrator renders the review ID, image digest and read-only source PVC name. A Kubernetes Job should have:
- `restartPolicy: Never`, `backoffLimit: 0`, `activeDeadlineSeconds`.
- non-root UID, read-only root FS, `allowPrivilegeEscalation: false`, drop ALL capabilities, seccomp RuntimeDefault.
- memory/CPU requests and limits, ephemeral storage limit and PID limits.
- no service-account token (`automountServiceAccountToken: false`).
- no AWS Pod Identity/IRSA.
- default-deny NetworkPolicy; allow only inbound from the MCP router.
- read-only source mount; no Docker socket, hostPath, host namespaces or privileged mode.
- optional RuntimeClass for gVisor/Kata where supported and tested.

The repository includes `deploy/k8s/namespace.yaml` and a default-deny policy starter. The dynamic Job controller and review-ID router are infrastructure-specific and must be implemented in your platform layer. The analysis image is `code-review-analysis`, not the GitHub MCP image.

## 8. Agent invocation

The orchestrator calls the AgentCore Runtime invocation endpoint using the AWS SDK or the AgentCore SDK, with a payload similar to:

```json
{
  "review_id": "b8c2d7f2-2c83-4e9f-9a01-123456789abc",
  "owner": "my-org",
  "repo": "my-python-service",
  "pr_number": 123,
  "head_sha": "40-character-git-commit-sha"
}
```

The AgentCore agent derives the analysis MCP URL from a fixed, operator-configured router hostname and the validated UUID. The request cannot supply an arbitrary URL, preventing an SSRF-style tool endpoint override.

## 9. VPC endpoints and egress

For isolated AgentCore VPC connectivity, review the current AWS list of required endpoints. Container-based AgentCore Runtime deployments commonly need ECR API, ECR Docker, S3 gateway endpoint for image layers, and CloudWatch Logs. Add Bedrock runtime, Secrets Manager, SQS and other endpoints required by your exact execution path.

The analysis Job has no internet egress. Pre-populate scanner vulnerability databases from an approved internal mirror or bake a vetted database snapshot into the scanner image; do not open unrestricted egress just so Trivy/pip-audit can download databases at runtime. The GitHub MCP service uses controlled egress to GitHub. AgentCore Runtime reaches only the MCP router and required AWS services.

## 10. Verify

- AgentCore runtime status is READY.
- `/ping` returns Healthy.
- MCP router DNS resolves from AgentCore VPC connectivity.
- `MCPClient` can list tools from both MCP servers.
- GitHub MCP can read an allowlisted PR but cannot write.
- Analysis MCP can read only its mounted source.
- A stale SHA is rejected.
- Job cleanup occurs after success, timeout and failure.
- No public endpoint exposes MCP.


## MCP hosting note

The dedicated namespace is an organizational boundary, not a cost-saving mechanism by itself. Use a dedicated tainted worker node pool/Karpenter NodePool for review Jobs, and avoid a permanently provisioned minimum node count unless PR review latency requires it. Keep the GitHub and analysis MCP facade Deployments small and separate from the per-review Job Pods. For an AgentCore-hosted MCP alternative and the required review-aware analysis facade, see `MCP_HOSTING_OPTIONS.md`.
