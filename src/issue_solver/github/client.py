"""GitHub repository URL validation, issue fetching and pull request creation.

This module never merges, approves or force-pushes anything: it can only read issues and
*open* pull requests. Merging is a human decision (see SECURITY.md).
"""

import logging
import re
from itertools import islice

from github import Auth, Github, GithubException

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError
from issue_solver.core.logging import SecretRedactor
from issue_solver.github.schemas import IssueContext, RepoRef

logger = logging.getLogger(__name__)

# SECURITY.md allowlist: https only, github.com only, exactly <owner>/<repo>.
_REPO_URL_PATTERN = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?")
_DOT_SEGMENTS = frozenset({".", ".."})

# SECURITY.md branch naming: fix/issue-{issue_number}-{run_id[:8]}
_BRANCH_PATTERN = re.compile(r"fix/issue-[1-9][0-9]*-[A-Za-z0-9_-]{1,8}")
_BASE_BRANCH_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
# "Closes #12" style keywords make GitHub close issues when the PR merges.
_CLOSING_KEYWORD = re.compile(
    r"\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(\s*:?\s+)([\w./-]*)#(\d+)", re.IGNORECASE
)

MAX_COMMENTS = 50
MAX_PR_TITLE_CHARS = 256
MAX_PR_BODY_CHARS = 60_000
_MAX_SECTION_CHARS = 4_000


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


def build_branch_name(issue_number: int, run_id: str) -> str:
    """Return the only branch name the agent may push: ``fix/issue-{n}-{run_id[:8]}``."""
    name = f"fix/issue-{issue_number}-{run_id[:8]}"
    return validate_branch_name(name)


def validate_branch_name(branch_name: str) -> str:
    """Accept only agent-style feature branches; this also rules out main/master."""
    if not isinstance(branch_name, str) or _BRANCH_PATTERN.fullmatch(branch_name) is None:
        raise GitHubClientError("Branch name must match fix/issue-<number>-<run id prefix>")
    return branch_name


def _defang_closing_keywords(text: str) -> str:
    """Stop untrusted text from closing issues: ``fixes #5`` becomes ``fixes \\#5``."""
    return _CLOSING_KEYWORD.sub(lambda m: f"{m[1]}{m[2]}{m[3]}\\#{m[4]}", text)


def build_pr_body(
    issue_number: int,
    root_cause: str,
    test_passed: bool | None,
    test_summary: str = "",
) -> str:
    """Compose the PR description: issue link, root cause and test verification status."""
    if issue_number <= 0:
        raise GitHubClientError("Issue number must be a positive integer")
    redactor = SecretRedactor()

    def clean(text: str) -> str:
        return _defang_closing_keywords(redactor.redact(text.strip()))[:_MAX_SECTION_CHARS]

    status = {True: "Passed", False: "Failed", None: "Not run"}[test_passed]
    sections = [
        f"Closes #{issue_number}",
        f"## Root cause\n\n{clean(root_cause) or 'Not provided.'}",
        f"## Test verification\n\nStatus: **{status}** (run in the isolated Docker sandbox)",
    ]
    if test_summary.strip():
        summary = clean(test_summary).replace("```", "'''")  # keep the code fence intact
        sections[-1] += f"\n\n```text\n{summary}\n```"
    sections.append(
        "---\n_Opened by Issue Solver Agent after human approval. "
        "Please review before merging; the agent never merges._"
    )
    return "\n\n".join(sections)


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

    def open_pull_request(
        self,
        repo_url: str,
        branch_name: str,
        title: str,
        body: str,
        base_branch: str | None = None,
    ) -> str:
        """Open a PR from ``branch_name`` and return its URL. Never merges or approves."""
        validate_branch_name(branch_name)
        repo_ref = parse_repo_url(repo_url)
        title = title.strip()
        if not title:
            raise GitHubClientError("Pull request title must not be empty")
        if base_branch is not None and (
            _BASE_BRANCH_PATTERN.fullmatch(base_branch) is None
            or ".." in base_branch
            or base_branch == branch_name
        ):
            raise GitHubClientError("Invalid base branch")

        try:
            repo = self._github.get_repo(repo_ref.full_name)
            pull_request = repo.create_pull(
                base=base_branch or repo.default_branch,
                head=branch_name,
                title=title[:MAX_PR_TITLE_CHARS],
                body=body[:MAX_PR_BODY_CHARS],
            )
        except GithubException as exc:
            raise GitHubClientError(
                f"Could not open pull request for {repo_ref.full_name} "
                f"(HTTP {exc.status}): {_github_message(exc)}"
            ) from exc

        logger.info("Opened pull request %s for branch %s", pull_request.html_url, branch_name)
        return str(pull_request.html_url)


def _github_message(exc: GithubException) -> str:
    """GitHub's own error message (e.g. 'A pull request already exists'), scrubbed."""
    data = exc.data
    message = data.get("message", "") if isinstance(data, dict) else ""
    return SecretRedactor().redact(str(message))[:300]


def _client_from_settings(settings: Settings | None) -> GitHubClient:
    settings = settings or Settings()
    token = settings.github_token.get_secret_value() if settings.github_token else None
    return GitHubClient(token=token)


def fetch_issue(
    repo_url: str,
    issue_number: int,
    settings: Settings | None = None,
    client: GitHubClient | None = None,
) -> IssueContext:
    """Fetch an issue using the token from settings (or an injected client)."""
    if client is None:
        client = _client_from_settings(settings)
    return client.fetch_issue(repo_url, issue_number)


def open_pull_request(
    repo_url: str,
    branch_name: str,
    title: str,
    body: str,
    base_branch: str | None = None,
    settings: Settings | None = None,
    client: GitHubClient | None = None,
) -> str:
    """Open a PR using the token from settings (or an injected client)."""
    if client is None:
        client = _client_from_settings(settings)
    return client.open_pull_request(repo_url, branch_name, title, body, base_branch)
