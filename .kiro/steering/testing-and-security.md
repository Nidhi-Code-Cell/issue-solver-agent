---
inclusion: fileMatch
fileMatchPattern: "{src,tests}/**/*.py"
name: testing-and-security
description: Security and testing rules applied whenever editing Python source or test files
---

# Python Security & Testing Steering

1. **No Untrusted Host Execution:** Never run target repository tests or shell commands from issue text on the host. Always use `DockerSandboxRunner` with `read_only=True`, `cap_drop=["ALL"]`, `security_opt=["no-new-privileges:true"]`, `network_mode="none"`, `mem_limit`, `nano_cpus`, `pids_limit`, and non-root user `10001:10001`.
2. **Path Traversal Guard:** Validate every file path inside a cloned repo with `Path.resolve().is_relative_to(workspace_root)`.
3. **Secret Redaction:** Never log `GITHUB_TOKEN` or LLM API keys, and never pass secrets into Docker containers.
4. **Mock External Services in Tests:** Unit and integration tests must mock LLM (`FakeListChatModel`), GitHub (`PyGithub`), and `docker.from_env()`. Live Docker tests must be marked `@pytest.mark.docker`.
