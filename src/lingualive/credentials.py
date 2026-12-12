"""Secret storage boundary.

Runtime code receives a CredentialStore abstraction. The production store is
explicitly the Windows Credential Manager backend; tests use an in-memory
implementation. Keys are never written to config, logs, exports, or argv.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Protocol

SERVICE_NAME = "LinguaLive/AzureTranslator"


class CredentialStore(Protocol):
    def set_key(self, profile_id: str, key: str) -> None: ...

    def get_key(self, profile_id: str) -> str | None: ...

    def delete_key(self, profile_id: str) -> None: ...


@dataclass(slots=True)
class MemoryCredentialStore:
    values: dict[str, str]

    def __init__(self) -> None:
        self.values = {}

    def set_key(self, profile_id: str, key: str) -> None:
        self.values[profile_id] = key

    def get_key(self, profile_id: str) -> str | None:
        return self.values.get(profile_id)

    def delete_key(self, profile_id: str) -> None:
        self.values.pop(profile_id, None)


class WindowsCredentialStore:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows Credential Manager backend is required on this build")
        import keyring
        from keyring.backends.Windows import WinVaultKeyring

        self._keyring = WinVaultKeyring()
        if self._keyring.priority <= 0:  # pragma: no cover - defensive backend check
            raise RuntimeError("Windows Credential Manager backend is unavailable")
        self._module = keyring

    def _name(self, profile_id: str) -> str:
        return f"{SERVICE_NAME}/{profile_id}"

    def set_key(self, profile_id: str, key: str) -> None:
        self._keyring.set_password(self._name(profile_id), "azure-translator", key)

    def get_key(self, profile_id: str) -> str | None:
        return self._keyring.get_password(self._name(profile_id), "azure-translator")

    def delete_key(self, profile_id: str) -> None:
        try:
            self._keyring.delete_password(self._name(profile_id), "azure-translator")
        except Exception:
            return


def default_credential_store() -> CredentialStore:
    return WindowsCredentialStore()
