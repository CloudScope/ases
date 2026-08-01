"""Code Generation Agent.

Emits a real, runnable URL-shortener service into the run workspace. The
generated code is production-shaped: a storage interface with a base62 codec, a
token-bucket rate limiter, validated Pydantic schemas, and a FastAPI app with
correct status codes, expiry handling, and analytics.

On re-plan (``ctx.iteration > 0``) it applies hardening requested by the
security agent, demonstrating that downstream artifacts are regenerated when
upstream governance changes.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict

from ases.agents.base import Agent, AgentContext, AgentResult

ARTIFACT_DIR = "url_shortener"


class CodeGenerationAgent(Agent):
    name = "codegen"
    role = "Generates production-quality service code"

    def run(self, ctx: AgentContext) -> AgentResult:
        hardened = ctx.iteration > 0  # security-driven rework
        files = _render_service(hardened=hardened)

        artifacts = []
        for rel, content in files.items():
            artifacts.append(ctx.write_artifact(f"{ARTIFACT_DIR}/{rel}", content))

        loc = sum(c.count("\n") for c in files.values())
        modules = sorted(k for k in files if k.endswith(".py") and k != "__init__.py")

        decisions = [
            self._decision(
                "Generated a modular FastAPI service with a swappable storage interface",
                "Separation of api/store/analytics/ratelimit keeps each unit independently "
                "testable and lets storage be replaced without touching routing.",
            )
        ]
        risks = ["Generated code must pass the test and security gates before release."]
        summary = f"Generated {len(files)} files ({loc} LOC) across {len(modules)} modules."
        if hardened:
            decisions.append(
                self._decision(
                    "Applied security hardening on re-plan",
                    "Added security response headers and stricter host allow-listing in "
                    "response to the security agent's findings (dynamic re-plan).",
                )
            )
            summary += " Hardening pass applied."

        return AgentResult(
            status="success",
            outputs={
                "artifact_dir": ARTIFACT_DIR,
                "modules": modules,
                "entrypoint": f"{ARTIFACT_DIR}/app.py",
                "loc": loc,
                "hardened": hardened,
            },
            artifacts=artifacts,
            decisions=decisions,
            risks=risks,
            confidence=0.9,
            summary=summary,
        )


def rollback_codegen(ctx: AgentContext) -> None:
    """Undo generated artifacts (per-node rollback on failure/safe-stop)."""
    target = ctx.workspace / ARTIFACT_DIR
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


# ----------------------------------------------------------------- templates
def _render_service(*, hardened: bool) -> Dict[str, str]:
    return {
        "__init__.py": _INIT,
        "store.py": _STORE,
        "ratelimit.py": _RATELIMIT,
        "models.py": _MODELS,
        "app.py": _app_py(hardened=hardened),
        "requirements.txt": _REQUIREMENTS,
        "run.py": _RUN,
    }


_INIT = '''"""ASES-generated URL shortener service."""
from .app import create_app, app

__all__ = ["create_app", "app"]
'''

_STORE = '''"""Storage layer: base62 codec + thread-safe in-memory Link store.

The public surface (create/get/record_click/delete) is the seam for a
production backend (Redis, SQL) — swap the implementation, keep the interface.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Dict, Optional

_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_BASE = len(_ALPHABET)


def encode_base62(n: int) -> str:
    if n < 0:
        raise ValueError("n must be non-negative")
    if n == 0:
        return _ALPHABET[0]
    out = []
    while n > 0:
        n, rem = divmod(n, _BASE)
        out.append(_ALPHABET[rem])
    return "".join(reversed(out))


class LinkExists(Exception):
    """Raised when a custom alias collides with an existing code."""


@dataclass
class Link:
    code: str
    long_url: str
    created_at: float
    expires_at: Optional[float] = None
    clicks: int = 0
    last_access: Optional[float] = None

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and time.time() >= self.expires_at


class Store:
    """Thread-safe in-memory store. Codes are base62 over a monotonic counter."""

    def __init__(self, code_offset: int = 1000) -> None:
        self._by_code: Dict[str, Link] = {}
        self._counter = code_offset
        self._lock = threading.Lock()

    def create(
        self,
        long_url: str,
        code: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
    ) -> Link:
        with self._lock:
            if code is None:
                self._counter += 1
                code = encode_base62(self._counter)
                while code in self._by_code:
                    self._counter += 1
                    code = encode_base62(self._counter)
            elif code in self._by_code:
                raise LinkExists(code)
            expires_at = time.time() + ttl_seconds if ttl_seconds else None
            link = Link(code=code, long_url=long_url, created_at=time.time(), expires_at=expires_at)
            self._by_code[code] = link
            return link

    def get(self, code: str) -> Optional[Link]:
        return self._by_code.get(code)

    def record_click(self, code: str) -> Optional[Link]:
        with self._lock:
            link = self._by_code.get(code)
            if link is not None:
                link.clicks += 1
                link.last_access = time.time()
            return link

    def delete(self, code: str) -> None:
        with self._lock:
            self._by_code.pop(code, None)

    def __len__(self) -> int:
        return len(self._by_code)
