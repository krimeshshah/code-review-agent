# AWS deployment guide — Strands + MCP enterprise code review

This is a deployment runbook for the reference framework. It is intentionally explicit about which code is supplied and which platform-specific control-plane components must still be implemented.

## 1. Recommended deployment target

For an organization already operating EKS:

- Amazon Bedrock AgentCore Runtime hosts the Strands agent using the HTTP protocol.
- GitHub MCP runs as a small private EKS Deployment/Service, or as an AgentCore Runtime configured with the MCP protocol.
- Analysis MCP is a review-aware facade/router. It dispatches to one ephemeral EKS Job per PR review, or one ECS Fargate task per review.
- SQS buffers GitHub PR events; Step Functions (or an equivalent orchestrator) drives the workflow.
- A separate publisher identity posts validated review findings. It is not part of the read-only agent.

Do not create a permanent EKS cluster solely for this framework if you do not already operate one. Compare AgentCore Runtime consumption with the fully loaded cost of EKS worker capacity, networking, load balancers and operations.

## 2. Components supplied versus platform work remaining

| Capability | In this repository | Required AWS/platform work |
|---|---|---|
| Strands AgentCore HTTP app | `agentcore_app.py` | Create Runtime, execution role, model access, VPC and environment config |
| MCP client adapter | `mcp_transport.py` | Configure reachable endpoint, auth provider and secret ARNs |
| GitHub read-only MCP | `mcp_servers/github_server.py` | Create/install GitHub App, store private key, deploy private endpoint |
| Analysis worker MCP | `mcp_servers/analysis_server.py` | Build image, provision one workspace/Job per review, secure router |
| Webhook receiver | `api/main.py` | Deploy API, Secrets Manager, SQS IAM, API Gateway/ALB, idempotency and allowlists |
| EKS chart/Job template | `deploy/helm`, `deploy/k8s` | Review and adapt values, ingress, autoscaling, network policies, controller |
| SQS consumer/orchestrator | Not implemented | Implement Step Functions + Lambda/ECS/EKS controller and retries |
| Review-aware MCP router/controller | Not implemented | Map review ID to isolated worker and enforce caller/review authorization |
| PR publisher | Not implemented | Separate GitHub App/service, schema and SHA validation |
| Terraform/CDK | Not included as a complete stack | Provision account-specific VPC, EKS, AgentCore, SQS, IAM, KMS, Secrets, ECR and logs |

The repository is a reference scaffold, not an end-to-end one-click AWS installer. Do not represent the missing orchestrator, review router or publisher as deployed functionality.

## 3. Prerequisites and decisions

Before provisioning:

1. Select AWS account and region. Confirm AgentCore Runtime and the desired Bedrock model are available there.
2. Choose MCP hosting independently for GitHub and Analysis: `eks` or `agentcore`.
3. Choose the analysis worker platform: EKS Job or ECS Fargate standalone task.
4. Identify an existing VPC or create one with private subnets across at least two AZs.
5. Decide whether API Gateway fronts the webhook API using a supported private integration/VPC Link, or whether an HTTPS public ALB is used.
6. Create a GitHub App for read-only repository access and install it only on allowlisted repositories.
7. Establish an approved container registry, image scanning and immutable image promotion process.

## 4. Provision AWS foundations

Create or select:

- VPC with private subnets in at least two Availability Zones.
- Private EKS cluster and dedicated review worker node pool if choosing EKS Jobs; or ECS cluster/capacity configuration if choosing Fargate.
- ECR repositories for agent, GitHub MCP, analysis worker and webhook images.
- SQS review queue and dead-letter queue with encryption, retention and redrive policy.
- S3 bucket for immutable source snapshots and review reports, with SSE-KMS, block-public-access and lifecycle expiration.
- Secrets Manager secrets for webhook secret, GitHub App private key, MCP bearer/OAuth credentials and any required API credentials.
- KMS key policies, CloudWatch log groups, alarms and audit trail.
- DynamoDB table for webhook delivery idempotency and review state if using the recommended control plane.

Use VPC endpoints for AWS services where appropriate. Plan NAT/egress costs deliberately. The analysis sandbox should not have unrestricted internet egress.

## 5. Create the GitHub App

Create a GitHub App dedicated to code-review read access. Grant only what is required by the GitHub MCP implementation:

- Repository metadata: read.
- Contents: read.
- Pull requests: read.

Install it only on approved repositories. Store the App private key in Secrets Manager. The GitHub MCP service reads the private key and mints short-lived installation tokens scoped to a single repository. The Strands agent must never receive the private key or installation token.

The local `GITHUB_READ_TOKEN` fallback must be disabled in production. Consider a separate, different GitHub App for PR comment publishing; it should have only the narrowly required review/comment/check permissions and must not have contents-write, workflow-write, merge or deployment permissions.

## 6. Build, scan and push images

From the repository root, build for the architecture supported by the selected runtime/cluster:

