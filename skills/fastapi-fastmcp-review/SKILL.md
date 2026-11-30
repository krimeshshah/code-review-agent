---
name: fastapi-fastmcp-review
description: Review FastAPI, Starlette and FastMCP services, routes, middleware, MCP tools and transports.
---
# FastAPI and Starlette

- Validate request and response models; avoid trusting raw dictionaries.
- Check authentication and authorization on every sensitive route.
- Check object-level authorization and tenant isolation.
- Avoid blocking I/O in async endpoints.
- Check exception handlers, status codes, middleware order and CORS.
- Check startup/shutdown lifecycle and resource cleanup.
- Avoid leaking stack traces, tokens, PII or internal details in responses/logs.
- Check file upload limits, content validation, path traversal and SSRF.
- Review rate limiting, request size limits and timeouts.

# FastMCP

- Treat every MCP tool as a privileged API endpoint.
- Validate tool arguments and constrain filesystem/repository scope.
- Check authorization and tenant boundaries for every tool.
- Avoid arbitrary shell execution and unrestricted filesystem access.
- Do not expose environment variables, secrets or internal configuration.
- Review stdio vs Streamable HTTP transport and authentication requirements.
- Check that tool descriptions do not promise capabilities beyond server-side enforcement.
- Treat tool outputs and resource content as untrusted model input.
