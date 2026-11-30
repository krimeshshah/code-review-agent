# Operations, reliability and lifecycle

## Queue processing

- Use SQS Standard for throughput or FIFO if strict ordering/deduplication is needed.
- Configure a DLQ and redrive policy.
- Use DynamoDB conditional writes for idempotency key `repo#pr#head_sha`.
- Set visibility timeout longer than the maximum review duration and extend it while processing.
- Bound retries; classify authentication/configuration errors as non-retryable.
- Limit concurrent reviews per repository and per organization.

## Review lifecycle

```text
RECEIVED
  -> VALIDATED
  -> SNAPSHOTTED
  -> SANDBOX_READY
  -> AGENT_RUNNING
  -> REPORT_VALIDATED
  -> PUBLISHED
  -> CLEANED_UP
```

Failure states should include `RETRYABLE_FAILED`, `PERMANENT_FAILED`, `STALE_SHA` and `CANCELLED`.

## Stale commit handling

- The webhook head SHA is the review target.
- Snapshot and sandbox must represent that exact SHA.
- The GitHub MCP result and analysis workspace SHA must match.
- Before publishing, fetch the PR head SHA again.
- If it changed, mark the review stale and do not publish inline comments.

## Observability

Record:
- `review_id`, repository slug, PR number and commit SHA.
- webhook event type, SQS message ID and idempotency result.
- AgentCore runtime invocation ID and latency.
- MCP server name, tool name, caller identity, status and latency.
- Scanner name, version, duration and exit status.
- Finding counts by severity and confidence.
- sandbox create/destroy status and cleanup failures.

Never log bearer tokens, GitHub App JWTs, private keys, raw secrets, full `.env` content or unredacted source.

Use CloudWatch Logs and metrics, OpenTelemetry tracing and alarms for:
- SQS age / DLQ depth.
- AgentCore invocation failures / latency.
- MCP 401/403/5xx and timeout rates.
- Sandbox startup failures / duration.
- stale SHA rate.
- scanner timeouts.
- cleanup failures.
- publisher rejection count.

## Retention

- Source snapshot: delete shortly after review completion, subject to audit policy.
- Sandbox: terminate after completion, timeout or cancellation.
- MCP route: remove with sandbox.
- Review report: retain only required structured findings and metadata.
- Logs: redact and retain under organizational policy.

## Resilience

- AgentCore Runtime can scale independently from MCP services.
- GitHub MCP should run at least two replicas across AZs.
- Internal MCP router should be multi-AZ and health-check targets.
- SQS absorbs bursts and supports retries.
- Analysis workers are disposable; failed workers can be replaced from the immutable snapshot.
- Use bounded retries with exponential backoff; avoid retrying non-idempotent publisher actions without idempotency.