```bash
docker buildx build --platform linux/arm64 -f deploy/docker/Dockerfile.agent -t code-review-agent:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.mcp -t code-review-github-mcp:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.analysis -t code-review-analysis:1.0.0 --load .
docker buildx build --platform linux/amd64 -f deploy/docker/Dockerfile.webhook -t code-review-webhook:1.0.0 --load .
```

Scan the images, sign/provenance-attest them according to your organization policy, push to ECR and deploy by immutable digest. The agent image includes the `skills/` directory.

Example ECR login:

```bash
export AWS_REGION=ap-south-2
export ACCOUNT_ID=123456789012
aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin "$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
```

Create the repositories first, tag each image with its ECR URI, and push. Do not use mutable `latest` in production.

## 7. Deploy the GitHub MCP service on EKS (if selected)

1. Create a dedicated namespace, for example `code-review-system`.
2. Deploy the GitHub MCP image using the Helm chart as a starting point. Review the chart templates and values before applying; configure the correct image repository/tag/digest, port, replicas, probes, security context and resource requests/limits.
3. Configure the MCP bearer-token verifier. The current FastMCP example uses `StaticTokenVerifier`; replace it with short-lived OAuth/JWT or mTLS-backed service identity and automated rotation before production.
4. Mount the GitHub App private key from Secrets Manager using a dedicated workload identity and Secrets Store CSI Driver or a token-broker service. Do not put it in ConfigMaps, Helm values or the Strands agent environment.
5. Expose only through an internal HTTPS ALB/NLB or private service-mesh endpoint. Do not create a public MCP endpoint.
6. Restrict egress to GitHub API and required AWS endpoints. Use NetworkPolicy and security groups for pods where supported.
7. Configure `GITHUB_ALLOWED_REPOS` with an explicit allowlist.

The supplied Helm chart is a starting point, not a complete production chart. Review all templates and add your ingress/router, autoscaling and secret mounts before release.

## 8. Deploy the analysis execution worker

The included `analysis_server.py` is a fixed-workspace worker-side MCP server. It must not be deployed as one shared server that can read multiple repositories.

For EKS Jobs:

1. The orchestrator downloads the exact PR head commit as an immutable archive to S3.
2. Verify the commit SHA and archive metadata.
3. Materialize the snapshot into a per-review volume/workspace.
4. Create a Job using `deploy/k8s/review-analysis-job.yaml`, with a unique review ID, immutable image digest and one read-only workspace.
5. Use `automountServiceAccountToken: false`, no IRSA/Pod Identity, no Docker socket, no hostPath, no privileged mode, non-root UID, read-only root filesystem, dropped capabilities, seccomp RuntimeDefault, CPU/memory/ephemeral-storage limits and a deadline.
6. Apply default-deny network policy. Permit only required traffic from the MCP router; block internet egress and access to the Kubernetes API, metadata endpoints and unrelated services.
7. Register `/reviews/{review_id}/mcp` to the Job's Service in a private router. Validate the review ID, caller identity and review-to-worker mapping on every request.
8. Remove the Job, Service, route and workspace after success, failure or timeout.

The Job template and basic policies are supplied, but the controller that creates the Job, router registration and cleanup lifecycle are not implemented in this repository.

For ECS Fargate, use `RunTask` for one task per review with a dedicated task role (ideally no AWS permissions), read-only source mount, restricted networking, resource limits and explicit cleanup. A lightweight MCP facade should remain the stable endpoint and dispatch to the task; do not assume a one-shot task is automatically a stable MCP service.

## 9. Deploy the Strands agent to AgentCore Runtime

The agent application is an HTTP AgentCore Runtime app, not an MCP server. It exposes `/ping` and `/invocations` and uses `mcp_transport.py` to connect to remote MCP servers.

1. Configure the AgentCore Runtime execution role with only required Bedrock model invocation, CloudWatch logging and specific Secrets Manager read permissions.
2. Never attach GitHub App private-key access or repository-write permissions to the agent role.
3. Build/push the agent image, including `skills/`.
4. Create an AgentCore Runtime using the HTTP protocol and the selected container image. Configure supported VPC connectivity using private subnets and a dedicated security group if MCP endpoints are private.
5. Configure environment variables: `AWS_REGION`, `BEDROCK_MODEL_ID`, `GITHUB_ALLOWED_REPOS`, `GITHUB_MCP_HOSTING`, `ANALYSIS_MCP_HOSTING`, endpoint/runtime identifiers, and secret ARNs.
6. Configure private DNS/TLS and security-group rules from AgentCore Runtime VPC connectivity to the MCP router.
7. Verify Runtime readiness and `/ping`, then test `/invocations` with a known review ID and matching workspace SHA.

For AgentCore-hosted MCP, create a separate AgentCore Runtime configured with the MCP protocol and an appropriate JWT authorizer. Configure OAuth client credentials in the Strands agent and use `GITHUB_MCP_HOSTING=agentcore` and/or `ANALYSIS_MCP_HOSTING=agentcore`. The analysis MCP Runtime must be a review-aware facade that dispatches to the correct isolated worker; the fixed-workspace server is not that facade.

