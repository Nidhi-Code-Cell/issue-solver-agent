"""GitHub repository URL validation and issue fetching (read-only)."""

import logging
import re
from itertools import islice

from github import Auth, Github, GithubException

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError
from issue_solver.github.schemas import IssueContext, RepoRef

logger = logging.getLogger(__name__)

# SECURITY.md allowlist: https only, github.com only, exactly <owner>/<repo>.
_REPO_URL_PATTERN = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?")
_DOT_SEGMENTS = frozenset({".", ".."})

MAX_COMMENTS = 50


def parse_repo_url(repo_url: str) -> RepoRef:
    """Validate a repository URL and return its owner and name.

    Rejects ``file://``, ``ssh://``, other hosts, extra path segments, queries and fragments,
    so a value that passes is safe to hand to ``git clone``.
    """
    match = _REPO_URL_PATTERN.fullmatch(repo_url) if isinstance(repo_url, str) else None
    if match is None:
        raise GitHubClientError(
            "Invalid repository URL: expected https://github.com/<owner>/<repo>"
        )

    owner, name = match.groups()
    name = name.removesuffix(".git")
    if owner in _DOT_SEGMENTS or name in _DOT_SEGMENTS or not name:
        raise GitHubClientError("Invalid repository URL: bad owner or repository name")
    return RepoRef(owner=owner, name=name)


class GitHubClient:
    """Thin wrapper over PyGithub. ``github`` can be injected for testing."""

    def __init__(self, token: str | None = None, github: Github | None = None) -> None:
        if github is not None:
            self._github = github
        else:
            auth = Auth.Token(token) if token else None
            self._github = Github(auth=auth)

    def fetch_issue(self, repo_url: str, issue_number: int) -> IssueContext:
        """Fetch an issue's title, body, labels and comments (comments capped at 50)."""
        if issue_number <= 0:
            raise GitHubClientError("Issue number must be a positive integer")
        repo_ref = parse_repo_url(repo_url)

        try:
            issue = self._github.get_repo(repo_ref.full_name).get_issue(issue_number)
            if issue.pull_request is not None:
                raise GitHubClientError(f"#{issue_number} is a pull request, not an issue")
            comments = [c.body or "" for c in islice(issue.get_comments(), MAX_COMMENTS)]
            context = IssueContext(
                repo_url=repo_ref.clone_url,
                issue_number=issue_number,
                title=issue.title,
                body=issue.body or "",
                labels=[label.name for label in issue.labels],
                comments=comments,
            )
        except GithubException as exc:
            # Report the status only; never echo headers or request details.
            raise GitHubClientError(
                f"GitHub request failed for {repo_ref.full_name}#{issue_number} (HTTP {exc.status})"
            ) from exc

        logger.info(
            "Fetched issue %s#%d with %d comments", repo_ref.full_name, issue_number, len(comments)
        )
        return context


def fetch_issue(
    repo_url: str,
    issue_number: int,
    settings: Settings | None = None,
    client: GitHubClient | None = None,
) -> IssueContext:
    """Fetch an issue using the token from settings (or an injected client)."""
    if client is None:
        settings = settings or Settings()
        token = settings.github_token.get_secret_value() if settings.github_token else None
        client = GitHubClient(token=token)
    return client.fetch_issue(repo_url, issue_number)
