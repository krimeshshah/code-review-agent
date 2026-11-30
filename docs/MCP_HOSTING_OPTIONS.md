# MCP hosting decision: EKS versus AgentCore Runtime

## Executive recommendation

For an organisation that already operates EKS for application microservices, use the existing EKS cluster for the **MCP control-plane services**, but keep repository analysis workers ephemeral and isolated. Put the MCP services in a dedicated namespace and use a dedicated, tainted, cost-optimised node pool (or Karpenter NodePool) only if its minimum/idle capacity is justified by measured demand.

Use AgentCore Runtime for an MCP server when its usage is intermittent, you want managed per-session isolation and scale-to-zero behaviour, and the runtime's per-second active CPU/memory billing is cheaper than maintaining EKS capacity for that service. Do not assume AgentCore is automatically cheaper: compare the actual utilisation profile, memory footprint, session duration, cold-start tolerance, networking and authentication requirements.

**Recommended starting topology:**

- Strands agent: AgentCore Runtime, HTTP protocol.
- GitHub MCP: existing EKS namespace if shared by other platform services, or AgentCore Runtime MCP if very low/irregular usage.
- Analysis MCP: a stable MCP facade/control endpoint. It provisions or addresses a per-review analysis worker; it must not become a shared execution sandbox.
- Analysis worker: ephemeral EKS Job on a dedicated node pool (preferred if EKS capacity is already available), or ECS Fargate standalone task if you want stronger per-task infrastructure separation and no Kubernetes dependency.

## The two hosting options

### Option 1 — MCP services and ephemeral Jobs on existing EKS

```text
AgentCore Strands runtime
       |
       | private Streamable HTTP
       v
Internal ALB / private ingress
       |
       +--> code-review namespace
              +--> github-mcp Deployment (small, stateless)
              +--> analysis-mcp facade Deployment (small, stateless)
              +--> review Job controller
                       |
                       +--> one Kubernetes Job per review
                             dedicated node pool / taints / quotas
                             read-only source snapshot
                             scanners; no production credentials
```

Design details:

- Keep the MCP API service separate from the scanner process. The MCP service is a control-plane endpoint; a review Job is disposable data-plane compute.
- Use a dedicated namespace, ResourceQuota, LimitRange, Pod Security Admission `restricted`, NetworkPolicies, dedicated ServiceAccounts and IRSA only where required.
- Use taints/tolerations and node affinity to keep untrusted review Jobs away from application nodes. Use Karpenter or Cluster Autoscaler to scale the worker pool; configure consolidation/scale-to-zero where operationally supported.
- Do not set a non-zero minimum node count solely for PR review unless startup latency requires it. If no spare node is available, Job startup includes node provisioning and image pull time.
- The MCP facade should accept a validated `review_id`; it must map that ID to a controller-owned Job/workspace, never accept an arbitrary path, namespace, pod name or URL from the model.
- The review Job should have no AWS role by default, no GitHub token, no Docker socket, no kubeconfig, no host mounts and no internet egress. Source is a read-only snapshot of the exact head SHA.

This is the best operational fit when the organisation already has EKS expertise, shared observability, cluster security controls and enough spare capacity.

### Option 2 — MCP servers on AgentCore Runtime

AgentCore Runtime can host an MCP server directly. Set the Runtime protocol to `MCP`; the server listens on `0.0.0.0:8000/mcp` (default) and uses Streamable HTTP. Runtime supports stateless and stateful Streamable HTTP sessions, with session affinity based on the MCP runtime session ID. The MCP server container must be ARM64 when using container deployment.

The Strands agent can connect using the same MCP protocol. In this reference implementation, AgentCore-hosted MCP servers use OAuth client credentials / JWT inbound authorisation. The AgentCore MCP Runtime must be configured with a matching `CUSTOM_JWT` authorizer, and the request header allowlist must include `Authorization`. For the analysis facade, also allowlist `X-Review-ID` and validate it against the trusted review execution record.

Advantages:

- No EKS Deployment, Service, node pool or cluster autoscaling to operate for the MCP server.
- Pay-per-use session CPU and memory billing rather than paying for idle EC2 nodes.
- Managed session isolation and runtime scaling.
- Native MCP protocol support.

Trade-offs:

- Each MCP server is a separate Runtime resource/configuration and has its own quotas, lifecycle, observability and deployment pipeline.
- OAuth/JWT setup and token lifecycle need to be operated correctly.
- Private access to EKS-only services needs explicit AgentCore VPC connectivity and routing design.
- An AgentCore-hosted MCP server is not the place to run arbitrary pull-request code or privileged build/test commands.
- The existing `mcp_servers/analysis_server.py` is a per-review workspace server. It is suitable behind an EKS per-review route/Job, but it is **not** a drop-in shared AgentCore Runtime analysis server. For AgentCore hosting, use a lightweight analysis MCP facade that takes `review_id` as an explicit, validated input and delegates file/scanner operations to the per-review worker. This preserves isolation and avoids assuming a Runtime session has the correct repository snapshot mounted.

## Does the hosting choice change Strands code?

The **review logic and MCP tool usage should not change** if both implementations expose the same tool names, argument schemas, result formats and Streamable HTTP transport. The connection layer changes only:

