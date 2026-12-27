"""Domain exceptions for the Issue Solver agent."""


class IssueSolverError(Exception):
    """Base class for all domain-specific errors."""


class GitHubClientError(IssueSolverError):
    """Raised when a GitHub API or repository URL operation fails."""


class SandboxError(IssueSolverError):
    """Raised when the Docker sandbox cannot run or complete tests."""


class PatchApplicationError(IssueSolverError):
    """Raised when a patch cannot be applied or a path escapes the workspace."""


class AuthError(IssueSolverError):
    """Raised when sign-in, a session or a stored GitHub token cannot be used."""


class RunNotFoundError(IssueSolverError):
    """Raised when a solve run does not exist."""


class InvalidStateTransitionError(IssueSolverError):
    """Raised when a run is asked to move to a state it cannot reach."""


class LLMConfigurationError(IssueSolverError):
    """Raised when the LLM provider or its API key is missing or unusable."""


class LLMError(IssueSolverError):
    """Raised when an LLM request fails (network, quota, provider outage)."""


class LLMOutputError(LLMError):
    """Raised when the model answers, but not in the expected structured format."""
