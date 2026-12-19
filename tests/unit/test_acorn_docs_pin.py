"""The Acorn recipe types exactly what the visitor's page gives, all five steps.

The page is fpgas.online-docs `docs/user/boards/acorn/load.md` with its include `docs/boards/acorn/inc/gpiochip0.inc`,
vendored in tests/unit/data/acorn-load-docs.txt (its header names the commit). When the page changes,
`uv run python scripts/docs_drift.py <docs checkout>` says so; rewriting the vendored file with `--write` then fails
these tests until the recipe agrees with the page again.
"""

from pathlib import Path

import pytest

from e2e import acorn, docpins

VENDORED = docpins.read(Path(__file__).parent / "data" / "acorn-load-docs.txt")
LOAD = VENDORED.blocks["docs/user/boards/acorn/load.md"]
GPIOCHIP0 = VENDORED.blocks["docs/boards/acorn/inc/gpiochip0.inc"]


def test_the_vendored_copy_names_its_commit_and_both_pages():
    assert len(VENDORED.commit) == 40
    assert len(LOAD) == 5 and len(GPIOCHIP0) == 2


def test_step_2_lists_the_card_as_the_page_does():
    assert docpins.commands(LOAD[0]) == [acorn.IDENTIFY]


def test_step_3_detaches_it_as_the_page_does():
    assert docpins.commands(LOAD[1]) == [acorn.DETACH]


def test_step_4_reads_and_links_gpiochip0_as_the_include_does():
    assert docpins.commands(GPIOCHIP0[0]) == [acorn.GPIODETECT, acorn.LS_GPIOCHIP0]
    # "The line below is for `gpiochip15`: put your chip's number in place of 15."
    assert docpins.commands(GPIOCHIP0[1]) == [acorn.link_command(15)]


def test_step_5_loads_as_the_page_does_with_the_file_in_place_of_design_bit():
    assert docpins.commands(LOAD[2]) == [acorn.load_command("Uploads/design.bit")]
    ready = "/usr/share/fpgas-online/acorn-pcie/images/acorn-cle-215p-sqrl_acorn.bit"
    assert docpins.commands(LOAD[3]) == [acorn.load_command(ready)]


def test_step_6_rescans_and_lists_as_the_page_does():
    assert docpins.commands(LOAD[4]) == [acorn.RESCAN, acorn.LIST]


# -- the vendoring itself ------------------------------------------------------------------------------------------


def test_an_indented_fence_in_a_list_item_is_read_without_its_indent():
    page = (
        "1. Do it.\n\n   ```console\n   $ echo 1\n   ```\n\n```text\nnot this\n```\n```console\n$ two\n$ three\n```\n"
    )
    assert docpins.console_blocks(page) == ["$ echo 1", "$ two\n$ three"]


def test_render_and_parse_round_trip():
    blocks = {"a.md": ["$ x", "$ y\n$ z"], "b.inc": ["$ w"]}
    text = docpins.render("0" * 40, blocks, "cmd")
    assert docpins.parse(text) == docpins.Vendored("0" * 40, blocks)


@pytest.mark.parametrize(
    "text",
    ["# commit: abc\n== a.md\n$ x\n--\n", f"# commit: {'0' * 40}\n== a.md\n$ x\n", f"# commit: {'0' * 40}\n--\n"],
)
def test_a_damaged_vendored_file_is_refused(text):
    with pytest.raises(ValueError):
        docpins.parse(text)
