"""The sites the browser test knows, by name.

Standard library only: the plan job reads it with the runner's bare python3 (e2e.deploy_hold)."""

SITES = {
    "welland": "https://welland.fpgas.online",
    "ps1": "https://ps1.fpgas.online",
}

# The sites whose name has an IPv6 address. e2e.ipv6 fails a site that is here and has none, and one that has one and
# is not here.
IPV6_SITES = {"welland"}
