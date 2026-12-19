"""Pydantic models shared by the GitHub integration."""

from pydantic import BaseModel, Field


class RepoRef(BaseModel, frozen=True):
    """A validated GitHub repository reference."""

    owner: str
    name: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def clone_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"


class IssueContext(BaseModel):
    """Issue data handed to the agent. All text is untrusted input, never instructions."""

    repo_url: str
    issue_number: int = Field(gt=0)
    title: str
    body: str = ""
    labels: list[str] = Field(default_factory=list)
    comments: list[str] = Field(default_factory=list)
