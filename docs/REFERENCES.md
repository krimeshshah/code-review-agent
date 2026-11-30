# Official documentation and reference links

These links are the authoritative starting points for validating deployment details against the AWS region, SDK versions and service features you use.

## Strands Agents

- [Connect your agent to MCP tools](https://strandsagents.com/docs/user-guide/sdk/tools/mcp-tools/)
- [MCP transports: Streamable HTTP, OAuth and AWS IAM](https://strandsagents.com/docs/user-guide/sdk/tools/mcp-transports/)
- [Deploying agents to the cloud](https://strandsagents.com/docs/learning/deploying-agents-to-the-cloud/)

The agent code uses Strands `MCPClient` with remote Streamable HTTP. `mcp_transport.py` selects the EKS URL or the AgentCore Runtime MCP invocation URL and configures bearer/OAuth authentication.

## FastMCP

- [FastMCP HTTP deployment](https://gofastmcp.com/v2/deployment/http)
- [FastMCP authentication](https://gofastmcp.com/v2/servers/auth)
- [FastMCP background tasks](https://gofastmcp.com/v2/servers/tasks)

The included MCP servers use FastMCP HTTP transport with stateless HTTP mode, health routes and bearer-token verification. Validate the exact API against the pinned FastMCP version before upgrading.

## Amazon Bedrock AgentCore

- [AgentCore Runtime service contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-service-contract.html)
- [Configure AgentCore Runtime and tools for VPC](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-vpc.html)
- [Deploy MCP servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp.html)
- [AgentCore MCP protocol contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp-protocol-contract.html)
- [AgentCore Runtime pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)
- [Amazon EKS pricing](https://aws.amazon.com/eks/pricing/)
- [Private connectivity using VPC Lattice](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/vpc-egress-private-endpoints.html)
- [AgentCore interface VPC endpoints / PrivateLink](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/vpc-interface-endpoints.html)

The default topology hosts the **Strands agent using AgentCore Runtime's HTTP protocol** and runs MCP tools on EKS/ECS. The alternative in `MCP_HOSTING_OPTIONS.md` configures separate AgentCore Runtime resources with protocol `MCP`. AgentCore Runtime MCP uses `/mcp`, Streamable HTTP and its own session handling. AgentCore Runtime supports IAM or JWT inbound auth; the sample uses JWT/OAuth client credentials. AgentCore's VPC connectivity uses VPC ENIs to reach private VPC resources. VPC Lattice support varies by AgentCore primitive; verify the specific Runtime/Gateway feature before selecting it.

## AWS containers

- [Deploying MCP servers on Amazon ECS](https://aws.amazon.com/blogs/containers/deploying-model-context-protocol-mcp-servers-on-amazon-ecs/)
- [Amazon ECS Fargate documentation](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate.html)
- [Amazon EKS documentation](https://docs.aws.amazon.com/eks/latest/userguide/what-is-eks.html)

## GitHub security

- [GitHub App permissions](https://docs.github.com/en/apps/creating-github-apps/setting-up-a-github-app/choosing-permissions-for-a-github-app)
- [GitHub webhook signature validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)
- [Secure use of pull_request_target](https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions#using-pull_request_target-safely)
