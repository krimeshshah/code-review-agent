# AWS deployment: AgentCore Runtime + ECS Fargate MCP services

This option uses Amazon Bedrock AgentCore Runtime for the Strands agent and Amazon ECS Fargate for MCP-facing services and/or disposable analysis tasks. For intermittent PR reviews, prefer a stable lightweight MCP facade plus one standalone Fargate analysis task per review rather than relying on a newly started task to be immediately routable as an MCP endpoint.

## 1. Target topology

```mermaid
flowchart TB
  GH[GitHub PR] --> WH[Webhook API]
  WH --> Q[SQS + DLQ]
  Q --> ORCH[Review Orchestrator]
  ORCH --> SNAP[Encrypted S3 / EFS snapshot]
  ORCH -->|RunTask| TASK[One Fargate analysis MCP task per review]
  ORCH --> AC[AgentCore Runtime - Strands]
  AC <-->|Streamable HTTP| GW[Private MCP router / internal ALB]
  GW --> GH_MCP[GitHub MCP Fargate Service]
  GW --> TASK
  GH_MCP --> GAPI[GitHub API]
  TASK --> SCAN[Read-only scanners]
  AC --> BR[Amazon Bedrock]
  AC --> ORCH
  ORCH --> PUB[Separate PR publisher]
  PUB --> GH
```

## 2. Services

| Service | Compute | Lifecycle |
|---|---|---|
| Webhook API | ECS Fargate service or API Gateway + Lambda | Long-lived |
| SQS consumer/orchestrator | ECS service, Lambda or Step Functions | Long-lived / event-driven |
| GitHub MCP | ECS Fargate service in private subnets | Long-lived, stateless, 2+ tasks |
| Analysis MCP | ECS Fargate task | One task per review, destroyed after completion |
| Strands agent | Amazon Bedrock AgentCore Runtime | Managed runtime |
| PR publisher | ECS Fargate service or Lambda | Separate identity and deployment |

## 3. Build and publish images

Build the AgentCore runtime image for the architecture required by the selected AgentCore container deployment (verify the current runtime contract; use linux/arm64 where required). Build the Fargate MCP/scanner images for the task CPU architecture; the supplied scanner binary downloads target amd64. Example:

```bash
docker buildx build --platform linux/arm64 -f deploy/docker/Dockerfile.agent -t code-review-agent:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.mcp -t code-review-github-mcp:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.analysis -t code-review-analysis:1.0.0 --load .
```

Push the images to ECR using immutable tags/digests. Enable ECR image scanning and restrict image push permissions to the CI pipeline:

```bash
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"

for name in code-review-agent code-review-github-mcp code-review-analysis; do
  aws ecr create-repository --repository-name "$name" --image-tag-mutability IMMUTABLE 2>/dev/null || true
done

docker tag code-review-agent:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-agent:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-agent:1.0.0"
docker tag code-review-github-mcp:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-github-mcp:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-github-mcp:1.0.0"
docker tag code-review-analysis:1.0.0 "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-analysis:1.0.0"
docker push "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/code-review-analysis:1.0.0"
```

## 4. AgentCore Runtime

Deploy `agentcore_app.py` as an HTTP-protocol AgentCore Runtime application, port 8080 with `/ping` and `/invocations`.

Configure:
- Model invocation permissions on the AgentCore execution role.
- CloudWatch logging and OpenTelemetry.
- VPC connectivity with private subnets and dedicated security group.
- AgentCore Runtime VPC connectivity to private subnets; internal MCP router is reachable through its VPC ENIs.
- Secrets Manager access only for the per-service MCP client credentials; the runtime reads the two secret ARNs configured in environment variables.
- No GitHub App private key and no deployment role in the AgentCore runtime.

See `AWS_AGENTCORE_EKS.md` sections 4–5 for the AgentCore setup and private VPC connectivity sequence.

## 5. Long-lived GitHub MCP Fargate service

Run the GitHub MCP container as an ECS service:
- Desired count at least 2 across AZs.
- Private subnets; no public IP.
- Internal NLB/ALB and private router; optionally use another private service-network pattern only after validating AgentCore Runtime support.
- Task role reads only the GitHub App private-key secret (or calls the token broker).
- Egress restricted to GitHub API via controlled NAT/firewall/proxy.
- App installation token scoped to one repo and read-only contents/PR/metadata.
- No repository-write or deployment permission.

Use ECS Service Connect or Cloud Map for service discovery inside the VPC. If AgentCore connects through the AgentCore Runtime VPC ENIs, expose the internal service through the supported private resource configuration.

## 6. One Fargate analysis task per PR

The orchestrator starts an isolated task for each review with `ecs:RunTask`.

### Source snapshot

Preferred approach:
1. Orchestrator fetches the exact commit via GitHub App.
2. It stores an encrypted archive under a unique S3 key or writes it to a per-review EFS access point.
3. It verifies the expected commit SHA.
4. It materializes the snapshot into the task's workspace.
5. The source is mounted read-only at `/workspace/repository`.

Avoid giving the analysis task broad S3 permissions. Ideally the orchestrator prepares the volume and the analysis task receives no task role. If the task must fetch the archive itself, use a dedicated role restricted to one exact review prefix and treat that role as part of the sandbox threat model.

### Fargate task security

- Private subnet, no public IP.
- One task per PR review.
- `readonlyRootFilesystem` where supported by the task definition/runtime.
- Non-root container user.
- Drop Linux capabilities and disallow privilege escalation.
- CPU/memory/ephemeral-storage limits and task timeout.
- No task role if source is pre-mounted; execution role only for image pull/log delivery.
- No Docker socket, host mounts, kubeconfig or production credentials.
- No internet egress; allow only the internal MCP router if needed. Pre-populate scanner vulnerability databases from an approved internal mirror or bake a vetted database snapshot into the scanner image; do not open unrestricted egress just so Trivy/pip-audit can download databases at runtime.
- Destroy task after review and delete per-review source data per retention policy.

