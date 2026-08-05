"""
Integration test fixtures: spin up the real payer, cql-engine, and provider
services as subprocesses on dedicated test ports, wait for them to become
healthy, and tear them down after the test session. This exercises the
actual HTTP + CQL evaluation contract between the services rather than
mocking any of it.
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
import time

import httpx
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CQL_ENGINE_DIR = os.path.join(REPO_ROOT, "cql-engine")

PAYER_PORT = 8091
PROVIDER_PORT = 8090
# cql-engine's port (8082) is hardcoded in Main.java -- no --port/PORT override exists, so
# this must match it exactly (and can collide with a locally-running dev instance on 8082).
CQL_ENGINE_PORT = 8082

PAYER_URL = f"http://127.0.0.1:{PAYER_PORT}"
PROVIDER_URL = f"http://127.0.0.1:{PROVIDER_PORT}"
CQL_ENGINE_URL = f"http://127.0.0.1:{CQL_ENGINE_PORT}"


def _wait_for_health(url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            resp = httpx.get(f"{url}/health", timeout=1.0)
            if resp.status_code == 200:
                return
        except httpx.HTTPError as exc:
            last_error = exc
        time.sleep(0.2)
    raise RuntimeError(f"Service at {url} did not become healthy in time: {last_error}")


def _runnable_jars() -> list[str]:
    """The shade plugin leaves both the shaded jar (runnable, has all deps) and an
    'original-*.jar' backup (not runnable, no deps) in target/ -- only the former qualifies."""
    return [
        j
        for j in glob.glob(os.path.join(CQL_ENGINE_DIR, "target", "*.jar"))
        if not os.path.basename(j).startswith("original-")
        and not j.endswith(("-sources.jar", "-javadoc.jar"))
    ]


def _java_major_version(java_bin: str) -> int | None:
    try:
        out = subprocess.run(
            [java_bin, "-version"], capture_output=True, text=True, timeout=5
        ).stderr
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return None
    match = re.search(r'version "(\d+)', out)
    return int(match.group(1)) if match else None


def _java17_plus_executable() -> str:
    """cql-engine's dependencies require JDK 17+. `/usr/libexec/java_home -v 17+` is not
    trustworthy here -- on a machine with only JDK 11 registered it silently returns that
    JDK 11 home instead of failing, so every candidate's actual version is verified below
    rather than trusting the lookup that produced it."""
    candidates = ["java"]
    try:
        brew_prefix = subprocess.run(
            ["brew", "--prefix", "openjdk"], capture_output=True, text=True, check=True
        ).stdout.strip()
        candidates.insert(0, os.path.join(brew_prefix, "libexec", "openjdk.jdk", "Contents", "Home", "bin", "java"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    try:
        home = subprocess.run(
            ["/usr/libexec/java_home", "-v", "17+"], capture_output=True, text=True, check=True
        ).stdout.strip()
        candidates.insert(0, os.path.join(home, "bin", "java"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass

    for candidate in candidates:
        version = _java_major_version(candidate)
        if version is not None and version >= 17:
            return candidate

    raise RuntimeError(
        "No JDK 17+ found (checked java_home -v 17+, 'brew --prefix openjdk', and PATH). "
        "cql-engine requires JDK 17+ to run -- install one (e.g. `brew install openjdk`)."
    )


def _find_or_build_cql_engine_jar() -> str:
    jars = _runnable_jars()
    if jars:
        return jars[0]

    subprocess.run(
        ["mvn", "-q", "-DskipTests", "package"],
        cwd=CQL_ENGINE_DIR,
        check=True,
    )
    jars = _runnable_jars()
    if not jars:
        raise RuntimeError("mvn package did not produce a runnable jar under cql-engine/target/")
    return jars[0]


@pytest.fixture(scope="session")
def services():
    env = os.environ.copy()

    cql_engine_jar = _find_or_build_cql_engine_jar()
    java_bin = _java17_plus_executable()
    cql_engine_proc = subprocess.Popen(
        [java_bin, "-jar", cql_engine_jar],
        cwd=CQL_ENGINE_DIR,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    payer_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "payer.main:app", "--port", str(PAYER_PORT)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    provider_env = {
        **env,
        "PAYER_BASE_URL": PAYER_URL,
        "CQL_ENGINE_BASE_URL": CQL_ENGINE_URL,
        "PROVIDER_BASE_URL": PROVIDER_URL,
    }
    provider_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "provider.main:app", "--port", str(PROVIDER_PORT)],
        cwd=REPO_ROOT,
        env=provider_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_health(CQL_ENGINE_URL, timeout=30.0)
        _wait_for_health(PAYER_URL)
        _wait_for_health(PROVIDER_URL)
        yield {"payer": PAYER_URL, "provider": PROVIDER_URL, "cql_engine": CQL_ENGINE_URL}
    finally:
        for proc in (cql_engine_proc, payer_proc, provider_proc):
            proc.terminate()
        for proc in (cql_engine_proc, payer_proc, provider_proc):
            proc.wait(timeout=10)
