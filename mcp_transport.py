"""Hosting-neutral Strands MCP connection factory.

Supported hosting modes:
- eks: ordinary private Streamable HTTP endpoint, usually protected by bearer token.
- agentcore: AgentCore Runtime configured with MCP protocol and CUSTOM_JWT auth.

The agent's tool names and review logic do not depend on the hosting mode.
"""
from __future__ import annotations

import os
import boto3
from urllib.parse import quote
from strands.tools.mcp import MCPClient


def agentcore_mcp_url(runtime_arn: str, region: str) -> str:
    """Build the AgentCore Runtime MCP invocation URL from its ARN."""
    if not runtime_arn.startswith("arn:"):
        raise ValueError("AgentCore MCP runtime ARN must be a full ARN.")
    if not region:
        raise ValueError("AWS region is required for AgentCore MCP runtime.")
    encoded_arn = quote(runtime_arn, safe="")
    return (
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
        f"{encoded_arn}/invocations?qualifier=DEFAULT"
    )


def _secret_or_env(secret_arn_name: str, env_name: str) -> str:
    secret_arn = os.getenv(secret_arn_name, "")
    if secret_arn:
        response = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "ap-south-2")).get_secret_value(SecretId=secret_arn)
        value = response.get("SecretString", "")
        if not value:
            raise RuntimeError(f"Secret {secret_arn_name} has no SecretString.")
        return value
    return os.getenv(env_name, "")


def create_mcp_client(
    service: str,
    *,
    prefix: str,
    eks_url: str | None = None,
    review_id: str | None = None,
) -> MCPClient:
    """Create one Strands MCPClient using environment-driven hosting/auth config.

    Environment convention (SERVICE is GITHUB or ANALYSIS):
      {SERVICE}_MCP_HOSTING=eks|agentcore
      EKS: {SERVICE}_MCP_AUTH_TOKEN (or caller-provided local token), URL argument
      AgentCore: {SERVICE}_MCP_RUNTIME_ARN, {SERVICE}_MCP_OAUTH_CLIENT_ID,
                {SERVICE}_MCP_OAUTH_CLIENT_SECRET, optional *_MCP_OAUTH_SCOPES

    AgentCore Runtime must be configured with protocol MCP and a CUSTOM_JWT
    authorizer whose issuer/audience/client matches this OAuth client.
    """
    service = service.upper()
    mode = os.getenv(f"{service}_MCP_HOSTING", "eks").strip().lower()
    region = os.getenv("AWS_REGION", "ap-south-2")

    if mode == "eks":
        url = eks_url or os.getenv(f"{service}_MCP_URL", "")
        token = _secret_or_env(f"{service}_MCP_AUTH_TOKEN_SECRET_ARN", f"{service}_MCP_AUTH_TOKEN")
        if not url:
            raise RuntimeError(f"{service}_MCP_URL is required for EKS MCP hosting.")
        if not token:
            raise RuntimeError(f"{service}_MCP_AUTH_TOKEN is required for EKS MCP hosting.")
        if not url.startswith("https://") and not os.getenv("ALLOW_INSECURE_LOCAL_MCP", "") == "true":
            raise RuntimeError("Remote EKS MCP endpoints must use HTTPS.")
        return MCPClient(
            url=url,
            headers={"Authorization": f"Bearer {token}"},
            prefix=prefix,
            auto_reconnect=True,
        )

    if mode == "agentcore":
        runtime_arn = os.getenv(f"{service}_MCP_RUNTIME_ARN", "")
        client_id = os.getenv(f"{service}_MCP_OAUTH_CLIENT_ID", "")
        client_secret = _secret_or_env(f"{service}_MCP_OAUTH_CLIENT_SECRET_SECRET_ARN", f"{service}_MCP_OAUTH_CLIENT_SECRET")
        if not runtime_arn or not client_id or not client_secret:
            raise RuntimeError(
                f"{service} AgentCore mode requires runtime ARN and OAuth client credentials."
            )
        scopes = [x for x in os.getenv(f"{service}_MCP_OAUTH_SCOPES", "mcp:tools").split() if x]
        # The Strands MCPClient handles OAuth client-credentials token acquisition/refresh.
        # For an analysis facade, the review ID is passed as an explicit request header;
        # the AgentCore MCP Runtime must allowlist this header and the facade must validate it.
        headers = {"X-Review-ID": review_id} if review_id else None
        return MCPClient(
            url=agentcore_mcp_url(runtime_arn, region),
            auth={"client_id": client_id, "client_secret": client_secret, "scopes": scopes},
            headers=headers,
            prefix=prefix,
            auto_reconnect=True,
        )

    raise ValueError(f"Unsupported {service}_MCP_HOSTING={mode!r}; use eks or agentcore.")
