---
name: helm-review
description: Review Helm charts and Kubernetes templates for security, reliability and deployment correctness.
---
# Helm and Kubernetes review

- Check template syntax, required values and safe defaults.
- Check Deployment selectors match pod labels.
- Check resource requests and limits.
- Check readiness, liveness and startup probes.
- Check runAsNonRoot, allowPrivilegeEscalation=false, capabilities drop and seccomp.
- Check Service type and Ingress exposure for accidental public exposure.
- Check RBAC least privilege and unnecessary cluster-wide permissions.
- Never put plaintext credentials in values.yaml or ConfigMaps.
- Check ConfigMap/Secret references and environment variable consistency.
- Review PodDisruptionBudget, replicas, rollout availability and image digest/tag practices.
- Do not assume optional controls are mandatory in every deployment context.
