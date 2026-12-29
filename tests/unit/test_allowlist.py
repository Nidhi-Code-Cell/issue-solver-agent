"""Who may sign in (TASK-023): reading the setting, and deciding about one account."""

import pytest
from pydantic import ValidationError

from issue_solver.core.allowlist import Allowlist, parse_allowlist
from issue_solver.core.config import Settings


class TestParsing:
    def test_an_empty_setting_lets_everyone_in(self) -> None:
        allowlist = parse_allowlist("")
        assert allowlist.is_open
        assert allowlist.allows("anyone", 1)

    @pytest.mark.parametrize("blank", [" ", ",", " , ,, "])
    def test_blanks_and_stray_commas_are_ignored(self, blank: str) -> None:
        assert parse_allowlist(blank).is_open

    def test_logins_and_ids_can_be_mixed(self) -> None:
        allowlist = parse_allowlist("octocat, Hubot ,id:583231")
        assert allowlist.logins == {"octocat", "hubot"}
        assert allowlist.ids == {583231}
        assert not allowlist.is_open

    def test_repeated_entries_count_once(self) -> None:
        assert parse_allowlist("a,A,a").logins == {"a"}

    @pytest.mark.parametrize(
        "bad",
        [
            "-octocat",
            "octocat-",
            "octo--cat",
            "octo cat",
            "octo_cat",
            "octo.cat",
            "a" * 40,
            "id:",
            "id:abc",
            "id:-5",
            "id:1.5",
            "id: 5",
            "@octocat",
            "https://github.com/octocat",
            "octocat;rm",
            "ünicode",
        ],
    )
    def test_anything_that_is_not_a_login_or_an_id_is_refused(self, bad: str) -> None:
        with pytest.raises(ValueError, match="neither a GitHub login"):
            parse_allowlist(f"octocat,{bad}")

    def test_the_longest_login_is_fine(self) -> None:
        assert parse_allowlist("a" * 39).logins == {"a" * 39}

    def test_a_number_alone_is_a_login_not_an_id(self) -> None:
        """GitHub allows all-digit usernames, so ids need the ``id:`` prefix to be unambiguous."""
        allowlist = parse_allowlist("583231")
        assert allowlist.logins == {"583231"}
        assert allowlist.ids == frozenset()
        assert not allowlist.allows("octocat", 583231)


class TestDeciding:
    allowlist = Allowlist(frozenset({"octocat"}), frozenset({42}))

    def test_a_listed_login_is_allowed(self) -> None:
        assert self.allowlist.allows("octocat", 1)

    def test_logins_are_compared_without_regard_to_case(self) -> None:
        assert self.allowlist.allows("OctoCat", 1)

    def test_a_listed_id_is_allowed_whatever_the_login_is_now(self) -> None:
        assert self.allowlist.allows("renamed-account", 42)

    def test_anyone_else_is_refused(self) -> None:
        assert not self.allowlist.allows("mallory", 7)

    def test_a_similar_login_is_not_the_same_login(self) -> None:
        assert not self.allowlist.allows("octocat2", 7)
        assert not self.allowlist.allows("octoca", 7)
        assert not self.allowlist.allows("xoctocat", 7)

    def test_an_id_does_not_match_a_login_that_looks_like_it(self) -> None:
        assert not Allowlist(frozenset(), frozenset({42})).allows("42", 7)


class TestSettings:
    def test_it_defaults_to_everyone(self) -> None:
        assert Settings(_env_file=None).allowlist.is_open  # type: ignore[call-arg]

    def test_the_setting_is_read_into_an_allowlist(self) -> None:
        settings = Settings(_env_file=None, allowed_github_users="octocat,id:5")  # type: ignore[call-arg]
        assert settings.allowlist.allows("octocat", 1)
        assert settings.allowlist.allows("x", 5)
        assert not settings.allowlist.allows("x", 6)

    def test_a_mistake_stops_the_server_and_names_the_setting(self) -> None:
        with pytest.raises(ValidationError, match="ALLOWED_GITHUB_USERS"):
            Settings(_env_file=None, allowed_github_users="octocat,not a login")  # type: ignore[call-arg]
