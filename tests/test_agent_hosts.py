"""Where an agent may be (feature 006, FR-001 to FR-005, FR-007; research R1, R2).

The list of agent hosts, ``FREYJA_A2A_AGENT_HOSTS``: what it accepts, how it is kept, and
what it refuses, always naming the setting and never the entry. Then an address against it:
the one form an address is kept in, where it leads, and an environment agent's entry, judged
against the list it was read with. Nothing is looked up anywhere here.
"""

from typing import Any

import pytest
from pydantic import ValidationError

from freyja_agent.config import (
    NOT_PLACED,
    AddressError,
    Settings,
    agent_hosts,
    canonical_address,
    destination,
    is_placed,
)

HOST = "remote-agents.example"
PORT = 9443
LISTED = frozenset({(HOST, PORT), (HOST, 443), ("2001:db8::7", 9000), ("10.0.4.7", 9000)})


# Part 1 (T003): the setting.


def test_entries_are_kept_lowercase_without_a_trailing_dot_and_by_ip_value() -> None:
    kept = agent_hosts(["A.Example.:443", "10.0.4.7:9000", "[2001:db8:0::7]:9000"])
    assert kept == {("a.example", 443), ("10.0.4.7", 9000), ("2001:db8::7", 9000)}


def test_the_setting_is_read_as_json_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FREYJA_A2A_AGENT_HOSTS", '["a.example:443", "[::ffff:10.0.4.7]:80"]')
    assert Settings().a2a_agent_hosts == {("a.example", 443), ("::ffff:10.0.4.7", 80)}


def test_empty_by_default_and_a_blank_value_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().a2a_agent_hosts == frozenset()
    monkeypatch.setenv("FREYJA_A2A_AGENT_HOSTS", " ")
    assert Settings().a2a_agent_hosts == frozenset()


def test_settings_read_before_are_read_again_the_same() -> None:
    read = Settings(a2a_agent_hosts=["a.example:443", "[2001:db8::7]:9000"])
    assert Settings(a2a_agent_hosts=read.a2a_agent_hosts).a2a_agent_hosts == read.a2a_agent_hosts


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param("secret-host.example", id="no-port"),
        pytest.param("http://secret-host.example:443", id="scheme"),
        pytest.param("secret-host.example:443/x", id="path"),
        pytest.param("*.secret-host.example:443", id="wildcard"),
        pytest.param("localhost:9000", id="localhost"),
        pytest.param("LOCALHOST.:9000", id="localhost-spelled-otherwise"),
        pytest.param("127.0.0.1:9000", id="loopback"),
        pytest.param("127.8.9.10:9000", id="loopback-range"),
        pytest.param("[::1]:9000", id="loopback-v6"),
        pytest.param("0.0.0.0:9000", id="unspecified"),
        pytest.param("0.1.2.3:9000", id="this-network"),
        pytest.param("[::]:9000", id="unspecified-v6"),
        pytest.param("169.254.169.254:80", id="link-local"),
        pytest.param("[fe80::1]:80", id="link-local-v6"),
        pytest.param("[::ffff:127.0.0.1]:80", id="mapped-loopback"),
        pytest.param("::1:80", id="v6-without-brackets"),
        pytest.param("secret-host.example:0", id="port-zero"),
        pytest.param("secret-host.example:65536", id="port-too-big"),
        pytest.param("secret-host.example:-1", id="port-negative"),
        pytest.param("bücher.example:443", id="name-not-in-its-ascii-form"),
        pytest.param("secret host.example:443", id="space"),
        pytest.param(":443", id="no-host"),
        # This machine, or a loopback address, in a spelling a resolver reads and
        # ``ipaddress`` does not (review of request 1).
        pytest.param("127.1:9000", id="loopback-shorthand"),
        pytest.param("0x7f000001:80", id="loopback-in-hex"),
        pytest.param("2130706433:80", id="loopback-as-a-number"),
        pytest.param("0:80", id="unspecified-shorthand"),
        pytest.param("agents.localhost:80", id="a-name-under-localhost"),
        # A port in digits other than ASCII's, and a name or an IPv4 address in brackets,
        # which only an IPv6 address takes (convergence, T095).
        pytest.param("secret-host.example:\u0668\u0664\u0664\u0663", id="port-in-other-digits"),
        pytest.param("secret-host.example:\u00b2", id="port-superscript"),
        pytest.param("[secret-host.example]:80", id="name-in-brackets"),
        pytest.param("[10.9.8.7]:80", id="v4-in-brackets"),
        pytest.param("[secret-host.example:80", id="one-bracket"),
    ],
)
def test_an_entry_that_breaks_the_rule_is_refused_naming_the_setting_not_the_entry(
    entry: str,
) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(a2a_agent_hosts=["a.example:443", entry])
    text = str(refused.value)
    assert "FREYJA_A2A_AGENT_HOSTS" in text
    assert "secret-host" not in text and entry not in text
    assert [error["loc"] for error in refused.value.errors()] == [("a2a_agent_hosts",)]


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(["a.example:443", "A.Example.:443"], id="twice-after-normalizing"),
        pytest.param([f"h{n}.example:443" for n in range(51)], id="fifty-one"),
        pytest.param('{"secret-host.example": 443}', id="not-a-list"),
        pytest.param('["secret-host.example:443"', id="not-json"),
        pytest.param([443], id="not-text"),
    ],
)
def test_a_list_that_breaks_the_rule_is_refused(value: Any) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(a2a_agent_hosts=value)
    assert "FREYJA_A2A_AGENT_HOSTS" in str(refused.value)
    assert "secret-host" not in str(refused.value)


