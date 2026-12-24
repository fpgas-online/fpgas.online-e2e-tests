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
