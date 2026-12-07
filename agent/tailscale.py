"""
PerfLink away from home, through Tailscale.

Tailscale (free, https://tailscale.com) puts the PC and the phone on one private network wherever they
are: home Wi-Fi, office, mobile data. Each device gets an address in 100.64.0.0/10. PerfLink sends the
PC's Tailscale address to the phone with every update; the phone remembers it and switches to it when
the home Wi-Fi address can't be reached (and back when it can).

Windows often files the Tailscale adapter as a *Public* network, where Python may be blocked (an old
"allow access?" pop-up that was closed). Tailscale only connects your own signed-in devices, so
PerfLink marks that adapter Private: then phones can reach PerfLink through it.

Testing: PERFLINK_TEST_TAILSCALE_IP sets the address reported (no Tailscale needed).
"""
from __future__ import annotations

import ipaddress
import os
import socket
import subprocess
import threading
import time

import psutil

CGNAT = ipaddress.ip_network("100.64.0.0/10")   # Tailscale's address range
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_ip(if_addrs: dict | None = None) -> str | None:
    """This PC's Tailscale IPv4 address, or None when Tailscale isn't installed / connected."""
    test = os.environ.get("PERFLINK_TEST_TAILSCALE_IP")
    if test:
        return test
    addrs = if_addrs if if_addrs is not None else psutil.net_if_addrs()
    found = []
    for name, entries in addrs.items():
        for a in entries:
            if getattr(a, "family", None) != socket.AF_INET:
                continue
            try:
                if ipaddress.ip_address(a.address) in CGNAT:
                    found.append((0 if "tailscale" in name.lower() else 1, a.address))
            except ValueError:
                continue
    return sorted(found)[0][1] if found else None


# Marks the Tailscale adapter Private (needs administrator rights, which PerfLink starts with).
PRIVATE_PS = r"""
$p = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceAlias -like '*Tailscale*' }
if (-not $p) { 'no tailscale'; return }
if ($p.NetworkCategory -eq 'Private') { 'ok'; return }
try { $p | Set-NetConnectionProfile -NetworkCategory Private -ErrorAction Stop; 'set private' } catch { "failed: $($_.Exception.Message)" }
"""


class Tailscale:
    def __init__(self, notify=None, manage_firewall: bool = False, interval: float = 600) -> None:
        self.notify = notify or (lambda title, text: None)
        self.ip = find_ip()
        self._checked = 0.0
        if manage_firewall:
            threading.Thread(target=self._loop, args=(interval,), daemon=True).start()

    def current_ip(self) -> str | None:
        """Re-read at most every 30 s (Tailscale can be switched on or off any time)."""
        if time.monotonic() - self._checked > 30:
            self._checked = time.monotonic()
            try:
                self.ip = find_ip()
            except Exception:  # noqa: BLE001
                pass
        return self.ip

    def make_private(self) -> str:
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PRIVATE_PS],
                                 capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW).stdout.strip()
        except Exception as e:  # noqa: BLE001
            out = f"failed: {e}"
        if out == "set private":
            print("[tailscale] marked the Tailscale network Private so phones can reach PerfLink through it")
            self.notify("PerfLink", "Tailscale is ready: your phone can now reach PerfLink away from home")
        elif out.startswith("failed"):
            print(f"[tailscale] couldn't mark the Tailscale network Private: {out}")
        return out

    def _loop(self, interval: float) -> None:
        time.sleep(20)
        while True:   # Tailscale may be installed later: keep checking
            if self.current_ip():
                self.make_private()
            time.sleep(interval)