def test_fifty_entries_are_accepted() -> None:
    hosts = [f"h{n}.example:443" for n in range(50)]
    assert len(Settings(a2a_agent_hosts=hosts).a2a_agent_hosts) == 50


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9998",
        "http://localhost:9998/a",
        "http://[::1]:9998",
        "http://example.com:9998",
        "http://10.0.4.7:9000",
    ],
)
def test_with_no_agent_host_only_this_machine_is_accepted_as_before(url: str) -> None:
    local = url.startswith(("http://127.", "http://localhost", "http://[::1]"))
    assert is_placed(url, frozenset()) is local
    if not local:
        with pytest.raises(AddressError, match="must be on this machine"):
            canonical_address(url)


# Part 2 (T004): an address against the list.


@pytest.mark.parametrize(
    ("entered", "kept"),
    [
        (f"https://{HOST}:{PORT}/a2a", f"https://{HOST}:{PORT}/a2a"),
        (f"https://REMOTE-agents.example.:{PORT}", f"https://{HOST}:{PORT}"),
        (f"https://{HOST}/", f"https://{HOST}:443"),
        ("http://[2001:db8:0::7]:9000", "http://[2001:db8::7]:9000"),
        ("http://10.0.4.7:9000/x/", "http://10.0.4.7:9000/x"),
    ],
)
def test_an_address_at_an_agent_host_is_accepted_and_kept_in_one_form(
    entered: str, kept: str
) -> None:
    assert canonical_address(entered, LISTED) == kept


@pytest.mark.parametrize(
    "url",
    [
        f"https://{HOST}:9444/a2a",  # another port than the one listed
        f"http://{HOST}:80",  # the scheme's usual port, which is not listed
        "http://10.0.4.8:9000",
        "http://other.example:9443",
        f"https://a.{HOST}:{PORT}",
        "http://[::ffff:10.0.4.7]:9000",  # another spelling of a listed IPv4 address
    ],
)
def test_an_address_elsewhere_is_refused_in_the_rule_s_own_words(url: str) -> None:
    with pytest.raises(AddressError) as refused:
        canonical_address(url, LISTED)
    assert str(refused.value) == NOT_PLACED


def test_nothing_is_looked_up_to_decide() -> None:
    # A listed name that would resolve to an address does not accept that address: the
    # rule is on the address as written. No resolver is called anywhere in config.py.
    assert not is_placed("http://93.184.215.14:443", frozenset({("example.com", 443)}))
    assert is_placed("https://example.com", frozenset({("example.com", 443)}))


def test_where_a_remote_address_leads_is_never_where_a_local_one_does() -> None:
    assert destination("http://127.0.0.1:9998/x") == "9998/x"
    assert destination(f"https://{HOST}:{PORT}/x") == f"//{HOST}:{PORT}/x"
    assert destination(f"http://REMOTE-AGENTS.example.:{PORT}/x/") == f"//{HOST}:{PORT}/x"
    assert destination("http://[2001:db8:0::7]:9000") == "//[2001:db8::7]:9000"
    assert destination(f"http://127.0.0.1:{PORT}/x") != destination(f"http://{HOST}:{PORT}/x")


# Part 3 (T004): an environment agent's entry.


def test_an_environment_agent_at_an_agent_host_is_accepted() -> None:
    read = Settings(
        a2a_agent_hosts=[f"{HOST}:{PORT}"], a2a_agents={"stub": {"url": f"https://{HOST}:{PORT}"}}
    )
    assert read.a2a_agents["stub"].url == f"https://{HOST}:{PORT}"


