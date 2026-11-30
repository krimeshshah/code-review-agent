# IAM policy boundaries (templates)

Replace account, region, resource ARNs and service names. These are least-privilege starting points, not complete deployable policies. Validate against the exact AgentCore runtime, ECS/EKS, KMS, logging and VPC Lattice setup.

## AgentCore Runtime execution role

The Strands runtime needs model invocation, logs, and read access to only the two MCP client credentials. It must not read the GitHub App private key or have GitHub write / deployment roles.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeApprovedBedrockModel",
      "Effect": "Allow",
      "Action": [
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream"
      ],
      "Resource": [
        "arn:aws:bedrock:REGION::foundation-model/APPROVED_MODEL_ID",
        "arn:aws:bedrock:REGION:ACCOUNT:inference-profile/APPROVED_PROFILE"
      ]
    },
    {
      "Sid": "ReadOnlyMcpClientCredentials",
      "Effect": "Allow",
      "Action": ["secretsmanager:GetSecretValue"],
      "Resource": [
        "arn:aws:secretsmanager:REGION:ACCOUNT:secret:code-review/github-mcp-token-*",
        "arn:aws:secretsmanager:REGION:ACCOUNT:secret:code-review/analysis-mcp-token-*"
      ]
    },
    {
      "Sid": "DecryptSecretsWithApprovedKey",
      "Effect": "Allow",
      "Action": ["kms:Decrypt"],
      "Resource": "arn:aws:kms:REGION:ACCOUNT:key/SECRET_KEY_ID",
      "Condition": {
        "StringEquals": {
          "kms:ViaService": "secretsmanager.REGION.amazonaws.com"
        }
      }
    }
  ]
}
```

Add only the CloudWatch permissions required by the AgentCore runtime execution role and the documented VPC connectivity permissions/service-linked role setup. Do not grant `AdministratorAccess`.

## GitHub MCP service identity

For EKS, use an external secret sync mechanism or a narrowly scoped workload identity to read only the GitHub App private-key secret. For ECS, use the task execution role to inject the secret into the container; do not add unrelated task-role permissions.

If the GitHub MCP server fetches the private key directly from Secrets Manager, allow only:
- `secretsmanager:GetSecretValue` on the one GitHub App private-key secret.
- `kms:Decrypt` on the one KMS key, constrained with `kms:ViaService`.

The GitHub App installation token itself is minted by the GitHub API and scoped to one repository with `contents:read`, `pull_requests:read`, and `metadata:read`.

## Webhook API role

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["sqs:SendMessage"],
      "Resource": "arn:aws:sqs:REGION:ACCOUNT:code-review-events"
    }
  ]
}
```

The webhook API does not need Bedrock, GitHub write, ECS RunTask or EKS permissions.

## Orchestrator role

The orchestrator is the trusted control plane and needs only the operations required by the selected backend:
- SQS receive/delete/change visibility on the review queue and DLQ redrive operations only if required.
- DynamoDB read/write on the idempotency/review-state table.
- S3 Put/Get/Delete on the dedicated snapshot bucket/prefix.
- AgentCore runtime invocation on the one runtime ARN.
- EKS Job/Service create/get/delete only in the dedicated namespace **or** ECS `RunTask`, `DescribeTasks`, `StopTask` on the one task definition and cluster.
- `iam:PassRole` only for the exact analysis task execution role / pod service account role, with `iam:PassedToService` conditions.
- VPC Lattice resource configuration/association changes only if the orchestrator owns the route lifecycle.

Do not use the orchestrator role as the GitHub publisher identity.

## Analysis sandbox

Preferred: no task role / no IRSA / no EKS Pod Identity. The source snapshot is materialized before the worker starts and mounted read-only. If the worker must fetch one object from S3, use a separate per-review role/prefix and treat those credentials as part of the sandbox attack surface.

## PR publisher

Use a separate GitHub App installation or GitHub App permission set that can publish only the required PR review comments/check runs. Do not grant repository contents write, merge, workflow, package publishing or deployment permissions.

## Explicitly prohibited grants

Do not attach these to the Strands agent or analysis sandbox:
- `AdministratorAccess`
- `iam:PassRole` to arbitrary roles
- `sts:AssumeRole` to deployment roles
- `ecr:PutImage` / image publishing permissions
- `eks:*`, `ecs:UpdateService`, `cloudformation:*`, `codedeploy:*`
- GitHub `contents:write`, `actions:write`, `administration:write`, `deployments:write`
