from __future__ import annotations

import os
import re
from contextlib import ExitStack
from urllib.parse import urlparse
from uuid import UUID

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from strands import Agent
from strands.models import BedrockModel
from mcp_transport import create_mcp_client
from strands.vended_plugins.skills import AgentSkills

from review_agent import SYSTEM_PROMPT, ROOT

app = FastAPI(title="Enterprise Code Review Agent", version="1.0.0")

class ReviewInvocation(BaseModel):
    review_id: UUID
    owner: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    pr_number: int = Field(gt=0)
    head_sha: str = Field(pattern=r"^[0-9a-fA-F]{40}$")

def _analysis_url(review_id: UUID) -> str:
    # The orchestrator cannot supply an arbitrary URL. The agent derives a path under
    # a fixed, operator-configured internal MCP router hostname.
    if os.getenv("ANALYSIS_MCP_HOSTING", "eks").strip().lower() == "agentcore":
        # AgentCore mode uses the configured Runtime ARN, not a per-review EKS route.
        # The deployed analysis MCP facade must resolve this review ID to its sandbox.
        return ""
    base = os.getenv("ANALYSIS_MCP_ROUTER_URL", "").rstrip("/")
    if not base:
        raise RuntimeError("ANALYSIS_MCP_ROUTER_URL is not configured.")
    parsed = urlparse(base)
    allowed_hosts = {
        x.strip().lower() for x in os.getenv("ANALYSIS_MCP_ALLOWED_HOSTS", "").split(",") if x.strip()
    }
    if parsed.scheme != "https" or not parsed.hostname or parsed.hostname.lower() not in allowed_hosts:
        raise RuntimeError("Analysis MCP router URL must be HTTPS and use an allowlisted internal hostname.")
    return f"{base}/reviews/{review_id}/mcp"


def _run_review(request: ReviewInvocation) -> dict:
    allowed = {x.strip().lower() for x in os.getenv("GITHUB_ALLOWED_REPOS", "").split(",") if x.strip()}
    slug = f"{request.owner}/{request.repo}"
    if slug.lower() not in allowed:
        raise ValueError("Repository is not approved for AI code review.")

    github_url = os.getenv("GITHUB_MCP_URL", "")
    if os.getenv("GITHUB_MCP_HOSTING", "eks").strip().lower() == "eks" and not github_url:
        raise RuntimeError("GITHUB_MCP_URL is not configured for EKS hosting.")
    analysis_url = _analysis_url(request.review_id)
    # The same Strands connection factory supports either private EKS MCP endpoints
    # or AgentCore Runtime MCP endpoints. Hosting selection is configuration-only.
    github_client = create_mcp_client("GITHUB", prefix="github", eks_url=github_url)
    analysis_client = create_mcp_client(
        "ANALYSIS", prefix="analysis", eks_url=analysis_url,
        review_id=str(request.review_id),
    )
    model = BedrockModel(
        model_id=os.getenv("BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-4-6"),
        region_name=os.getenv("AWS_REGION", "ap-south-2"),
        temperature=0.1,
    )
    skills = AgentSkills(skills=[str(ROOT / "skills")])
    prompt = f"""
Review GitHub pull request {slug}#{request.pr_number}.
The expected PR head SHA is {request.head_sha}.
The orchestrator-created isolated analysis sandbox is identified by review ID {request.review_id}.
First call github_github_get_pr_context. Confirm its head_sha exactly equals {request.head_sha}.
Then call analysis_analysis_get_workspace_overview and confirm its git_head_sha exactly equals
{request.head_sha}. If either check fails, stop and return a stale/mismatched checkout error.
Use only the files from this review. Do not access any other repository or workspace.
Follow the system review workflow and return the structured Markdown review.
"""
    with ExitStack() as stack:
        stack.enter_context(github_client)
        stack.enter_context(analysis_client)
        tools = github_client.list_tools_sync() + analysis_client.list_tools_sync()
        agent = Agent(model=model, system_prompt=SYSTEM_PROMPT, tools=tools, plugins=[skills])
        result = agent(prompt)
    return {
        "review_id": str(request.review_id),
        "repository": slug,
        "pr_number": request.pr_number,
        "head_sha": request.head_sha,
        "report": str(result),
    }

@app.get("/ping")
async def ping():
    return {"status": "Healthy"}

@app.post("/invocations")
async def invoke(request: ReviewInvocation):
    try:
        return await run_in_threadpool(_run_review, request)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        # Avoid returning internal stack traces, credentials or infrastructure details.
        raise HTTPException(status_code=500, detail="Code review invocation failed.") from exc

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
