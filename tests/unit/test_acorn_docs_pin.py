"""The Acorn recipe types what the visitor's page gives: every console block is placed, typed or named.

The page is fpgas.online-docs `docs/user/boards/acorn/load.md` with its include `docs/boards/acorn/inc/gpiochip0.inc`,
vendored in tests/unit/data/acorn-load-docs.txt (its header names the commit). When the page changes,
`uv run python scripts/docs_drift.py <docs checkout>` says so; rewriting the vendored file with `--write` then fails
these tests until the recipe agrees with the page again.
"""

from pathlib import Path
from typing import NamedTuple

import pytest

from e2e import acorn, docpins

VENDORED = docpins.read(Path(__file__).parent / "data" / "acorn-load-docs.txt")
LOAD = VENDORED.blocks["docs/user/boards/acorn/load.md"]
GPIOCHIP0 = VENDORED.blocks["docs/boards/acorn/inc/gpiochip0.inc"]


READY = "/usr/share/fpgas-online/acorn-pcie/images/acorn-cle-215p-sqrl_acorn.bit"
NOT_BUILT = "not typed: the test does not build a design; it uploads a prebuilt `.bit` (step 1) and loads that"


class Block(NamedTuple):
    where: str  # where the block is on the page
    commands: list[str]  # what the block's `$ ` lines must be, as the recipe spells them
    typed: bool  # whether the recipe types these commands
    why: str = ""  # why not, when it does not: required then


# Every console block of load.md, in page order: each is one the recipe types, or one it leaves out for a named reason.
# A block added to the page makes the count differ at the next re-vendor (scripts/docs_drift.py --write), so this
# fails until the block is placed here.
PAGE = [
    Block(
        "To make a design: the packages and the openXC7 snap",
        [
            "sudo apt-get update",
            "sudo apt-get install -y yosys gcc-riscv64-unknown-elf picolibc-riscv64-unknown-elf",
            "wget -q https://github.com/openXC7/openXC7-snap/releases/download/0.8.2/openxc7_0.8.2_amd64.snap",
            "sudo snap install --classic --dangerous ./openxc7_0.8.2_amd64.snap",
            "sudo snap alias openxc7.nextpnr-xilinx nextpnr-xilinx",
            "sudo snap alias openxc7.fasm2frames fasm2frames",
            "sudo snap alias openxc7.xc7frames2bit xc7frames2bit",
            "sudo snap alias openxc7.bbasm bbasm",
        ],
        False,
        NOT_BUILT,
    ),
    Block(
        "To make a design: the clone",
        [
            "git clone https://github.com/fpgas-online/fpgas.online-test-designs.git",
            "cd fpgas.online-test-designs",
        ],
        False,
        NOT_BUILT,
    ),
    Block("To make a design: the tools", ["uv sync --extra build"], False, NOT_BUILT),
    Block(
        "To make a design: the chip database's folder",
        ['export CHIPDB="$PWD/chipdb"', 'mkdir -p "$CHIPDB"'],
        False,
        NOT_BUILT,
    ),
    Block(
        "To make a design: the build",
        [
            'GIT_CEILING_DIRECTORIES="$PWD" uv run python designs/uart/gateware/uart_soc_acorn.py --variant cle-215+'
            " --toolchain openxc7 --build",
        ],
        False,
        NOT_BUILT,
    ),
    Block("step 2: list the card", [acorn.IDENTIFY], True),
    Block("step 3: detach the card", [acorn.DETACH], True),
    # Step 1 puts the file in /home/pi/Uploads/, which is ~/Uploads for the user pi; the recipe spells it from ~.
    Block("step 5: load your file", [acorn.load_command("/home/pi/Uploads/design.bit")], True),
    Block(
        "step 5: load the ready file",
        [acorn.load_command(READY)],
        False,
        "not typed: the recipe loads the uploaded file, step 5's first command; pinned so that a new name is seen",
    ),
    Block("step 6: the JTAG pins back to inputs", [acorn.RELEASE_PINS], True),
    Block("step 7: wait, rescan, list", [acorn.WAIT, acorn.RESCAN, acorn.LIST], True),
]


def test_the_vendored_copy_names_its_commit_and_both_pages():
    assert len(VENDORED.commit) == 40
    assert len(GPIOCHIP0) == 2


def test_every_block_of_the_page_is_placed_typed_or_left_out_for_a_named_reason():
    assert len(LOAD) == len(PAGE), f"load.md has {len(LOAD)} console blocks and PAGE places {len(PAGE)}"
    for block, placed in zip(LOAD, PAGE, strict=True):
        assert docpins.commands(block) == placed.commands, placed.where
        assert placed.typed or placed.why, f"{placed.where}: left out with no reason"


def test_step_4_reads_and_links_gpiochip0_as_the_include_does():
    assert docpins.commands(GPIOCHIP0[0]) == [acorn.GPIODETECT, acorn.LS_GPIOCHIP0]
    # "The line below is for `gpiochip15`: put your chip's number in place of 15."
    assert docpins.commands(GPIOCHIP0[1]) == [acorn.link_command(15)]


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
