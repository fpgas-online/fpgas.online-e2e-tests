"""The test reads whether a deploy is in progress at a site, and never reads "cannot tell" as "not held" (#66)."""

import io
import json
import re
from pathlib import Path

import pytest

from e2e import deploy_hold
from e2e.deploy_hold import Hold, HoldUnreadable, decide, parse


def _doc(**fields):
    base = {"site": "welland", "state": "not held", "held": False, "until": None, "why": None, "alarm": False,
            "error": None, "wave_seconds": 3600.0, "checked_at": "2026-12-21T19:36:43.209670+00:00"}
    return json.dumps({**base, **fields})


def test_not_held_as_the_site_answers_it_today():
    # The document welland served on 21 Dec 2026 at 19:36Z.
    assert parse("welland", 200, _doc()) == Hold("welland", False, "welland is not held: tested")


def test_held_by_the_marker_says_until_when_and_why():
    hold = parse("welland", 200, _doc(state="held", held=True, until="2026-12-22T15:05:00+00:00",
                                      why="the boards' root was updated (1766412300 deploy 60)"))
    assert hold.held
    assert hold.why == ("welland: not tested, a deploy is in progress until 2026-12-22 15:05 UTC "
                        "(the boards' root was updated (1766412300 deploy 60))")


def test_held_by_the_lock_has_no_end_yet_and_says_the_watchdog_alarms():
    hold = parse("welland", 200, _doc(state="held", held=True, until=None, alarm=True,
                                      why="the boards' root is being updated (1766400000 deploy 60)"))
    assert hold.held
    assert "until the root update ends" in hold.why and hold.why.endswith("the fleet watchdog alarms on it")


def test_a_site_without_the_feature_is_not_held():
    hold = parse("ps1", 404, "<html>404 Not Found</html>")
    assert not hold.held and "is 404" in hold.why


@pytest.mark.parametrize(
    ("status", "body", "says"),
    [
        (200, _doc(state="unknown", held=None, error="cannot read the fleet watchdog's configuration"),
         "cannot tell whether a deploy is in progress: cannot read the fleet watchdog's configuration"),
        (500, "Server Error", "answered HTTP 500"),
        (502, "", "answered HTTP 502"),
        (200, "<html>maintenance</html>", "did not answer JSON"),
        (200, "[]", "answered list"),
        (200, _doc(site="ps1"), "answered for site 'ps1'"),
        (200, _doc(state="held", held=False), "state 'held' with held False"),
        (200, _doc(state="not held", held=None), "state 'not held' with held None"),
        (200, _doc(state="paused", held=True), "state 'paused'"),
        (200, _doc(state="held", held=True, until="tomorrow"), "not a time"),
        (200, _doc(state="held", held=True, until="2026-12-22T15:05:00"), "no offset"),
    ],
)
def test_whatever_is_not_a_clear_answer_cannot_be_read(status, body, says):
    with pytest.raises(HoldUnreadable, match=says.replace("(", r"\(").replace(")", r"\)").replace("'", "'")):
        parse("welland", status, body)


def test_no_answer_at_all_cannot_be_read(monkeypatch):
    def refuse(request, timeout):
        raise deploy_hold.urllib.error.URLError("Connection refused")

    monkeypatch.setattr(deploy_hold.urllib.request, "urlopen", refuse)
    with pytest.raises(HoldUnreadable, match="could not be read: <urlopen error Connection refused>"):
        deploy_hold.read("welland")


class _Answer:
    status = 200

    def __init__(self, body, fail=None):
        self.body, self.fail = body, fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        if self.fail:
            raise self.fail
        return self.body.encode()


def test_a_404_through_fetch_is_not_held(monkeypatch):
    def not_found(request, timeout):
        body = io.BytesIO(b"<html>404</html>")
        raise deploy_hold.urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, body)

    monkeypatch.setattr(deploy_hold.urllib.request, "urlopen", not_found)
    assert not deploy_hold.read("ps1").held


def test_an_answer_cut_off_cannot_be_read(monkeypatch):
    cut = deploy_hold.http.client.IncompleteRead(b'{"site": "wel', 200)
    monkeypatch.setattr(deploy_hold.urllib.request, "urlopen", lambda request, timeout: _Answer("", fail=cut))
    with pytest.raises(HoldUnreadable, match="could not be read: IncompleteRead"):
        deploy_hold.read("welland")


def test_the_live_answer_through_fetch(monkeypatch):
    monkeypatch.setattr(deploy_hold.urllib.request, "urlopen", lambda request, timeout: _Answer(_doc()))
    assert deploy_hold.read("welland") == Hold("welland", False, "welland is not held: tested")


def _reader(**held):
    def read(site):
        if held.get(site) == "unreadable":
            raise HoldUnreadable(f"{site}: unknown")
        return Hold(site, bool(held.get(site)), f"{site} why")
    return read


