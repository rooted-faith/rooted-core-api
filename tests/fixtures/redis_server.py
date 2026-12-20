"""A disposable Redis server exposing DB 0 only."""

import asyncio
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator

import pytest
from redis.asyncio import from_url as redis_from_url

REDIS_IMAGE = "redis:7.4-alpine"
CONTAINER_PREFIX = "rooted-redis-int"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _docker_available() -> bool:
    try:
        result = subprocess.run(["docker", "info"], capture_output=True, check=False, timeout=10)
    except FileNotFoundError, subprocess.TimeoutExpired, OSError:
        return False
    return result.returncode == 0


async def _ping_redis(url: str) -> None:
    client = redis_from_url(url, encoding="utf-8", decode_responses=True)
    try:
        await client.ping()
    finally:
        await client.aclose()


def _wait_for_redis(url: str, timeout_seconds: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            asyncio.run(_ping_redis(url))
            return
        except Exception as error:  # noqa: BLE001
            last_error = error
            time.sleep(0.2)
    raise TimeoutError(f"Redis at {url} not ready: {last_error}")


def _start_redis() -> tuple[str, str]:
    port = _free_port()
    name = f"{CONTAINER_PREFIX}-{uuid.uuid4().hex[:8]}"
    url = f"redis://127.0.0.1:{port}"
    run = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:6379",
            REDIS_IMAGE,
            "redis-server",
            "--databases",
            "1",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        pytest.skip(f"Could not start Redis container: {run.stderr.strip()}")
    _wait_for_redis(url)
    return url, name


def _stop_redis(name: str) -> None:
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    if not _docker_available():
        pytest.skip("Docker is not available")
    url, name = _start_redis()
    try:
        yield url
    finally:
        _stop_redis(name)
