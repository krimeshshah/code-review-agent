# Security model and threat controls

## 1. Non-negotiable principle

The AI reviewer may **read, analyze and recommend**. It must not independently write source code, approve/merge a PR, publish a package, change a release workflow or deploy an application.

The reviewer and publisher are separate identities, processes and permissions.

## 2. Identity and credentials

| Identity | Permissions | Must not have |
|---|---|---|
| GitHub App installation token | Contents read, PR read, metadata read, one approved repo | Contents write, Actions write, checks write, deployments, administration |
| AgentCore execution role | Bedrock invoke, CloudWatch logs, retrieve agent MCP client secret, VPC network access | GitHub App private key, repo write, deployment roles |
| GitHub MCP task role | Read one GitHub App private-key secret, logs | ECR write, S3 broad access, production AWS |
| Analysis sandbox | No AWS task role; read-only source mount | GitHub token, AWS credentials, kubeconfig, Docker socket |
| Webhook API role | SQS SendMessage, logs | GitHub write, Bedrock invoke, production |
| Publisher role | Narrow GitHub PR review/comment or check-run permission | Contents write, merge, deployments |

### GitHub App token model

The GitHub MCP server can mint short-lived installation tokens using a GitHub App private key. It requests a token scoped to one repository with:

```json
{
  "repositories": ["one-repository"],
  "permissions": {
    "contents": "read",
    "pull_requests": "read",
    "metadata": "read"
  }
}
```

The token is cached only in process memory until shortly before expiry. The private key is mounted from Secrets Manager/Secrets Store CSI or held by a separate token broker. The Strands agent never receives either the private key or installation token.

The included server supports a fine-grained PAT only as a local-development fallback. Do not use a developer's personal token in production.

## 3. Prompt injection

Treat all of the following as untrusted data:

- Source code and comments.
- README, `AGENTS.md`, `SKILL.md` or other repository-provided instructions.
- Pull-request title and description.
- Commit messages.
- Scanner output and dependency metadata.
- File names and tool results.

Only skills shipped from the trusted agent image are loaded. Do not load skills from the PR branch being reviewed.

Prompt instructions alone are not a security boundary. The actual protections are tool allowlists, repository allowlists, file-path validation, short-lived credentials, network egress restrictions, sandboxing and deterministic authorization.

## 4. Execution isolation

The analysis worker is a disposable environment, not the AgentCore agent container.

- One repository and one commit per worker.
- Read-only source mount.
- Non-root UID.
- Read-only root filesystem where compatible.
- Drop all Linux capabilities.
- `allowPrivilegeEscalation: false`.
- RuntimeDefault seccomp; consider gVisor/Kata where supported.
- CPU, memory, PID, file-size and wall-clock limits.
- No hostPath, privileged mode, Docker socket or host namespaces.
- No AWS task role / pod identity.
- Deny egress by default.
- No dependency installation from untrusted PR manifests.
- Do not execute target-repository tests in the initial review path.

Scanners themselves parse attacker-controlled files, so scanner execution must occur inside this disposable worker.

## 5. MCP transport security

Production MCP calls use Streamable HTTP over HTTPS/private networking. The included FastMCP sample uses `StaticTokenVerifier` as a simple integration example; before production, replace it with your enterprise OAuth/JWT verifier or mTLS-backed service identity and automate short-lived credential rotation. Keep separate credentials for GitHub MCP and each analysis worker.

- MCP endpoints are private, never public internet endpoints.
- Authenticate the caller at the internal gateway/service mesh with mTLS or short-lived OAuth/JWT.
- The code sample sends an `Authorization: Bearer` header as an integration point. For production, issue short-lived service tokens; do not use a permanent shared token.
- Restrict MCP tool list and repository scope server-side.
- Enforce request size, rate limits, timeouts and concurrency.
- Log caller identity, tool name, review ID, repository, SHA, latency and decision; never log authorization headers or source secrets.
- Use stateless HTTP MCP mode for horizontally scaled services unless a feature specifically requires stateful sessions.

## 6. Data protection

- Encrypt S3, EFS, EBS, SQS and DynamoDB with customer-managed KMS keys where required.
- TLS in transit.
- Store only the minimum source snapshot and report needed.
- Apply short retention and deletion to snapshots, logs and temporary workspaces.
- Redact likely credentials before model context and before logging.
- Do not place source code, secrets or full scanner output in SQS messages.
- Define whether source code may be sent to the selected Bedrock model and configure account/model data controls accordingly.

## 7. Output validation

The LLM report is untrusted. Before publishing:

1. Validate JSON/schema and severity enum.
2. Check repository, PR number and reviewed SHA.
3. Re-fetch the PR head SHA; reject stale results.
4. Confirm file path is in the PR and line is on a valid diff line.
5. Apply secret/PII redaction.
6. Deduplicate findings and enforce comment count/size limits.
7. Send only approved comments to the publisher.

Never interpret model output as a shell command, patch, workflow file or deployment instruction.

## 8. Residual risks

No prompt or filter can guarantee perfect secret detection or eliminate all model false positives. This architecture reduces blast radius by keeping credentials outside the model, using read-only GitHub access, isolating scanners and separating publishing/deployment authority. Perform a formal threat model, penetration test and policy review before production onboarding.