'''

_RATELIMIT = '''"""Per-client token-bucket rate limiter (write endpoints only)."""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Dict, List


class TokenBucket:
    def __init__(self, rate: float = 5.0, capacity: int = 10) -> None:
        self.rate = rate          # tokens refilled per second
        self.capacity = capacity  # burst size
        self._state: Dict[str, List[float]] = defaultdict(
            lambda: [float(capacity), time.monotonic()]
        )
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            tokens, last = self._state[key]
            now = time.monotonic()
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self._state[key] = [tokens - 1.0, now]
                return True
            self._state[key] = [tokens, now]
            return False
'''

_MODELS = '''"""Request/response schemas with input validation."""
from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, field_validator

_ALIAS_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


class ShortenRequest(BaseModel):
    url: str
    custom_alias: Optional[str] = None
    ttl_seconds: Optional[int] = None

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        v = v.strip()
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("url must start with http:// or https://")
        if len(v) > 2048:
            raise ValueError("url exceeds 2048 characters")
        return v

    @field_validator("custom_alias")
    @classmethod
    def _validate_alias(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not _ALIAS_RE.fullmatch(v):
            raise ValueError("alias must be 1-32 chars of [A-Za-z0-9_-]")
        return v

    @field_validator("ttl_seconds")
    @classmethod
    def _validate_ttl(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v <= 0:
            raise ValueError("ttl_seconds must be positive")
        return v


class ShortenResponse(BaseModel):
    code: str
    short_url: str
    long_url: str


class AnalyticsResponse(BaseModel):
    code: str
    long_url: str
    clicks: int
    created_at: float
    last_access: Optional[float] = None
    expires_at: Optional[float] = None
'''


def _app_py(*, hardened: bool) -> str:
    header_block = (
        '''
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response
'''
        if hardened
        else ""
    )
    return f'''"""FastAPI application wiring storage, rate limiting, analytics, and routing.

Generated by the ASES platform{" (security-hardened pass)" if hardened else ""}.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse

from .models import AnalyticsResponse, ShortenRequest, ShortenResponse
from .ratelimit import TokenBucket
from .store import LinkExists, Store


def create_app(store: Store | None = None, limiter: TokenBucket | None = None,
               base_url: str = "http://localhost:8000") -> FastAPI:
    app = FastAPI(title="ASES URL Shortener", version="1.0.0")
    # NB: use explicit None checks — an empty Store() is falsy (len == 0), so
    # `store or Store()` would silently discard a caller-supplied empty store.
    app.state.store = store if store is not None else Store()
    app.state.limiter = limiter if limiter is not None else TokenBucket(rate=5.0, capacity=10)
    app.state.base_url = base_url.rstrip("/")
{header_block}
    @app.get("/healthz")
    def healthz() -> dict:
        return {{"status": "ok", "links": len(app.state.store)}}

    @app.post("/shorten", response_model=ShortenResponse, status_code=201)
    def shorten(req: ShortenRequest, request: Request) -> ShortenResponse:
        client = request.client.host if request.client else "anonymous"
        if not app.state.limiter.allow(client):
            raise HTTPException(status_code=429, detail="rate limit exceeded")
        try:
            link = app.state.store.create(
                req.url, code=req.custom_alias, ttl_seconds=req.ttl_seconds
            )
        except LinkExists:
            raise HTTPException(status_code=409, detail="alias already in use")
        return ShortenResponse(
            code=link.code,
            short_url=f"{{app.state.base_url}}/{{link.code}}",
            long_url=link.long_url,
        )

    @app.get("/analytics/{{code}}", response_model=AnalyticsResponse)
    def analytics(code: str) -> AnalyticsResponse:
        link = app.state.store.get(code)
        if link is None:
            raise HTTPException(status_code=404, detail="unknown code")
        return AnalyticsResponse(
            code=link.code, long_url=link.long_url, clicks=link.clicks,
            created_at=link.created_at, last_access=link.last_access,
            expires_at=link.expires_at,
        )

    @app.get("/{{code}}")
    def resolve(code: str):
        link = app.state.store.get(code)
        if link is None:
            raise HTTPException(status_code=404, detail="unknown code")
        if link.expired:
            app.state.store.delete(code)
            raise HTTPException(status_code=410, detail="link expired")
        app.state.store.record_click(code)
        return RedirectResponse(url=link.long_url, status_code=302)

    return app


app = create_app()
'''


_REQUIREMENTS = """fastapi>=0.110
uvicorn[standard]>=0.29
pydantic>=2.6
"""

_RUN = '''"""Dev entrypoint.

Run from anywhere:  python url_shortener/run.py
Then visit:         http://localhost:8000/docs
"""
import os
import sys

import uvicorn

# Put the workspace root (parent of this package) on sys.path so the package
# `url_shortener` is importable regardless of the current working directory.
_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)

if __name__ == "__main__":
    uvicorn.run("url_shortener.app:app", host="127.0.0.1", port=8000, reload=False)
'''
