from __future__ import annotations
import hashlib
import hmac
import json
import os
from uuid import uuid4
import boto3
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

app = FastAPI(title="Code Review Webhook API", version="1.0.0")
WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET", "")
QUEUE_URL = os.getenv("REVIEW_QUEUE_URL", "")
AWS_REGION = os.getenv("AWS_REGION", "ap-south-2")

class ReviewEvent(BaseModel):
    action: str
    number: int
    repository: dict
    pull_request: dict
    installation: dict | None = None

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/webhooks/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
):
    if not WEBHOOK_SECRET or not QUEUE_URL:
        raise HTTPException(503, "Webhook service is not configured.")
    body = await request.body()
    digest = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    expected = f"sha256={digest}"
    if not x_hub_signature_256 or not hmac.compare_digest(expected, x_hub_signature_256):
        raise HTTPException(401, "Invalid webhook signature.")
    if x_github_event != "pull_request":
        return {"accepted": False, "reason": "Unsupported event"}
    event = ReviewEvent.model_validate_json(body)
    if event.action not in {"opened", "reopened", "synchronize"}:
        return {"accepted": False, "reason": "Unsupported pull request action"}

    repo = event.repository.get("full_name", "")
    head_sha = (event.pull_request.get("head") or {}).get("sha", "")
    installation_id = (event.installation or {}).get("id")
    if not repo or not head_sha or not installation_id:
        raise HTTPException(400, "Required repository, head SHA or installation metadata is missing.")

    review_id = str(uuid4())
    message = {
        "review_id": review_id,
        "repository": repo,
        "pr_number": event.number,
        "head_sha": head_sha,
        "installation_id": installation_id,
        "action": event.action,
    }
    sqs = boto3.client("sqs", region_name=AWS_REGION)
    sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=json.dumps(message))
    return {"accepted": True, "review_id": review_id, "queued": True}
