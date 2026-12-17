"""Shared HTTP handling, so every brand treats errors and secrets the same way."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from printbridge.connectors.base import NotSent, PrinterError, Status, Unconfirmed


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
        self._transport = transport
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
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            raise NotSent(f"cannot reach {self.url}: {error}") from error
        except httpx.InvalidURL as error:
            raise NotSent(f"cannot reach {self.url}: {error}") from error
        except httpx.HTTPError as error:
            raise Unconfirmed(f"cannot reach {self.url}: {error}") from error
        code = response.status_code
        if response.is_success or code in allow:
            return response
        if code in (401, 403):
            raise PrinterError(f"{self.url} rejected the API key or password (HTTP {code})")
        if response.is_redirect:
            raise PrinterError(
                f"{self.url} answered with a redirect (HTTP {code}); save the final address"
            )
        failure = Unconfirmed if code >= 500 else PrinterError
        raise failure(f"{self.url} answered HTTP {code}")

    def print_marker(self, status: Status) -> str:
        return f"{status.state}|{status.filename}|{status.job_ref}"

    def filaments(self) -> None:
        return None

    def _image(self, address: str) -> bytes | None:
        """Fetch a camera picture, only from the printer's own host.

        The address comes from the printer, so it must not be able to send us elsewhere,
        and the saved credentials only go to the saved origin.
        """
        base = httpx.URL(self.url)
        try:
            target = base.join(address)
        except httpx.InvalidURL:
            return None
        if target.scheme not in ("http", "https") or target.host != base.host:
            return None
        if (target.scheme, target.port) == (base.scheme, base.port):
            response = self._send("GET", str(target))
        else:
            try:
                with httpx.Client(transport=self._transport, timeout=10, trust_env=False) as plain:
                    response = plain.get(target)
            except httpx.HTTPError as error:
                raise PrinterError(f"cannot reach the camera: {error}") from error
        is_image = response.headers.get("Content-Type", "").startswith("image/")
        return response.content if response.is_success and is_image else None

    @contextmanager
    def _reading(self, server: str) -> Iterator[None]:
        """Turn an unexpected reply into a PrinterError."""
        try:
            yield
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise PrinterError(f"{self.url} is not a {server} server") from error
