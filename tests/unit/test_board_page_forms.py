"""Reset and upload on a board page, in the two forms the sites serve: before and since fpgas.online-site issue 217."""

import pytest

from e2e.journeys import click_and_confirm, submit_upload, upload_succeeded


class _Dialog:
    accepted = False

    def accept(self):
        self.accepted = True


class _Page:
    """`asks`: whether a click opens a question. `answers`: what the upload's own place reads, look by look; None on a
    page without that place, which lands on another page instead."""

    def __init__(self, asks=False, answers=None, landed="", lost=False):
        self.dialog = _Dialog() if asks else None
        self.answers, self.landed, self.lost = answers, landed, lost
        self.listeners, self.did = [], []

    def on(self, event, listener):
        assert event == "dialog"
        self.listeners.append(listener)

    def remove_listener(self, event, listener):
        self.listeners.remove(listener)

    def click(self, selector):
        self.did.append(("click", selector))
        if self.dialog:
            for listener in self.listeners:
                listener(self.dialog)

    def locator(self, selector):
        assert selector == "#upload-answer"
        return type("Locator", (), {"count": lambda _: 0 if self.answers is None else 1})()

    def wait_for_load_state(self, _):
        if self.lost:
            raise TimeoutError("no page came")

    def inner_text(self, selector):
        if selector == "body":
            return self.landed
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def wait_for_timeout(self, _):
        pass

    def go_back(self):
        self.did.append(("back",))


@pytest.mark.parametrize("asks", [True, False])
def test_a_reset_is_confirmed_when_the_page_asks_and_no_listener_stays(asks):
    page = _Page(asks=asks)
    click_and_confirm(page, "#reset46")
    assert page.did == [("click", "#reset46")] and page.listeners == []
    assert page.dialog is None or page.dialog.accepted


def test_an_upload_answered_on_the_board_page_is_read_there_and_the_page_stays():
    page = _Page(answers=["", "Uploading top.bit (2.1 MB)…",
                          "Uploaded: top.bit (2.1 MB) is on the board's Raspberry Pi now, in Uploads. "
                          "It is not in the FPGA yet."])
    assert upload_succeeded(submit_upload(page))
    assert ("back",) not in page.did


@pytest.mark.parametrize("last", [
    "Upload failed. The board's Raspberry Pi did not take the file.",
    "Upload failed. top.bit was not uploaded: the site answered 502.",  # "uploaded" is in it, too
])
def test_an_upload_that_fails_is_read_at_once_and_no_success(last):
    answer = submit_upload(_Page(answers=[last]), timeout=0)
    assert answer == last and not upload_succeeded(answer)


def test_an_upload_that_is_never_answered_is_no_success_and_says_what_stood_there():
    answer = submit_upload(_Page(answers=["Uploading top.bit (2.1 MB)…"]), timeout=0)
    assert answer == "no answer within 0s; the page said: 'Uploading top.bit (2.1 MB)…'"
    assert not upload_succeeded(answer)


def test_an_older_page_lands_on_another_page_and_is_brought_back():
    page = _Page(landed="uploaded to pi7.")
    assert upload_succeeded(submit_upload(page))
    assert page.did == [("click", "#upform input[type=submit]"), ("back",)]


def test_an_older_page_is_brought_back_also_when_no_page_came():
    page = _Page(lost=True)
    with pytest.raises(TimeoutError):
        submit_upload(page)
    assert page.did[-1] == ("back",)
