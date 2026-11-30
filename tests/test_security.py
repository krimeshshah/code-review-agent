from mcp_servers.security import is_sensitive_path, safe_repo_slug, redact_sensitive_text

def test_sensitive_paths():
    assert is_sensitive_path(".env")
    assert is_sensitive_path("app/.env.production")
    assert is_sensitive_path("keys/server.pem")
    assert is_sensitive_path("terraform.tfstate")
    assert is_sensitive_path("../outside.py")

def test_normal_paths():
    assert not is_sensitive_path("app/main.py")
    assert not is_sensitive_path("helm/templates/deployment.yaml")

def test_slug():
    assert safe_repo_slug("my-org", "service_1") == "my-org/service_1"

def test_token_redaction():
    value = "ghp_abcdefghijklmnopqrstuvwxyz123456"
    assert value not in redact_sensitive_text(value)
