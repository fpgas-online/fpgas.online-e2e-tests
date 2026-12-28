# Terminal fixtures

## idle-block-cursor-a-2026-10-04.png and idle-block-cursor-b-2026-10-04.png

Crops of the web terminal from a live run of 4 Oct 2026, each with xterm's cursor at an idle prompt: one the focused
terminal's filled block, the other the unfocused terminal's hollow outline. `tests/unit/test_cursor.py` checks that
the cursor is found in them and blanked before OCR reads a command's output.

## tmux-message-on-the-bar-row-2026-12-23.bin

Every byte a tmux client was sent, recorded on 23 Dec 2026 for issue 59. It was recorded on a developer machine with a private tmux server, not on a board. It shows how tmux paints a message where its bar is while a command is typed.

**How it was made:**
- **tmux:** `tmux next-3.8`, on its own socket with no configuration file.
- **Shell:** a bash with the prompt `pi@pi-test:~ $ `.
- **Terminal:** 80×24, with `TERM=xterm-256color`. The recording client answered tmux's terminal queries as xterm does.
- **Status bar:** only `[default] ` and the window list. The default right side, the pane title (which is the machine's hostname) and a clock, was emptied.
- **`hostname`:** a stand-in first on `PATH` that prints `pi-test`.

**What was done:**
1. typed `hostn`;
2. `tmux display-message 'Welcome to pi-test!'`;
3. typed `ame` and Enter.

**What the client was sent:**
- the message as `ESC[24;1H` `Welcome to pi-test!` `ESC[K` (19 characters, columns 1–19);
- then the cursor back at `ESC[1;21H`, where the rest of the echo goes: one blank column past the message, and right after `hostn` on the prompt's row.

This tmux then sent cursor moves (`ESC[3C`, `ESC[15C`) instead of the text of `ame` and of what followed. So the test reads only the placement, not the rest of the echo.

**Not the fleet's tmux:** the boards run Raspberry Pi OS 12 (bookworm), whose tmux is older. The fleet's own painting of setup-pi's hint is in `tests/unit/data/web-terminal-tmux-acorn-willow.jsonl` (recorded at welland on 18 Dec 2026).
