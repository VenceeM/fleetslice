"""Shared HTTP handling, so every brand treats errors and secrets the same way."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from printbridge.connectors.base import PrinterError


def header_secret(secret: str) -> str:
    """Reject keys that cannot go in a header, whose error messages would quote them."""
    if not (secret.isascii() and secret.isprintable()):
        raise PrinterError("the API key contains characters that are not allowed")
    return secret


class HttpConnector:
    def __init__(
        self,
        url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        auth: httpx.Auth | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.url = url
        try:
            # trust_env=False: a system HTTP proxy must not intercept LAN traffic.
            # Redirects are not followed, so credentials only go to the saved address.
            self._client = httpx.Client(
                base_url=url,
                timeout=10,
                transport=transport,
                auth=auth,
                headers=headers,
                trust_env=False,
                follow_redirects=False,
            )
        except httpx.InvalidURL as error:
            raise PrinterError(f"invalid printer address: {error}") from error

    def _send(
        self, method: str, path: str, *, allow: tuple[int, ...] = (), **kwargs: Any
    ) -> httpx.Response:
        """Return a 2xx response, or one whose status is listed in allow."""
        try:
            response = self._client.request(method, path, **kwargs)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise PrinterError(f"cannot reach {self.url}: {error}") from error
        code = response.status_code
        if response.is_success or code in allow:
            return response
        if code in (401, 403):
            raise PrinterError(f"{self.url} rejected the API key or password (HTTP {code})")
        if response.is_redirect:
            raise PrinterError(
                f"{self.url} answered with a redirect (HTTP {code}); save the final address"
            )
        raise PrinterError(f"{self.url} answered HTTP {code}")

    @contextmanager
    def _reading(self, server: str) -> Iterator[None]:
        """Turn an unexpected reply into a PrinterError."""
        try:
            yield
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise PrinterError(f"{self.url} is not a {server} server") from error
