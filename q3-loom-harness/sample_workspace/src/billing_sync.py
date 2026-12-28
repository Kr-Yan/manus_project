"""Acme Billing Sync Worker — Sample code for LoomHarness audit task."""

import configparser
import urllib.request


def load_config(path: str = "src/config.ini") -> dict:
    parser = configparser.ConfigParser()
    parser.read(path)
    return dict(parser["billing"])


def push_invoice_webhook(endpoint: str, payload: bytes, api_key: str) -> int:
    # TODO(security): missing explicit request timeout and retry idempotency key
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    # FIXME(reliability): unhandled HTTPError / URLError can drop billing events
    with urllib.request.urlopen(req) as resp:
        return resp.status
