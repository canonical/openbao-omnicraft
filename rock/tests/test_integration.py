#!/usr/bin/env python3
# Copyright 2023 Canonical Ltd.
# See LICENSE file for licensing details.

"""Integration tests to validate that the OpenBao ROCK works as expected."""

import logging
import re
import subprocess
import time
from pathlib import Path

import pytest
import requests
from openbao import OpenBao

logger = logging.getLogger(__name__)


def wait_for_openbao_to_be_available(timeout: int = 30) -> None:
    """Wait for OpenBao to be available."""
    initial_time = time.time()
    openbao = OpenBao("http://localhost:8200")
    while time.time() - initial_time < timeout:
        try:
            if openbao.is_api_available():
                logger.info("OpenBao API is available")
                return
        except Exception:
            pass
        time.sleep(1)
    raise TimeoutError("OpenBao is not available after {} seconds".format(timeout))


@pytest.fixture(scope="module")
def run_container():
    """Start an OpenBao container."""
    subprocess.check_call(
        "docker run -d -p 8200:8200 openbao-rock:test",
        shell=True,
    )


def test_given_openbao_container_running_when_ui_is_enabled_then_ui_is_available(run_container):
    """Validate that UI is available."""
    wait_for_openbao_to_be_available()
    response = requests.get("http://localhost:8200/ui/vault/init")

    assert response.status_code == 200
    assert (
        "OpenBao UI is not available in this binary." not in response.text
    )  # This is the message when UI is disabled  # noqa: E501
    assert "vault/config/environment" in response.text  # This is a common element in the UI


def test_given_openbao_container_running_when_initialize_then_properly_responds_to_commands(
    run_container,
):
    """Runs basic CLI commands to initialize and unseal OpenBao."""
    openbao = OpenBao("http://localhost:8200")

    wait_for_openbao_to_be_available()

    _, unseal_keys = openbao.initialize()

    openbao.unseal(unseal_keys)

    assert openbao.is_initialized()
    assert not openbao.is_sealed()


def _expected_rock_version() -> str:
    """Read the expected OpenBao version from rockcraft.yaml without a leading 'v'."""
    rockcraft_yaml = (Path(__file__).resolve().parent.parent / "rockcraft.yaml").read_text()
    match = re.search(r'^version:\s*["\']?v?([^"\'\s]+)', rockcraft_yaml, re.MULTILINE)
    assert match is not None, "Could not parse version from rockcraft.yaml"
    return match.group(1)


def test_given_openbao_container_running_when_checking_seal_status_then_version_matches_rockcraft(
    run_container,
):
    """Validate that OpenBao reports the injected version from rockcraft.yaml."""
    openbao = OpenBao("http://localhost:8200")
    wait_for_openbao_to_be_available()

    status = openbao.get_seal_status()
    assert status["version"] == _expected_rock_version()


def test_given_openbao_container_running_when_checking_seal_status_then_storage_type_is_pebbledb(
    run_container,
):
    """Validate that OpenBao uses the pebbledb storage backend by default."""
    openbao = OpenBao("http://localhost:8200")
    wait_for_openbao_to_be_available()

    status = openbao.get_seal_status()
    assert status["storage_type"] == "pebbledb"
