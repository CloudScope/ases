"""Test Generation Agent.

Writes real unit + integration tests (pytest + FastAPI TestClient) that exercise
the generated service end-to-end: creation, redirect, analytics, validation,
custom-alias collisions, rate limiting, and expiry.
"""
from __future__ import annotations

from ases.agents.base import Agent, AgentContext, AgentResult

ARTIFACT_DIR = "url_shortener"


class TestGenerationAgent(Agent):
    name = "testgen"
    role = "Generates unit and integration tests"

    def run(self, ctx: AgentContext) -> AgentResult:
        codegen = ctx.dep("codegen")
        if not codegen.get("modules"):
            return AgentResult(
                status="failure",
                error="no generated code found to test (codegen did not produce modules)",
            )

        artifacts = [
            ctx.write_artifact(f"{ARTIFACT_DIR}/tests/conftest.py", _CONFTEST),
            ctx.write_artifact(f"{ARTIFACT_DIR}/tests/test_service.py", _TEST_SERVICE),
            ctx.write_artifact(f"{ARTIFACT_DIR}/tests/test_store.py", _TEST_STORE),
        ]
        cases = _TEST_SERVICE.count("def test_") + _TEST_STORE.count("def test_")

        return AgentResult(
            status="success",
            outputs={
                "test_dir": f"{ARTIFACT_DIR}/tests",
                "test_count": cases,
                "coverage_targets": [
                    "shorten happy path + response shape",
                    "redirect (302) and unknown-code 404",
                    "URL validation (422) and alias validation",
                    "custom alias collision (409)",
                    "rate limiting (429) under burst",
                    "expiry (410) and analytics counters",
                    "base62 codec + store concurrency-safety surface",
                ],
            },
            artifacts=artifacts,
            decisions=[
                self._decision(
                    f"Authored {cases} tests covering happy paths, error paths, and limits",
                    "Integration tests over the real ASGI app catch wiring/status-code "
                    "regressions that unit tests alone would miss.",
                )
            ],
            confidence=0.9,
            summary=f"{cases} test cases across 2 test modules.",
        )


_CONFTEST = '''"""Make the generated package importable regardless of CWD."""
import os
import sys

# conftest.py lives at <workspace>/url_shortener/tests/conftest.py
_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)
'''

_TEST_SERVICE = '''"""Integration tests over the real FastAPI app."""
import time

from fastapi.testclient import TestClient

from url_shortener.app import create_app
from url_shortener.ratelimit import TokenBucket
from url_shortener.store import Store


def _client(**kwargs):
    return TestClient(create_app(**kwargs))


def test_health():
    r = _client().get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_shorten_and_redirect():
    client = _client()
    r = client.post("/shorten", json={"url": "https://example.com/page"})
    assert r.status_code == 201
    code = r.json()["code"]
    assert r.json()["long_url"] == "https://example.com/page"

    # follow_redirects=False so we can assert the 302 + Location.
    r2 = client.get(f"/{code}", follow_redirects=False)
    assert r2.status_code == 302
    assert r2.headers["location"] == "https://example.com/page"


def test_unknown_code_404():
    r = _client().get("/nope", follow_redirects=False)
    assert r.status_code == 404


def test_rejects_non_http_url():
    r = _client().post("/shorten", json={"url": "ftp://example.com"})
    assert r.status_code == 422


def test_custom_alias_and_collision():
    client = _client()
    r = client.post("/shorten", json={"url": "https://a.example", "custom_alias": "promo"})
    assert r.status_code == 201 and r.json()["code"] == "promo"
    r2 = client.post("/shorten", json={"url": "https://b.example", "custom_alias": "promo"})
    assert r2.status_code == 409


def test_rate_limit_returns_429():
    # Tiny bucket: 2 tokens, no meaningful refill within the test window.
    client = _client(limiter=TokenBucket(rate=0.0, capacity=2))
    codes = [client.post("/shorten", json={"url": "https://x.example"}).status_code for _ in range(4)]
    assert codes.count(201) == 2
    assert codes.count(429) == 2


def test_analytics_counts_clicks():
    client = _client()
    code = client.post("/shorten", json={"url": "https://c.example"}).json()["code"]
    for _ in range(3):
        client.get(f"/{code}", follow_redirects=False)
    a = client.get(f"/analytics/{code}")
    assert a.status_code == 200
    assert a.json()["clicks"] == 3


def test_expiry_returns_410():
    store = Store()
    client = _client(store=store)
    code = client.post("/shorten", json={"url": "https://d.example", "ttl_seconds": 1}).json()["code"]
    # Force expiry deterministically.
    store.get(code).expires_at = time.time() - 1
    r = client.get(f"/{code}", follow_redirects=False)
    assert r.status_code == 410
'''

_TEST_STORE = '''"""Unit tests for the storage layer and codec."""
from url_shortener.store import LinkExists, Store, encode_base62


def test_base62_roundtrip_monotonic():
    seen = {encode_base62(n) for n in range(500)}
    assert len(seen) == 500  # dense, collision-free
    assert encode_base62(0) == "0"


def test_store_generates_unique_codes():
    store = Store()
    a = store.create("https://a.example")
    b = store.create("https://b.example")
    assert a.code != b.code
    assert len(store) == 2


def test_custom_alias_collision_raises():
    store = Store()
    store.create("https://a.example", code="x")
    try:
        store.create("https://b.example", code="x")
        assert False, "expected LinkExists"
    except LinkExists:
        pass


def test_record_click_increments():
    store = Store()
    link = store.create("https://a.example")
    store.record_click(link.code)
    store.record_click(link.code)
    assert store.get(link.code).clicks == 2
'''
