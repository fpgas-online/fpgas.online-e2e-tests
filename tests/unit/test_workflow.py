"""The workflow passes its inputs to the shell as environment variables, never in the script text.

A dispatch input is free text (the board list, the seed). Interpolated into a
`run:` script as ${{ inputs.x }} it is shell syntax, so anyone who can dispatch
the workflow could run commands. Through `env:` it is data, and the script
quotes it.
"""

import re
from pathlib import Path

WORKFLOW = Path(__file__).parents[2] / ".github" / "workflows" / "e2e.yml"
EXPRESSION = re.compile(r"\$\{\{.*?\}\}")


def _run_scripts():
    """Every line of every `run:` block, as (line number, text)."""
    lines = WORKFLOW.read_text().splitlines()
    found = []
    for i, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:- )?run:\s*(.*)$", line)
        if not match:
            continue
        indent, rest = len(match.group(1)), match.group(2)
        if rest and rest not in ("|", ">"):
            found.append((i + 1, rest))
            continue
        for j in range(i + 1, len(lines)):
            if lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) <= indent:
                break
            found.append((j + 1, lines[j]))
    return found


def test_no_run_script_has_a_github_expression_in_it():
    offenders = [(n, text.strip()) for n, text in _run_scripts() if EXPRESSION.search(text)]
    assert not offenders, f"expressions interpolated into shell scripts (pass them through env:): {offenders}"


def test_the_dispatch_inputs_reach_the_scripts_through_env():
    text = WORKFLOW.read_text()
    for variable, source in (
        ("BOARDS", "inputs.boards"),
        ("SEED", "inputs.seed"),
        ("DISRUPTIVE", "inputs.disruptive"),
        ("DISRUPTIVE", "inputs.audit_disruptive"),
    ):
        assert re.search(rf"^\s+{variable}: \$\{{\{{ {re.escape(source)} \}}\}}$", text, re.MULTILINE), source


def test_the_board_list_is_quoted_where_it_is_used():
    scripts = "\n".join(text for _, text in _run_scripts())
    assert '--boards "$BOARDS"' in scripts and '--seed "$SEED"' in scripts


def test_artefacts_are_uploaded_only_from_a_failed_job_and_kept_briefly():
    """#83: a passing run uploads nothing; a failed or cancelled job's pictures are kept 3 days (#104),
    the audit's 14."""
    text = WORKFLOW.read_text()
    uploads = dict(re.findall(r"- name: (Upload[^\n]*)\n((?:\s{8,}[^\n]*\n)+)", text))
    assert set(uploads) == {"Upload artefacts", "Upload the screenshots only", "Upload the report and artefacts"}
    conditions = {name: re.search(r"^\s+if: (.*)$", body, re.MULTILINE).group(1) for name, body in uploads.items()}
    assert conditions == {
        # In full unless every failed test's full recording is already kept (#40); a cancelled run always in full.
        "Upload artefacts": "${{ (failure() || cancelled()) && steps.same.outputs.same != 'true' }}",
        "Upload the screenshots only": "${{ failure() && steps.same.outputs.same == 'true' }}",
        "Upload the report and artefacts": "failure() || cancelled()",
    }
    kept = {name: int(re.search(r"retention-days: (\d+)", body).group(1)) for name, body in uploads.items()}
    assert kept == {"Upload artefacts": 3, "Upload the screenshots only": 3, "Upload the report and artefacts": 14}
    flags = re.findall(r"--screenshot (\S+)", text)
    assert flags == ["only-on-failure", "only-on-failure"]


def _step(name: str) -> str:
    match = re.search(rf"- name: {re.escape(name)}\n((?:\s{{8,}}[^\n]*\n)+)", WORKFLOW.read_text())
    assert match, name
    return match.group(1)


def test_the_fingerprint_steps_can_only_lead_to_the_full_upload_when_they_fail():
    """#40: every step of the fingerprint may fail without failing the job, and none runs in a disruptive run."""
    steps = [
        "Restore the record of full uploads",
        "Is each failure's full recording already kept?",
        "Record this full upload",
        "Keep the record for the next run",
    ]
    for name in steps:
        assert "continue-on-error: true" in _step(name), name
    for name in steps[:3]:
        assert "inputs.disruptive != true" in _step(name), name
    # Only the check's own "true" leads away from the full upload: a check that failed or never ran says nothing.
    assert "id: same" in _step("Is each failure's full recording already kept?")
    assert "steps.full.outcome == 'success'" in _step("Record this full upload")
    assert "steps.record.outcome == 'success'" in _step("Keep the record for the next run")
    assert "--junitxml test-results/junit.xml" in WORKFLOW.read_text()
