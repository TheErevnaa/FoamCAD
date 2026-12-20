# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-8: an opt-in update check that never runs on its own.

Off by default and air-gap safe: nothing contacts the network unless the user turned
``UpdateCheckEnabled`` on, set ``UpdateFeedUrl`` to a feed they trust (a JSON file
``{"version": "x.y.z", "url": "..."}``), and chose Help > Check for Updates. There is
no background polling and no URL baked into the product. ``check`` takes the fetcher as
an argument, so it is testable without a network.
"""

from __future__ import annotations

import json
import os
import re

PREF_PATH = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
TIMEOUT_S = 5.0


def _version(text) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(text))[:4])


def installed_version(config_get) -> str:
    """BUG-4599: the product version is branding.xml's ExeVersion (FoamApp.ConfigGet), not the foamcad package's
    ``__version__`` (0.0.1), which made a 1.1.0 feed read as newer than the installed 1.1.0."""
    try:
        version = str(config_get("ExeVersion") or "").strip()
    except Exception:  # noqa: BLE001 - no application config: fall back to the package
        version = ""
    if version:
        return version
    from foamcad import __version__  # noqa: PLC0415

    return __version__


def installer_opt_in(read=None) -> bool:
    """True when the installer's "Allow Help > Check for Updates" component was ticked (Windows registry)."""
    if read is None:  # pragma: no cover - Windows registry
        try:
            import winreg
        except ImportError:
            return False

        def read(hive):
            with winreg.OpenKey(hive, r"Software\FoamCAD") as key:
                return winreg.QueryValueEx(key, "UpdateCheck")[0]

        hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    else:
        hives = ("user", "machine")
    for hive in hives:
        try:
            if int(read(hive)) == 1:
                return True
        except (OSError, ValueError, TypeError):
            continue
    return False


def fetch_url(url: str) -> str:  # pragma: no cover - network
    from urllib.request import Request, urlopen

    with urlopen(Request(url, headers={"User-Agent": "FoamCAD-update-check"}), timeout=TIMEOUT_S) as response:
        return response.read(65536).decode("utf-8", "replace")


def _unreachable(exc) -> str:
    """D-B027-8: why the feed was not read, in words: the system's error text carried a full local path."""
    reason = getattr(exc, "reason", exc)  # urlopen wraps the cause in a URLError
    if isinstance(reason, FileNotFoundError):
        return "there is no file at the feed address"
    if isinstance(reason, PermissionError):
        return "the feed file cannot be read (no permission)"
    if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
        return "the server did not answer in time"
    return "the network or the server did not answer"


def check(enabled: bool, url: str, current: str, fetch=fetch_url) -> dict:
    """{"status": disabled|no-feed|bad-feed|unreachable|current|newer, "message", ...}."""
    if not enabled:
        return {"status": "disabled", "message": "Update checks are off. Turn on 'Check for updates' in "
                "FoamCAD Options and set a feed address; FoamCAD never checks by itself."}
    url = (url or "").strip()
    if not url:
        return {"status": "no-feed", "message": "No update feed address is set. Enter the address of your "
                "update feed (a JSON file with the newest version) in FoamCAD Options."}
    if not url.lower().startswith(("https://", "http://", "file://")):
        return {"status": "bad-feed", "message": f"The feed address {url!r} must start with https://, "
                "http:// or file://."}
    try:
        data = json.loads(fetch(url))
        newest = str(data["version"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, OSError):
            return {"status": "unreachable", "message": f"The update feed could not be reached: {_unreachable(exc)}. "
                    "FoamCAD works offline; try again when the network is available."}
        return {"status": "bad-feed", "message": "The update feed is not valid JSON with a 'version' "
                f"(for example {{\"version\": \"0.12.0\"}}): {exc}"}
    if _version(newest) > _version(current):
        return {"status": "newer", "message": f"FoamCAD {newest} is available (you have {current}).",
                "version": newest, "url": str(data.get("url", ""))}
    return {"status": "current", "message": f"FoamCAD {current} is up to date.", "version": newest}


def check_async(enabled: bool, url: str, current: str, on_done, fetch=fetch_url, parent=None):  # pragma: no cover - Qt
    """BUG-2191: run ``check`` on a worker thread and call ``on_done(result)`` on the GUI thread.

    The result crosses back as a queued Qt signal; the GUI thread never waits for the network. Returns the relay
    object (hold a reference until *on_done* has run).
    """
    import threading

    from PySide6 import QtCore  # noqa: PLC0415

    class _Relay(QtCore.QObject):
        done = QtCore.Signal(object)

    relay = _Relay(parent)
    relay.done.connect(lambda result: (on_done(result), relay.deleteLater()), QtCore.Qt.QueuedConnection)

    # BUG-2207: a Python thread doing the https fetch holds the GIL through the TLS setup (on Windows loading the
    # certificate store takes 100-200 ms in one native call), and the GUI thread stalls when it next needs Python.
    # Qt's network stack does the transfer on its own threads without the GIL; the thread path stays for file://,
    # an injected `fetch`, FOAMCAD_UPDATE_FETCH=thread and a build without QtNetwork.
    if (fetch is fetch_url and enabled and (url or "").strip().lower().startswith(("https://", "http://"))
            and os.environ.get("FOAMCAD_UPDATE_FETCH") != "thread"):
        try:
            from PySide6 import QtNetwork  # noqa: PLC0415

            manager = QtNetwork.QNetworkAccessManager(relay)
            request = QtNetwork.QNetworkRequest(QtCore.QUrl(url.strip()))
            request.setRawHeader(b"User-Agent", b"FoamCAD-update-check")
            request.setTransferTimeout(int(TIMEOUT_S * 1000))
            reply = manager.get(request)

            def finished():
                try:
                    if reply.error() != QtNetwork.QNetworkReply.NoError:
                        raise OSError(reply.errorString())
                    text = bytes(reply.readAll().data())[:65536].decode("utf-8", "replace")
                    result = check(enabled, url, current, lambda _url: text)
                except Exception as exc:  # noqa: BLE001 - always answer the user
                    result = check(enabled, url, current, lambda _url, _exc=exc: (_ for _ in ()).throw(
                        _exc if isinstance(_exc, OSError) else OSError(str(_exc))))
                reply.deleteLater()
                relay.done.emit(result)

            reply.finished.connect(finished)
            return relay
        except Exception:  # noqa: BLE001 - no QtNetwork: the thread path below
            pass

    def work():
        try:
            result = check(enabled, url, current, fetch)
        except Exception as exc:  # noqa: BLE001 - always answer the user
            result = {"status": "unreachable", "message": f"The update check failed ({exc})."}
        relay.done.emit(result)

    threading.Thread(target=work, name="FoamCAD-update-check", daemon=True).start()
    return relay