def test_a_held_site_is_dropped_and_the_other_tested():
    out = decide(True, "due", ["welland", "ps1"], False, _reader(welland=True))
    assert out["due"] and out["sites"] == ["ps1"] and out["held"] == ["welland"]
    assert out["held_why"] == {"welland": "welland why"} and out["reason"] == "due"


def test_every_site_held_makes_the_run_not_due_with_the_holds_as_its_reason():
    out = decide(True, "due", ["welland"], False, _reader(welland=True))
    assert not out["due"] and out["sites"] == []
    assert out["reason"] == "every site wanted is held by a deploy: welland why"


def test_one_unreadable_site_stops_the_run():
    with pytest.raises(HoldUnreadable):
        decide(True, "due", ["welland", "ps1"], False, _reader(ps1="unreadable"))


def test_a_run_that_is_not_due_and_a_dispatch_that_ignores_the_hold_read_nothing():
    def never(site):
        raise AssertionError("read")

    assert decide(False, "not due", ["welland"], False, never)["sites"] == ["welland"]
    out = decide(True, "dispatch", ["welland"], True, never)
    assert out["due"] and out["sites"] == ["welland"] and out["held"] == []


def test_main_prints_the_outputs_on_one_line_each(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(deploy_hold, "read", _reader(welland=True))
    monkeypatch.setenv("DUE", "true")
    monkeypatch.setenv("REASON", "schedule: due")
    monkeypatch.setenv("SITES", '["welland", "ps1"]')
    monkeypatch.setenv("IGNORE", "")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert deploy_hold.main() == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["due=true", "reason=schedule: due", 'sites=["ps1"]', 'held=["welland"]',
                     'held_why={"welland": "welland why"}']
    assert summary.read_text() == "## Deploy hold\n\n- welland why\n- ps1 why\n"


def test_main_fails_loud_on_an_unreadable_hold(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(deploy_hold, "read", _reader(welland="unreadable"))
    monkeypatch.setenv("DUE", "true")
    monkeypatch.setenv("SITES", '["welland"]')
    monkeypatch.delenv("IGNORE", raising=False)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    assert deploy_hold.main() == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "::error title=Deploy hold unreadable::welland: unknown" in captured.err


# --- the workflow (no PyYAML here: the text, as tests/unit/test_schedule_due.py reads it) ---

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/e2e.yml"


def _job(name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", WORKFLOW.read_text(), re.MULTILINE | re.DOTALL)
    assert match, name
    return match.group(1)


def test_the_plan_reads_the_hold_after_choosing_sites_and_its_outputs_come_from_it():
    plan = _job("plan")
    assert plan.index("- id: pick") < plan.index("- id: hold")
    assert "run: python3 -m e2e.deploy_hold >> \"$GITHUB_OUTPUT\"" in plan
    for name in ("DUE: ${{ steps.due.outputs.due }}", "REASON: ${{ steps.due.outputs.reason }}",
                 "SITES: ${{ steps.pick.outputs.sites }}", "IGNORE: ${{ inputs.ignore_deploy_hold }}"):
        assert name in plan, name
    for output in ("sites", "due", "reason", "held", "held_why"):
        assert f"      {output}: ${{{{ steps.hold.outputs.{output} }}}}\n" in plan, output
    assert "steps.pick.outputs.sites }}\n      due" not in plan  # the matrix is the hold's, not the pick's


def test_a_held_site_has_a_job_saying_so_true_when_skipped():
    job = _job("held")
    assert "    needs: plan\n" in job and "    permissions: {}\n" in job
    assert "    if: ${{ needs.plan.outputs.held != '' && needs.plan.outputs.held != '[]' }}\n" in job
    assert '    name: "When a deploy holds a site: not tested"\n' in job
    assert "        site: ${{ fromJSON(needs.plan.outputs.held) }}\n" in job
    assert "WHY: ${{ fromJSON(needs.plan.outputs.held_why)[matrix.site] }}" in job
    assert '>> "$GITHUB_STEP_SUMMARY"' in job


def test_the_dispatch_can_ignore_the_hold_and_the_suite_is_told_so():
    text = WORKFLOW.read_text()
    pattern = r"^      ignore_deploy_hold:\n.*\n        default: false\n        type: boolean\n"
    assert re.search(pattern, text, re.MULTILINE)
    for name in ("shared", "audit"):  # both suites are live: both keep their failures when told to ignore the hold
        job = _job(name)
        assert "IGNORE_HOLD: ${{ inputs.ignore_deploy_hold }}" in job, name
        assert 'if [ "$IGNORE_HOLD" = "true" ]; then args+=(--deploy-hold ignore); fi' in job, name


# --- a simulated hold: a dispatch that shows the held path without a deploy (#66) ---

DISPATCH = {"event": "workflow_dispatch"}


def test_a_simulated_hold_holds_the_site_without_reading_it_and_says_simulated():
    out = decide(True, "dispatch", ["welland", "ps1"], False, _reader(), simulate="welland", **DISPATCH)
    assert out["sites"] == ["ps1"] and out["held"] == ["welland"]
    why = out["held_why"]["welland"]
    assert why.startswith("welland: SIMULATED hold, no deploy is in progress") and why.endswith("not tested")

    def only_ps1(site):
        assert site == "ps1", "the simulated site's hold was read"
        return Hold(site, False, "ps1 why")

    decide(True, "dispatch", ["welland", "ps1"], False, only_ps1, simulate="welland", **DISPATCH)


def test_simulating_the_only_site_tests_nothing():
    out = decide(True, "dispatch", ["welland"], False, _reader(), simulate="welland", **DISPATCH)
    assert not out["due"] and out["sites"] == [] and out["held"] == ["welland"]
    assert out["reason"].startswith("every site wanted is held: welland: SIMULATED")  # not "by a deploy"


@pytest.mark.parametrize(("kwargs", "says"), [
    ({"event": "schedule"}, "on a schedule run: only a dispatch may simulate"),
    ({"event": ""}, "on a unknown run"),
    ({"event": "workflow_dispatch", "ignore": True}, "a held site cannot be ignored"),
    ({"event": "workflow_dispatch", "sites": ["ps1"]}, "this run tests only ps1"),
    ({"event": "workflow_dispatch", "due": False}, "the run is not due"),
])
def test_a_simulation_that_cannot_show_the_held_path_stops_the_run(kwargs, says):
    args = {"due": True, "sites": ["welland", "ps1"], "ignore": False} | kwargs
    with pytest.raises(deploy_hold.BadSimulation, match=re.escape(says)):
        decide(args.pop("due"), "r", args.pop("sites"), args.pop("ignore"), _reader(), simulate="welland", **args)


def test_main_simulates_only_on_a_dispatch_and_fails_loud_otherwise(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(deploy_hold, "read", _reader())
    for name, value in {"DUE": "true", "REASON": "dispatch", "SITES": '["welland"]', "IGNORE": "false",
                        "SIMULATE": "welland", "GITHUB_EVENT_NAME": "workflow_dispatch",
                        "GITHUB_STEP_SUMMARY": str(tmp_path / "s.md")}.items():
        monkeypatch.setenv(name, value)
    assert deploy_hold.main() == 0
    assert 'held=["welland"]' in capsys.readouterr().out
    assert "welland: SIMULATED hold" in (tmp_path / "s.md").read_text()

    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    assert deploy_hold.main() == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "::error title=Simulated deploy hold::" in captured.err


@pytest.mark.parametrize("value", ["", "none"])
def test_main_without_a_simulation_reads_every_hold(monkeypatch, capsys, tmp_path, value):
    monkeypatch.setattr(deploy_hold, "read", _reader())
    for name, v in {"DUE": "true", "SITES": '["welland"]', "SIMULATE": value, "GITHUB_EVENT_NAME": "schedule",
                    "GITHUB_STEP_SUMMARY": str(tmp_path / "s.md")}.items():
        monkeypatch.setenv(name, v)
    assert deploy_hold.main() == 0
    assert 'held=[]' in capsys.readouterr().out


def test_the_dispatch_input_and_the_plan_pass_the_simulation():
    text = WORKFLOW.read_text()
    pattern = (r"^      simulate_hold_at:\n        description: .*WITHOUT reading its hold.*\n"
               r"        default: none\n        type: choice\n        options: \[none, welland, ps1\]\n")
    assert re.search(pattern, text, re.MULTILINE)
    assert "SIMULATE: ${{ inputs.simulate_hold_at }}" in _job("plan")


def test_a_simulating_dispatch_says_so_in_the_runs_name_as_run_alarm_reads_it():
    from e2e.run_alarm import SIMULATED_RUN

    run_name = re.search(r"^run-name: (.*)$", WORKFLOW.read_text(), re.MULTILINE).group(1)
    assert "github.event_name == 'schedule' && " in run_name  # a schedule never gets this name
    assert "(inputs.simulate_hold_at && inputs.simulate_hold_at != 'none') && format('" in run_name
    assert f"format('{SIMULATED_RUN.format(site='{0}')}', inputs.simulate_hold_at)" in run_name


def test_the_held_jobs_step_is_named_by_its_why_as_run_alarm_reads_it():
    # e2e.run_alarm.held_kind reads a simulated hold off this step's name (and the run's name).
    assert '      - name: "${{ fromJSON(needs.plan.outputs.held_why)[matrix.site] }}"\n' in _job("held")
