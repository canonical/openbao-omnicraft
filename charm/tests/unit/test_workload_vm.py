#!/usr/bin/env python3
# Copyright 2024 Canonical Ltd.
# See LICENSE file for licensing details.

import io
import subprocess
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import DEFAULT, MagicMock, patch

import pytest
from charmlibs import snap

from core.base_workload import WorkloadError
from workload_vm import OpenBaoVMWorkload


@pytest.fixture
def snapd() -> Iterator[dict[str, MagicMock]]:
    """Patch the snap operations the workload uses; ensure_installed reports a change."""
    with patch.multiple(
        "workload_vm.snap",
        ensure_installed=DEFAULT,
        hold=DEFAULT,
        start=DEFAULT,
        stop=DEFAULT,
        restart=DEFAULT,
    ) as mocks:
        mocks["ensure_installed"].return_value = True
        yield mocks


@pytest.fixture
def service_active() -> Iterator[MagicMock]:
    """Patch `systemctl is-active`; set `return_value.returncode` to 0 for an active unit."""
    with patch("workload_vm.subprocess.run") as run:
        run.return_value = MagicMock(returncode=3)
        yield run


@pytest.fixture
def workload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> OpenBaoVMWorkload:
    """Return the machine workload, with its files under tmp_path."""
    monkeypatch.setattr("workload_vm.HSM_LIB_DIR", str(tmp_path / "hsm"))
    monkeypatch.setattr("workload_vm.HSM_LIB_DIGEST_PATH", str(tmp_path / "hsm.sha256"))
    monkeypatch.setattr("workload_vm.LOGROTATE_PATH", tmp_path / "logrotate")
    monkeypatch.setattr("workload_vm.OPENBAO_ENV_PATH", str(tmp_path / "openbao.env"))
    monkeypatch.setattr("workload_vm.SYSTEMD_CREDENTIAL_STORE", tmp_path / "credstore")
    monkeypatch.setattr("workload_vm.SYSTEMD_DROP_IN_DIR", str(tmp_path / "dropin"))
    monkeypatch.setattr(
        "workload_vm.SYSTEMD_DROP_IN_FILE_PATH", str(tmp_path / "dropin" / "10-charm.conf")
    )
    monkeypatch.setattr(
        "workload_vm.SYSTEMD_MEMORY_DROP_IN_FILE_PATH", str(tmp_path / "dropin" / "20-memory.conf")
    )
    return OpenBaoVMWorkload()