| Concern | EKS MCP | AgentCore Runtime MCP |
|---|---|---|
| Endpoint | Private HTTPS URL, usually ingress/ALB | Runtime invocation URL derived from Runtime ARN |
| Transport | Streamable HTTP | Streamable HTTP / AgentCore MCP protocol |
| Auth in this scaffold | Bearer token | OAuth client credentials -> JWT bearer token |
| Review routing | Per-review private route | Stable facade endpoint + validated `X-Review-ID` / explicit tool argument |
| Networking | VPC internal DNS and security groups | Runtime VPC connectivity / approved egress path |
| Agent tool logic | Same | Same, if tool contract remains the same |

The project now uses `mcp_transport.py` as the hosting adapter. Select `GITHUB_MCP_HOSTING=eks|agentcore` and `ANALYSIS_MCP_HOSTING=eks|agentcore`. It builds a normal EKS Streamable HTTP client or an AgentCore Runtime MCP URL and OAuth-authenticated client. The review ID is attached as `X-Review-ID` for an AgentCore analysis facade.

If the AgentCore MCP server uses IAM/SigV4 instead of JWT, the adapter needs to use the Strands AWS IAM transport (`mcp-proxy-for-aws`) instead of the OAuth `auth` argument. That is a connection/authentication change only; it does not require changing the agent's review prompt or tool contract. The AgentCore Runtime supports IAM or JWT inbound auth, but one Runtime endpoint cannot accept both modes simultaneously.

## Cost comparison — what actually drives the answer

Do not compare just “AgentCore price” with “EKS price”. Compare the incremental cost of hosting the MCP service under the utilisation you expect.

- EKS has a cluster control-plane charge in addition to EC2 worker nodes, EBS, IP addresses and data transfer. AWS currently lists standard Kubernetes version support at USD 0.10 per cluster-hour and extended support at USD 0.60 per cluster-hour. Because your EKS cluster already exists for other microservices, this cluster fee is usually a sunk/shared cost for this decision; the incremental cost is the additional node capacity and supporting resources.
- AgentCore Runtime microVM v2 consumption pricing is based on active vCPU and memory usage, billed per second. AWS currently lists USD 0.1276 per vCPU-hour and USD 0.0169 per GB-hour for consumption billing. The default session allocation is 2 vCPU and 8 GB, but consumption billing charges for resources actively used, not simply the full allocation for the entire idle session. Verify the current Region-specific pricing before budgeting.
- If the EKS worker pool must keep one or more nodes warm for low latency, those idle node hours can dominate the cost. If Karpenter can reliably scale the pool down and the review frequency is low, EKS may be competitive.
- If reviews arrive in bursts, AgentCore's managed session scaling can reduce the need to pre-provision capacity, but model tokens, data transfer, NAT, logging and MCP invocations still contribute to the bill.

### Practical decision rule

1. If you already have spare EKS capacity and the review worker can run on it without reserving nodes: start with EKS.
2. If you need a permanently warm dedicated node pool just for low-volume MCP servers: benchmark AgentCore Runtime MCP.
3. Keep scanner workers ephemeral regardless of where the MCP endpoint is hosted.
4. Run a one-week load test with representative PR sizes and record review count, MCP session duration, peak memory, active CPU, worker startup time and idle node hours. Feed those measurements into AWS Pricing Calculator and AgentCore pricing.

## Configuration examples

### EKS MCP endpoints

```bash
GITHUB_MCP_HOSTING=eks
GITHUB_MCP_URL=https://github-mcp.internal.example.com/mcp
GITHUB_MCP_AUTH_TOKEN_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:github-mcp-token

ANALYSIS_MCP_HOSTING=eks
ANALYSIS_MCP_ROUTER_URL=https://analysis-router.internal.example.com
ANALYSIS_MCP_ALLOWED_HOSTS=analysis-router.internal.example.com
ANALYSIS_MCP_AUTH_TOKEN_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:analysis-mcp-token
```

### AgentCore MCP endpoints

```bash
GITHUB_MCP_HOSTING=agentcore
GITHUB_MCP_RUNTIME_ARN=arn:aws:bedrock-agentcore:REGION:ACCOUNT:runtime/github-mcp-...
GITHUB_MCP_OAUTH_CLIENT_ID=...
GITHUB_MCP_OAUTH_CLIENT_SECRET_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:github-mcp-oauth-client
GITHUB_MCP_OAUTH_SCOPES=mcp:tools

ANALYSIS_MCP_HOSTING=agentcore
ANALYSIS_MCP_RUNTIME_ARN=arn:aws:bedrock-agentcore:REGION:ACCOUNT:runtime/analysis-facade-...
ANALYSIS_MCP_OAUTH_CLIENT_ID=...
ANALYSIS_MCP_OAUTH_CLIENT_SECRET_SECRET_ARN=arn:aws:secretsmanager:REGION:ACCOUNT:secret:analysis-mcp-oauth-client
ANALYSIS_MCP_OAUTH_SCOPES=mcp:tools
```

For AgentCore-hosted MCP, configure the Runtime with `protocolConfiguration.serverProtocol=MCP`, `CUSTOM_JWT` authorizer, matching discovery URL/client ID, and request-header allowlist for `Authorization` (plus `X-Review-ID` for the analysis facade). The analysis facade must use the review ID to look up a controller-owned worker and must not trust a client-supplied workspace path.

## References

- [Deploy MCP servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp.html)
- [AgentCore MCP protocol contract and session routing](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp-protocol-contract.html)
- [AgentCore Runtime pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)
- [Amazon EKS pricing](https://aws.amazon.com/eks/pricing/)
- [Strands MCP transports](https://strandsagents.com/docs/user-guide/sdk/tools/mcp-transports/)