@pytest.mark.parametrize(
    "hosts", [pytest.param([], id="none-listed"), pytest.param([f"{HOST}:443"], id="other-port")]
)
def test_an_environment_agent_elsewhere_stops_startup_naming_the_agent_not_the_address(
    hosts: list[str],
) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(a2a_agent_hosts=hosts, a2a_agents={"stub": {"url": f"https://{HOST}:{PORT}"}})
    assert [error["loc"] for error in refused.value.errors()] == [("a2a_agents", "stub")]
    assert "FREYJA_A2A_AGENT_HOSTS" in str(refused.value)
    assert HOST not in str(refused.value)


def test_a_remote_address_with_a_user_name_or_a_password_stops_startup() -> None:
    for url in (f"https://user@{HOST}:{PORT}", f"https://user:pw-secret@{HOST}:{PORT}"):
        with pytest.raises(ValidationError) as refused:
            Settings(a2a_agent_hosts=[f"{HOST}:{PORT}"], a2a_agents={"stub": {"url": url}})
        assert [error["loc"] for error in refused.value.errors()] == [("a2a_agents", "stub")]
        assert HOST not in str(refused.value) and "pw-secret" not in str(refused.value)


def test_a_local_address_with_a_user_name_is_still_accepted_without_a_token() -> None:
    # Feature 003 accepts it, and it stays accepted for an agent with no token (FR-007).
    read = Settings(a2a_agents={"stub": {"url": "http://user@127.0.0.1:9999"}})
    assert read.a2a_agents["stub"].url == "http://user@127.0.0.1:9999"


def test_an_entry_made_by_the_service_is_not_judged_against_a_list() -> None:
    # A saved agent's link carries its address in an entry the registry makes; whether the
    # agent may be there is the registry's to decide (FR-004), not the entry's.
    from freyja_agent.config import A2aAgentConfig

    assert A2aAgentConfig(url=f"https://{HOST}:{PORT}").url == f"https://{HOST}:{PORT}"


# Part 4 (feature 006, T026): an environment entry's token (FR-006, FR-007, R9).

ALPHA = "sk-recognizable-key-0001"


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("a" * 15, id="fifteen-characters"),
        pytest.param("a" * 4097, id="4097-characters"),
        pytest.param("sk-recognizable key-0001", id="a-space"),
        pytest.param("sk-recognizable\tkey-0001", id="a-tab"),
        pytest.param("sk-recognizable-kéy-0001", id="not-ascii"),
        pytest.param("", id="empty"),
    ],
)
def test_a_token_that_breaks_the_rule_stops_startup_naming_the_agent_not_the_token(
    token: str,
) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(a2a_agents={"stub": {"url": "http://127.0.0.1:9999", "token": token}})
    assert [error["loc"] for error in refused.value.errors()] == [("a2a_agents", "stub")]
    assert "recognizable" not in str(refused.value)
    if token:
        assert token not in str(refused.value)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("http://user@127.0.0.1:9999", id="local"),
        pytest.param(f"https://user:pw-secret@{HOST}:{PORT}", id="remote"),
    ],
)
def test_a_token_on_an_address_with_a_user_name_stops_startup(url: str) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(
            a2a_agent_hosts=[f"{HOST}:{PORT}"],
            a2a_agents={"stub": {"url": url, "token": ALPHA}},
        )
    assert [error["loc"] for error in refused.value.errors()] == [("a2a_agents", "stub")]
    assert "recognizable" not in str(refused.value) and "pw-secret" not in str(refused.value)


def test_a_token_is_kept_as_a_secret() -> None:
    read = Settings(a2a_agents={"stub": {"url": "http://127.0.0.1:9999", "token": ALPHA}})
    token = read.a2a_agents["stub"].token
    assert token is not None and token.get_secret_value() == ALPHA
    assert ALPHA not in repr(read) and ALPHA not in str(read.a2a_agents["stub"])


def test_a_token_equal_to_a_caller_s_stops_startup_while_callers_are_in_force(
    tmp_path: Any,
) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(
            a2a_server=True,
            a2a_server_callers={"artex": {"token": ALPHA}},
            a2a_server_files_dir=str(tmp_path / "files"),
            a2a_agents={"stub": {"url": "http://127.0.0.1:9999", "token": ALPHA}},
        )
    text = str(refused.value)
    assert "stub" in text and "recognizable" not in text and "artex" not in text
    # With the feature off no caller is in force, and the same token is accepted.
    read = Settings(
        a2a_server_callers={"artex": {"token": ALPHA}},
        a2a_agents={"stub": {"url": "http://127.0.0.1:9999", "token": ALPHA}},
    )
    assert read.a2a_agents["stub"].token is not None
