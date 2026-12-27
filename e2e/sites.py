"""The sites the browser test knows, by name.

Standard library only: the plan job reads it with the runner's bare python3 (e2e.deploy_hold)."""

SITES = {
    "welland": "https://welland.fpgas.online",
    "ps1": "https://ps1.fpgas.online",
}

# The sites whose name has an IPv6 address. e2e.ipv6 fails a site that is here and has none, and one that has one and
# is not here.
IPV6_SITES = {"welland"}

# The sites whose board pages are the ones e2e.pagestate was read from (fpgas.online-site 4b19559 and later): the state
# line and the status socket's heartbeat are checked there (e2e-tests issue 91). At any other site the board page is
# older (ps1 publishes no deploy hold and its registry lists no cameras, as each run's log there shows) and they are
# not checked; a page there that has the state line fails, so that the site is added here rather than left unchecked.
# A site added here must run site cdc639d or later, the commit that brought the heartbeat; that is after f5cd66c, so
# its box also writes the Pi's "piview: ssh-up" (e2e.statuslog.SSH_UP), which the Reset test then waits for.
PAGE_STATE_SITES = {"welland"}
# Sites whose board page puts its camera-lost box over the picture while none comes (site issue 333;
# e2e.camera.NO_PICTURE): a Reset there must show it.
NO_PICTURE_SITES = {"welland"}
# Sites whose Pis run a setup-pi with the fallback for a terminal the Pi does not know (setup-pi e95413d, 12 Dec 2026:
# setup-pi's line, then a plain bash): the ssh test logs in there with e2e.sshclient.UNKNOWN_TERM (e2e-tests issue 122,
# proposal 4). welland's live root carries setup-pi 0.0.post132 (the coordinator's deploy record). That is setup-pi
# 88eae1d by reasoning, not by measurement: setup-pi PR 45, four commits and its merge, published as 0.0.post137, so
# post132 is the commit before them, 88eae1d, which fo-welland also reported as the last successful publish before
# 27 Dec 2026. e95413d is an ancestor of 88eae1d. ps1's setup-pi version is not known to us, so the test is not asked
# there: add ps1 here when it is known to contain e95413d.
UNKNOWN_TERMINAL_FALLBACK_SITES = {"welland"}