class TestInstall:
    def test_given_pinned_revision_installed_when_install_then_snap_is_untouched(
        self,
        workload: OpenBaoVMWorkload,
        snapd: dict[str, MagicMock],
        service_active: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr("workload_vm.SNAP_REVISION", "36")
        monkeypatch.setattr(OpenBaoVMWorkload, "make_dir", MagicMock())
        snapd["ensure_installed"].return_value = False
        service_active.return_value.returncode = 0

        workload.install()

        snapd["hold"].assert_not_called()
        snapd["stop"].assert_not_called()

    def test_given_snap_not_installed_when_install_then_it_is_installed_held_and_stopped(
        self,
        workload: OpenBaoVMWorkload,
        snapd: dict[str, MagicMock],
        service_active: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr("workload_vm.SNAP_REVISION", "36")
        monkeypatch.setattr("workload_vm.SNAP_CHANNEL", "2/edge")
        monkeypatch.setattr(OpenBaoVMWorkload, "make_dir", MagicMock())
        service_active.return_value.returncode = 0

        workload.install()

        snapd["ensure_installed"].assert_called_once_with(
            "openbao", channel="2/edge", revision="36"
        )
        snapd["hold"].assert_called_once_with("openbao")
        snapd["stop"].assert_called_once_with("openbao")

    def test_given_no_pinned_revision_when_install_then_latest_revision_of_channel_is_installed(
        self,
        workload: OpenBaoVMWorkload,
        snapd: dict[str, MagicMock],
        service_active: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr("workload_vm.SNAP_REVISION", "")
        monkeypatch.setattr("workload_vm.SNAP_CHANNEL", "2/stable")
        monkeypatch.setattr(OpenBaoVMWorkload, "make_dir", MagicMock())

        workload.install()

        snapd["ensure_installed"].assert_called_once_with(
            "openbao", channel="2/stable", revision=None
        )
        snapd["stop"].assert_not_called()

    def test_given_snap_error_when_install_then_workload_error_is_raised(
        self,
        workload: OpenBaoVMWorkload,
        snapd: dict[str, MagicMock],
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setattr(OpenBaoVMWorkload, "make_dir", MagicMock())
        snapd["ensure_installed"].side_effect = snap.Error("no snapd")

        with pytest.raises(WorkloadError):
            workload.install()


class TestService:
    @pytest.mark.parametrize("returncode, running", [(0, True), (3, False), (4, False)])
    def test_when_is_running_then_systemd_unit_state_is_reported(
        self,
        workload: OpenBaoVMWorkload,
        service_active: MagicMock,
        returncode: int,
        running: bool,
    ):
        service_active.return_value.returncode = returncode

        assert workload.is_running() is running
        service_active.assert_called_once_with(
            ["systemctl", "is-active", "--quiet", "snap.openbao.server.service"], check=False
        )

    def test_when_start_then_server_service_is_started(
        self, workload: OpenBaoVMWorkload, snapd: dict[str, MagicMock]
    ):
        workload.start()

        snapd["start"].assert_called_once_with("openbao", "server")

    @pytest.mark.parametrize("operation", ["start", "stop"])
    def test_given_snap_error_when_start_or_stop_then_workload_error_is_raised(
        self, workload: OpenBaoVMWorkload, snapd: dict[str, MagicMock], operation: str
    ):
        snapd[operation].side_effect = snap.Error("boom")

        with pytest.raises(WorkloadError):
            getattr(workload, operation)()


class TestLogRotation:
    @pytest.mark.parametrize("frequency", ["daily", "weekly", "monthly"])
    def test_given_valid_frequency_when_configure_log_rotation_then_syslog_rotation_is_written(
        self, workload: OpenBaoVMWorkload, tmp_path: Path, frequency: str
    ):
        workload.configure_log_rotation(frequency)

        content = (tmp_path / "logrotate").read_text()
        assert content.startswith("/var/log/syslog\n")
        assert f"    {frequency}\n" in content
        assert "rotate 7" in content
        assert "maxsize 10M" in content

    def test_given_invalid_frequency_when_configure_log_rotation_then_error_is_raised(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        with pytest.raises(ValueError):
            workload.configure_log_rotation("hourly")

        assert not (tmp_path / "logrotate").exists()


class TestConfigureService:
    @pytest.fixture(autouse=True)
    def subprocess_run(self):
        with patch("workload_vm.subprocess.run") as run:
            self.run = run
            yield

    def credentials_supported(self, supported: bool) -> None:
        def run(command: list, **kwargs: object) -> MagicMock:
            if command[:2] == ["systemd-creds", "setup"] and not supported:
                raise subprocess.CalledProcessError(1, command)
            return MagicMock(returncode=0, stdout="")

        self.run.side_effect = run

    def test_given_no_token_nor_proxy_when_configure_service_then_drop_in_is_removed(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        drop_in = tmp_path / "dropin" / "10-charm.conf"
        drop_in.parent.mkdir()
        drop_in.write_text("[Service]\n")
        (tmp_path / "openbao.env").write_text("export BAO_TOKEN=x\n")

        assert workload.configure_service(None, {}) is False

        assert not drop_in.exists()
        assert not (tmp_path / "openbao.env").exists()

    @pytest.mark.parametrize(
        "token, proxy", [(None, {}), ("my token", {}), (None, {"HTTPS_PROXY": "http://proxy"})]
    )
    def test_given_any_environment_when_configure_service_then_swap_is_disabled(
        self, workload: OpenBaoVMWorkload, tmp_path: Path, token: str | None, proxy: dict
    ):
        self.credentials_supported(False)

        workload.configure_service(token, proxy)

        drop_in = (tmp_path / "dropin" / "20-memory.conf").read_text()
        assert drop_in == "[Service]\nMemorySwapMax=0\n"
        self.run.assert_any_call(["systemctl", "daemon-reload"], check=True)

    def test_given_only_swap_drop_in_missing_when_configure_service_then_no_restart_is_needed(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        self.credentials_supported(False)
        workload.configure_service(None, {"HTTPS_PROXY": "http://proxy"})
        (tmp_path / "dropin" / "20-memory.conf").unlink()
        self.run.reset_mock()

        assert workload.configure_service(None, {"HTTPS_PROXY": "http://proxy"}) is False
        assert (tmp_path / "dropin" / "20-memory.conf").exists()
        self.run.assert_any_call(["systemctl", "daemon-reload"], check=True)

    def test_given_token_and_credentials_supported_when_configure_service_then_token_is_a_credential(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        self.credentials_supported(True)

        assert workload.configure_service("my token", {"HTTP_PROXY": "http://proxy"}) is True

        drop_in = (tmp_path / "dropin" / "10-charm.conf").read_text()
        assert "LoadCredentialEncrypted=external_openbao_token" in drop_in
        assert 'Environment=HTTP_PROXY="http://proxy"' in drop_in
        assert "my token" not in drop_in
        assert "external_openbao_token" in (tmp_path / "openbao.env").read_text()
        encrypt = [
            c for c in self.run.call_args_list if c.args[0][:2] == ["systemd-creds", "encrypt"]
        ]
        assert encrypt[0].kwargs["input"] == "my token"
        self.run.assert_any_call(["systemctl", "daemon-reload"], check=True)

    def test_given_token_without_credentials_support_when_configure_service_then_token_is_in_environment(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        self.credentials_supported(False)

        assert workload.configure_service("my token", {}) is True

        drop_in = (tmp_path / "dropin" / "10-charm.conf").read_text()
        assert 'Environment=BAO_TOKEN="my token"' in drop_in
        assert 'Environment=VAULT_TOKEN="my token"' in drop_in

    def test_given_unchanged_environment_when_configure_service_then_nothing_changes(
        self, workload: OpenBaoVMWorkload
    ):
        self.credentials_supported(False)
        workload.configure_service(None, {"HTTPS_PROXY": "http://proxy"})
        self.run.reset_mock()

        assert workload.configure_service(None, {"HTTPS_PROXY": "http://proxy"}) is False
        assert ["systemctl", "daemon-reload"] not in [c.args[0] for c in self.run.call_args_list]


class TestHSMLib:
    ELF = b"\x7fELF" + b"\0" * 12

    def softhsm_archive(self, tmp_path: Path, library: bytes, token: bytes) -> Path:
        """Write the documented SoftHSM layout as hsm-lib.tar.gz and return it."""
        archive = tmp_path / "hsm-lib.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for name, data in (("libsofthsm2.so", library), ("tokens/token/object", token)):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return archive

    def test_given_single_shared_object_when_install_hsm_lib_then_it_is_the_module(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        module = tmp_path / "libykcs11.so"
        module.write_bytes(self.ELF)

        assert workload.install_hsm_lib(module) is True
        assert workload.get_hsm_module_path(module, None) == str(tmp_path / "hsm" / "libykcs11.so")

    def test_given_archive_with_unsafe_path_when_install_hsm_lib_then_nothing_is_installed(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        archive = tmp_path / "hsm-lib.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("../escape.so", self.ELF)

        assert workload.install_hsm_lib(archive) is False
        assert not (tmp_path / "escape.so").exists()
        assert not (tmp_path / "hsm.new").exists()
        assert workload.get_hsm_module_path(archive, None) is None

    def test_given_resource_not_installed_when_get_hsm_module_path_then_nothing_is_written(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        archive = self.softhsm_archive(tmp_path, self.ELF, b"seed")

        assert workload.get_hsm_module_path(archive, "libsofthsm2.so") is None
        assert not (tmp_path / "hsm").exists()

    def test_given_unchanged_resource_when_install_hsm_lib_then_it_is_not_reinstalled(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        archive = self.softhsm_archive(tmp_path, self.ELF, b"seed")
        workload.install_hsm_lib(archive)
        token = tmp_path / "hsm" / "tokens" / "token" / "object"
        token.write_bytes(b"rotated key")

        with patch.object(OpenBaoVMWorkload, "_extract_archive") as extract:
            assert workload.install_hsm_lib(archive) is True

        extract.assert_not_called()
        assert token.read_bytes() == b"rotated key"

    def test_given_updated_resource_when_install_hsm_lib_then_library_is_replaced_and_tokens_kept(
        self, workload: OpenBaoVMWorkload, tmp_path: Path
    ):
        workload.install_hsm_lib(self.softhsm_archive(tmp_path, self.ELF, b"seed"))
        hsm = tmp_path / "hsm"
        (hsm / "tokens" / "token" / "object").write_bytes(b"rotated key")
        (hsm / "tokens" / "token" / "new-key").write_bytes(b"added at runtime")
        updated = self.softhsm_archive(tmp_path, self.ELF + b"v2", b"seed")

        assert workload.install_hsm_lib(updated) is True

        assert (hsm / "libsofthsm2.so").read_bytes() == self.ELF + b"v2"
        assert (hsm / "tokens" / "token" / "object").read_bytes() == b"rotated key"
        assert (hsm / "tokens" / "token" / "new-key").read_bytes() == b"added at runtime"
        assert not (tmp_path / "hsm.old").exists()
        assert workload.get_hsm_module_path(updated, "libsofthsm2.so") == str(
            hsm / "libsofthsm2.so"
        )

    def test_given_snap_ships_unsupported_plugin_when_pkcs11_kms_plugin_then_none(
        self, workload: OpenBaoVMWorkload, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        (tmp_path / "plugin").write_bytes(b"plugin")
        (tmp_path / "version").write_text("unsupported\n")
        monkeypatch.setattr("workload_vm.PKCS11_KMS_PLUGIN_PATH", str(tmp_path / "plugin"))
        monkeypatch.setattr(
            "workload_vm.PKCS11_KMS_PLUGIN_VERSION_PATH", str(tmp_path / "version")
        )

        assert workload.pkcs11_kms_plugin() is None