### Private routing to a short-lived task

The Strands agent uses a stable private router hostname with a review-specific path:

```text
https://analysis-router.internal.example.com/reviews/{review_id}/mcp
```

The router maps that path to the matching Fargate task's private IP/port 8102 and rewrites the path to `/mcp`. The orchestrator creates the mapping after the task passes its health check and removes it when the task stops.

This router is a required control-plane component. Do not pass arbitrary user-supplied MCP URLs to the agent. The agent validates the router hostname against `ANALYSIS_MCP_ALLOWED_HOSTS` and derives only the review path from a UUID.

## 7. ECS task definition outline

The following is a design outline; inject image digest, secret ARNs, log group and workspace volume through IaC:

```json
{
  "family": "code-review-analysis-worker",
  "networkMode": "awsvpc",
  "requiresCompatibilities": ["FARGATE"],
  "cpu": "2048",
  "memory": "4096",
  "executionRoleArn": "arn:aws:iam::ACCOUNT:role/code-review-task-execution",
  "containerDefinitions": [
    {
      "name": "analysis-mcp",
      "image": "ACCOUNT.dkr.ecr.REGION.amazonaws.com/code-review-mcp@sha256:IMAGE_DIGEST",
      "essential": true,
      "command": ["python", "-m", "mcp_servers.analysis_server"],
      "portMappings": [{"containerPort": 8102, "protocol": "tcp"}],
      "environment": [
        {"name": "PORT", "value": "8102"},
        {"name": "REVIEW_WORKSPACE", "value": "/workspace/repository"}
      ],
      "readonlyRootFilesystem": true,
      "user": "10001",
      "secrets": [
        {"name": "MCP_AUTH_TOKEN", "valueFrom": "arn:aws:secretsmanager:REGION:ACCOUNT:secret:analysis-mcp-token"}
      ],
      "mountPoints": [
        {"sourceVolume": "review-source", "containerPath": "/workspace/repository", "readOnly": true}
      ],
      "logConfiguration": {
        "logDriver": "awslogs",
        "options": {
          "awslogs-group": "/aws/ecs/code-review-analysis",
          "awslogs-region": "REGION",
          "awslogs-stream-prefix": "review"
        }
      }
    }
  ],
  "volumes": [
    {
      "name": "review-source",
      "efsVolumeConfiguration": {
        "fileSystemId": "fs-REPLACE",
        "rootDirectory": "/",
        "transitEncryption": "ENABLED",
        "authorizationConfig": {
          "accessPointId": "fsap-REPLACE",
          "iam": "ENABLED"
        }
      }
    }
  ]
}
```

This is a template, not a directly deployable task definition. Configure the EFS access point root directory as `/reviews/{review_id}` with the required POSIX identity; when using an EFS access point, set the task volume `rootDirectory` to `/` or omit it. Ensure the source mount is read-only in the container. Ensure the source mount is read-only in the container and the EFS access point is scoped to one review.

## 8. Private connectivity

- AgentCore Runtime VPC connectivity uses private subnets and dedicated security groups.
- Use AgentCore Runtime VPC connectivity and a private internal load balancer/router. VPC Lattice is optional only where your chosen AgentCore primitive and network path explicitly support it; do not assume Gateway private-egress support is identical to Runtime VPC connectivity.
- The router can reach GitHub MCP service and per-review Fargate task endpoints on only the required ports.
- Use security groups to restrict task ingress to the router security group.
- No public load balancer for MCP.
- Use VPC endpoints for ECR, S3, CloudWatch Logs, Secrets Manager, SQS and Bedrock as required by your network design.
- Use NAT only for the GitHub MCP controlled egress path if GitHub API access cannot be handled through an approved egress proxy.

## 9. Scaling and lifecycle

- Scale the GitHub MCP ECS service based on CPU, memory and request rate.
- Scale the SQS consumer by queue depth and age of oldest message.
- Start one analysis task per review; cap concurrent tasks and per-repository concurrency.
- Use a task timeout and ensure cleanup in a `finally` path and an independent TTL janitor.
- If a new commit arrives, cancel/supersede the older task.
- Send failed reviews to DLQ after bounded retries.
- Store review state in DynamoDB with an idempotency key.

## 10. When to choose Fargate vs EKS

| Consideration | ECS Fargate | EKS |
|---|---|---|
| Operational overhead | Lower | Higher |
| Per-review isolation | One task per review | One Job/Pod per review |
| Existing Kubernetes platform | Not required | Reuses platform |
| Network policy | Security groups / VPC controls | NetworkPolicy + security groups |
| Dynamic service routing | Internal router / Cloud Map | Service/Ingress/router controller |
| Custom sandbox runtime | More constrained | More choices, depending on node/runtime |
| Best fit | Dedicated service with simpler ops | Platform standardizes on Kubernetes |

For this use case, Fargate is the simpler starting point unless you already have a mature EKS platform with admission controls, network policies and sandboxed runtime classes.


## MCP hosting alternative

The MCP endpoints can also be deployed as separate AgentCore Runtime resources configured with protocol `MCP`. This removes the always-on ECS MCP service, but the analysis endpoint must remain a review-aware facade that delegates to an isolated Fargate task. Compare the per-second AgentCore Runtime CPU/memory charge with the Fargate task duration and any always-on ECS service capacity. See `MCP_HOSTING_OPTIONS.md`.
