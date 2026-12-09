"""Tiny stdlib HTTP helpers shared by the provider adapters.
Errors carry only the status code: provider messages can echo credentials, so they are dropped."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid


class HttpStatusError(Exception):
    def __init__(self, code: int):
        super().__init__(f"HTTP {code}")
        self.code = code


def _open(req: urllib.request.Request, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https endpoints
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise HttpStatusError(exc.code) from None


def post_json(url: str, headers: dict, body: dict, timeout: float) -> dict:
    h = {"Content-Type": "application/json", **headers}
    return _open(urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST"), timeout)


def build_multipart(fields: dict, file: tuple[str, str, bytes, str]) -> tuple[bytes, str]:
    """file = (field_name, filename, data, content_type). Returns (body, content_type_header)."""
    boundary = uuid.uuid4().hex
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    name, filename, data, ctype = file
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                 f"Content-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def post_multipart(url: str, headers: dict, fields: dict, file: tuple[str, str, bytes, str], timeout: float) -> dict:
    body, ctype = build_multipart(fields, file)
    return _open(urllib.request.Request(url, data=body, headers={"Content-Type": ctype, **headers}, method="POST"), timeout)
