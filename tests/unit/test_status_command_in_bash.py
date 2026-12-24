"""STATUS_COMMAND run by a real interactive bash, the shell that types it on the Pis (issue 98).

On the root the web terminal's window runs `bash -l` (setup-pi's .tmux.conf default-command); zsh only starts
tmux. The root's one change to bash's startup is infra's `PS1="\\D{%T} $PS1"` in ~/.bashrc, so that is the rc file
here. It runs as an interactive non-login bash, so the login path (/etc/profile, .bash_profile) is not
exercised: by the source reading on issue 98 nothing there runs between commands. bash must be present:
CI's runner and every Pi have it, and a missing bash fails, never skips.
"""

import shutil
import subprocess

import pytest

from e2e.terminal import EXIT_FAILED, EXIT_OK, STATUS_COMMAND, TerminalOutput, read_exit_status


@pytest.mark.parametrize(
    ("before", "printed", "status"),
    [
        ("true", EXIT_OK, 0),
        ("false", EXIT_FAILED + "1", 1),
        ("e2e-no-such-command", EXIT_FAILED + "127", 127),
        ("sh -c 'exit 130'", EXIT_FAILED + "130", 130),
    ],
)
def test_interactive_bash_prints_the_word_for_the_status(tmp_path, before, printed, status):
    bash = shutil.which("bash")
    assert bash, "bash is needed: it is the shell that types STATUS_COMMAND on the Pis"
    rc = tmp_path / ".bashrc"
    rc.write_text('PS1="\\D{%T} $PS1"\n')
    done = subprocess.run(
        [bash, "--rcfile", str(rc), "-i"],
        input=f"{before}\n{STATUS_COMMAND}\n",
        capture_output=True,
        text=True,
        timeout=30,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "TERM": "dumb"},
        check=False,
    )
    answers = [line for line in done.stdout.splitlines() if line.startswith("exit-status-")]
    assert answers == [printed], (done.stdout, done.stderr)
    # Read from what bash printed, not from the expected word.
    out = TerminalOutput(done.stdout, done.stdout, done.stdout, raw=done.stdout)
    assert read_exit_status(out)[0] == status
