---
name: docker-review
description: Review Dockerfiles and container build/runtime configuration for security and reliability.
---
# Docker review

- Runtime process should use a non-root user.
- Secrets must not be copied into layers or passed through ARG/ENV.
- Pin base images and package versions appropriately.
- Exclude build dependencies and package caches from runtime images where practical.
- Use multi-stage builds where they materially reduce attack surface or image size.
- Ensure .dockerignore excludes .git, virtualenvs, secrets, caches and local artifacts.
- Avoid unnecessary privileges, capabilities and writable filesystem access.
- Check ENTRYPOINT/CMD, signal handling and health checks.
- Do not claim image CVEs without scanner evidence and verified versions.
