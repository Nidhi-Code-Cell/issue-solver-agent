from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from github import GithubException, UnknownObjectException

from issue_solver.core.config import Settings
from issue_solver.core.exceptions import GitHubClientError
from issue_solver.github.client import MAX_COMMENTS, GitHubClient, fetch_issue, parse_repo_url
from issue_solver.github.schemas import IssueContext

REPO = "https://github.com/octocat/hello-world"


# --- parse_repo_url -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "owner", "name"),
    [
        (REPO, "octocat", "hello-world"),
        (REPO + "/", "octocat", "hello-world"),
        (REPO + ".git", "octocat", "hello-world"),
        ("https://github.com/a_b/c.d-e", "a_b", "c.d-e"),
    ],
)
def test_valid_urls_are_parsed(url: str, owner: str, name: str) -> None:
    ref = parse_repo_url(url)

    assert (ref.owner, ref.name) == (owner, name)
    assert ref.full_name == f"{owner}/{name}"
    assert ref.clone_url == f"https://github.com/{owner}/{name}"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ssh://git@github.com/octocat/hello-world",
        "git@github.com:octocat/hello-world.git",
        "http://github.com/octocat/hello-world",
        "https://gitlab.com/octocat/hello-world",
        "https://github.com.evil.com/octocat/hello-world",
        "https://evil.com/github.com/octocat/hello-world",
        "https://user:pw@github.com/octocat/hello-world",
        "https://github.com:8443/octocat/hello-world",
        "https://github.com/octocat",
        "https://github.com/octocat/hello-world/issues/1",
        "https://github.com/octocat/hello-world?x=1",
        "https://github.com/octocat/hello-world#frag",
        "https://github.com/octocat/hello world",
        "https://github.com/octocat/hello-world\n",
        " https://github.com/octocat/hello-world",
        "https://github.com/../hello-world",
        "https://github.com/octocat/..",
        "https://github.com/octocat/.git",
        "HTTPS://GITHUB.COM/octocat/hello-world",
        "",
        "   ",
        "not a url",
    ],
)
def test_invalid_urls_are_rejected(url: str) -> None:
    with pytest.raises(GitHubClientError):
        parse_repo_url(url)


def test_non_string_url_is_rejected() -> None:
    with pytest.raises(GitHubClientError):
        parse_repo_url(None)  # type: ignore[arg-type]


# --- fetch_issue ----------------------------------------------------------------------------


def _fake_issue(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "title": "Fix pagination",
        "body": "Off by one",
        "pull_request": None,
        "labels": [SimpleNamespace(name="bug"), SimpleNamespace(name="good first issue")],
        "get_comments": lambda: [SimpleNamespace(body="first"), SimpleNamespace(body=None)],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _client_returning(issue: SimpleNamespace) -> tuple[GitHubClient, MagicMock]:
    github = MagicMock()
    github.get_repo.return_value.get_issue.return_value = issue
    return GitHubClient(github=github), github


def test_fetch_issue_returns_context() -> None:
    client, github = _client_returning(_fake_issue())

    context = client.fetch_issue(REPO + ".git", 42)

    github.get_repo.assert_called_once_with("octocat/hello-world")
    github.get_repo.return_value.get_issue.assert_called_once_with(42)
    assert context == IssueContext(
        repo_url=REPO,
        issue_number=42,
        title="Fix pagination",
        body="Off by one",
        labels=["bug", "good first issue"],
        comments=["first", ""],
    )


def test_missing_body_becomes_empty_string() -> None:
    client, _ = _client_returning(_fake_issue(body=None))

    assert client.fetch_issue(REPO, 1).body == ""


def test_comments_are_capped() -> None:
    many = [SimpleNamespace(body=str(i)) for i in range(MAX_COMMENTS + 20)]
    client, _ = _client_returning(_fake_issue(get_comments=lambda: iter(many)))

    assert len(client.fetch_issue(REPO, 1).comments) == MAX_COMMENTS


def test_pull_request_is_rejected() -> None:
    client, _ = _client_returning(_fake_issue(pull_request=SimpleNamespace(url="x")))

    with pytest.raises(GitHubClientError, match="pull request"):
        client.fetch_issue(REPO, 7)


@pytest.mark.parametrize("number", [0, -3])
def test_non_positive_issue_number_is_rejected(number: int) -> None:
    client, github = _client_returning(_fake_issue())

    with pytest.raises(GitHubClientError):
        client.fetch_issue(REPO, number)
    github.get_repo.assert_not_called()


def test_invalid_url_never_reaches_github() -> None:
    client, github = _client_returning(_fake_issue())

    with pytest.raises(GitHubClientError):
        client.fetch_issue("file:///etc/passwd", 1)
    github.get_repo.assert_not_called()


def test_github_errors_are_wrapped_without_leaking_details() -> None:
    github = MagicMock()
    github.get_repo.side_effect = UnknownObjectException(
        404, {"message": "Not Found"}, {"Authorization": "token ghp_leakme123"}
    )

    with pytest.raises(GitHubClientError) as info:
        GitHubClient(github=github).fetch_issue(REPO, 1)

    assert "HTTP 404" in str(info.value)
    assert "ghp_leakme123" not in str(info.value)
    assert isinstance(info.value.__cause__, GithubException)


# --- construction & convenience function ----------------------------------------------------


def test_client_uses_token_auth_when_given() -> None:
    with patch("issue_solver.github.client.Github") as github_cls:
        GitHubClient(token="ghp_token")

    auth = github_cls.call_args.kwargs["auth"]
    assert auth is not None
    assert auth.token == "ghp_token"


def test_client_is_unauthenticated_without_token() -> None:
    with patch("issue_solver.github.client.Github") as github_cls:
        GitHubClient()

    assert github_cls.call_args.kwargs["auth"] is None


def test_fetch_issue_function_uses_settings_token() -> None:
    settings = Settings(_env_file=None, github_token="ghp_fromsettings")  # type: ignore[call-arg]
    fake = MagicMock(spec=GitHubClient)
    fake.fetch_issue.return_value = "ctx"

    with patch("issue_solver.github.client.GitHubClient", return_value=fake) as client_cls:
        result = fetch_issue(REPO, 5, settings=settings)

    client_cls.assert_called_once_with(token="ghp_fromsettings")
    fake.fetch_issue.assert_called_once_with(REPO, 5)
    assert result == "ctx"


def test_fetch_issue_function_accepts_injected_client() -> None:
    client, _ = _client_returning(_fake_issue())

    assert fetch_issue(REPO, 3, client=client).title == "Fix pagination"
