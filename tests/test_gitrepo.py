"""The git wrapper must never ask for or use the user's credentials, and a timeout must really end.

Nothing here touches the network: the host is `.invalid` and the askpass program is a local fake.
"""

import os
import subprocess
import time

import pytest

from kodoku.gitrepo import Git, GitError

ASK = "protocol=https\nhost=example.invalid\n\n"


@pytest.fixture
def fake_askpass(tmp_path):
    marker = tmp_path / "asked"
    script = tmp_path / "askpass.sh"
    script.write_text(f'#!/bin/sh\necho asked > "{marker.as_posix()}"\necho secret\n', encoding="utf-8", newline="\n")
    script.chmod(0o755)
    return script.as_posix(), marker


@pytest.mark.parametrize("var", ["GIT_ASKPASS", "SSH_ASKPASS"])
def test_git_never_runs_an_inherited_askpass(tmp_path, monkeypatch, fake_askpass, var):
    script, marker = fake_askpass
    for name in ("GIT_ASKPASS", "SSH_ASKPASS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(var, script)

    # control: plain git does run this askpass, so the check below can fail
    plain = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
             "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", "-c", "credential.helper=", "credential", "fill"], env=plain, input=ASK,
                   capture_output=True, text=True, timeout=20)
    assert marker.exists()
    marker.unlink()

    git = Git(tmp_path / "cache")
    p = subprocess.run(git.base + ["credential", "fill"], env=git.env, input=ASK,
                       capture_output=True, text=True, timeout=20)
    assert p.returncode != 0
    assert "secret" not in p.stdout
    assert not marker.exists()


def test_git_drops_inherited_git_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_SSL_NO_VERIFY", "1")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'http.extraheader=Authorization: secret'")
    monkeypatch.setenv("VSCODE_GIT_ASKPASS_MAIN", "x")
    env = Git(tmp_path / "cache").env
    for name in ("GIT_SSL_NO_VERIFY", "GIT_CONFIG_PARAMETERS", "VSCODE_GIT_ASKPASS_MAIN"):
        assert name not in env


def test_timeout_ends_the_whole_process_tree(tmp_path):
    git = Git(tmp_path / "cache")
    started = time.monotonic()
    with pytest.raises(GitError, match="timed out"):
        # the sleep is a grandchild that holds the output pipe, like git-remote-https does
        git.run(["-c", "alias.hang=!sleep 12", "hang"], timeout=1)
    assert time.monotonic() - started < 8