AgentCore CLI/toolkit configuration evolves. Follow the current AWS AgentCore deployment documentation and verify generated runtime protocol, container port, health path, VPC settings and auth configuration rather than copying stale CLI flags blindly.

## 10. Deploy the webhook API

The webhook API is a separate FastAPI service. It validates `X-Hub-Signature-256` using the shared secret and enqueues a minimal event to SQS.

1. Store the GitHub webhook secret in Secrets Manager.
2. Deploy the webhook image to EKS or another supported compute target.
3. Give its workload identity permission to read only the webhook secret and send messages only to the review queue.
4. Expose `/webhooks/github` over HTTPS through API Gateway with a supported private integration/VPC Link to an internal load balancer, or through an HTTPS public ALB.
5. Configure the GitHub repository/organization webhook Payload URL to the public HTTPS endpoint ending in `/webhooks/github`, content type `application/json`, and the same secret value.
6. Preserve the raw request body and `X-Hub-Signature-256` header through API Gateway. Do not transform/re-serialize the payload before HMAC validation.
7. Configure only the `pull_request` event and actions `opened`, `reopened`, `synchronize` in the application filter.
8. Add production hardening before rollout: `X-GitHub-Delivery` idempotency in DynamoDB, repository and installation allowlisting, payload-size limits, rate controls, structured audit logs, and secret rotation.

The sample API currently sends an SQS message directly and does not yet implement delivery-ID idempotency or repository/installation allowlisting. Add those controls before production.

## 11. Implement the missing orchestration control plane

This is a required integration layer, not optional glue. A recommended Step Functions workflow:

1. Consume SQS message and claim idempotency key in DynamoDB.
2. Verify repository allowlist, GitHub App installation mapping and PR action.
3. Re-fetch PR metadata and verify the head SHA has not changed.
4. Download the exact commit snapshot and store it encrypted in S3.
5. Provision the per-review EKS Job or ECS task and register the private MCP route.
6. Invoke AgentCore Runtime with `review_id`, `owner`, `repo`, `pr_number`, and the 40-character `head_sha`.
7. Validate structured report schema, evidence and file/line references.
8. Re-fetch PR head SHA. If it changed, mark the result stale and do not publish.
9. Call the separate PR publisher identity, which posts only permitted review feedback.
10. Clean up worker, route, workspace and temporary artifacts; retain only approved audit/report data.
11. Use bounded retries, timeouts, DLQ and manual redrive. Ensure cleanup runs on both success and failure.

The workflow should be idempotent across webhook retries and SQS duplicate deliveries. The same `review_id` must not cause duplicate publishing.

## 12. IAM and security boundaries

Use `docs/IAM_POLICIES.md` and `docs/SECURITY_MODEL.md` as starting points, then adapt and test policies in your account. Separate identities for webhook, orchestrator, AgentCore agent, GitHub MCP, analysis worker and PR publisher. The analysis worker must not inherit the agent or orchestrator role. The reviewer is read-only. No component in the reviewer path should have production deployment permissions.

Use short-lived credentials, Secrets Manager rotation, KMS encryption, TLS for MCP, private endpoints, default-deny network policies, image scanning/signing, audit logging and retention controls. Treat all repository content and tool output as untrusted prompt-injection-capable data.

## 13. End-to-end verification checklist

- [ ] GitHub webhook signature validates; invalid signatures return 401.
- [ ] Duplicate delivery IDs are deduplicated by the production implementation.
- [ ] Only approved repositories and installations are accepted.
- [ ] SQS queue and DLQ behavior tested.
- [ ] Step Functions handles retries, timeouts, stale PR SHA and cleanup.
- [ ] AgentCore Runtime is ready and can invoke the configured Bedrock model.
- [ ] AgentCore can reach private MCP endpoints over TLS.
- [ ] MCP authentication rejects invalid/expired credentials.
- [ ] GitHub MCP cannot write repository contents or workflows.
- [ ] Each analysis worker sees only one immutable source snapshot.
- [ ] Analysis worker cannot access node credentials, Kubernetes API, metadata endpoint or production AWS resources.
- [ ] Prompt-injection tests do not cause secret disclosure or tool privilege escalation.
- [ ] Publisher rejects stale SHA and cannot merge, commit, change workflows or deploy.
- [ ] Worker cleanup occurs on success, failure, cancellation and timeout.
- [ ] CloudWatch logs/metrics and security audit events are available.

## 14. Existing detailed runbooks

- `AWS_AGENTCORE_EKS.md` — EKS MCP services and per-review Jobs.
- `AWS_AGENTCORE_FARGATE.md` — Fargate hosting and per-review task alternative.
- `MCP_HOSTING_OPTIONS.md` — EKS vs AgentCore MCP hosting decision.
- `ARCHITECTURE.md` — component design and trust boundaries.
- `SECURITY_MODEL.md` and `IAM_POLICIES.md` — security and IAM.
- `OPERATIONS.md` — observability and operational practices.
