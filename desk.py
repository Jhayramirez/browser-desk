"""Browser desk: tells 21snaps which Linken Sphere browsers are open on this VPS.

It only reads Linken's local API. It never opens, closes, or switches anything.

    python desk.py           run the desk
    python desk.py rename    change the VPS name or desk key, then run
    python desk.py check     show what Linken returns, send nothing
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / "config.json"
DEFAULTS = {
    "vps": "",
    "desk_id": "",
    "desk_key": "",
    "server": "https://21snaps.laravel.cloud",
    "linken_port": 40080,
    "every_seconds": 30,
}
OPEN_STATUSES = {"running", "started", "open", "warmup", "automationrunning"}
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def machine_id() -> str:
    """Different on every VPS, so a copied folder never reports as the old VPS."""
    parts = [socket.gethostname(), str(uuid.getnode())]
    if os.name == "nt":
        import winreg

        try:
            access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
                parts.append(str(winreg.QueryValueEx(key, "MachineGuid")[0]))
        except OSError:
            pass
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def load_config() -> dict:
    config = dict(DEFAULTS)
    if CONFIG.exists():
        config.update(json.loads(CONFIG.read_text(encoding="utf-8-sig")))
    return config


def ask(question: str, current: str) -> str:
    while True:
        answer = input(f"{question}{f' [{current}]' if current else ''}: ").strip() or current
        if answer:
            return answer


def setup(config: dict, rename: bool) -> dict:
    here = os.environ.get("BROWSER_DESK_ID") or machine_id()
    copied = bool(config["desk_id"]) and config["desk_id"] != here
    if copied and not rename:
        print(f"This folder came from {config['vps']}. Give this VPS its own name.")
    if rename or copied or not config["vps"]:
        config["vps"] = ask("VPS name", "" if copied else config["vps"])[:80]
    if rename or not config["desk_key"]:
        config["desk_key"] = ask("Desk key (21snaps > Accounts > VPS desks)", config["desk_key"])
    config["desk_id"] = here
    CONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config


def linken(config: dict, path: str):
    url = f"http://127.0.0.1:{int(config['linken_port'])}{path}"
    with LOCAL.open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=15) as response:
        return json.loads(response.read().decode("utf-8") or "null")


def is_open(session: dict) -> bool:
    status = str(session.get("status") or "").lower().replace("_", "").replace(" ", "")
    return status in OPEN_STATUSES or bool(session.get("debug_port"))


def read_linken(config: dict) -> tuple[dict | None, list[dict]]:
    """The desktop Linken is viewing, and the browsers open in it."""

    def active() -> dict:
        desktops = linken(config, "/desktops")
        if not isinstance(desktops, list):
            raise ValueError("Linken did not return its desktops.")
        return next((d for d in desktops if isinstance(d, dict) and d.get("is_active")), {})

    desktop = active()
    sessions = linken(config, "/sessions")
    if not isinstance(sessions, list):
        raise ValueError("Linken did not return its sessions.")
    # Someone switched teams between the two reads, so the browsers could get the wrong team.
    if active().get("uuid") != desktop.get("uuid"):
        raise ValueError("The Linken team was just switched. Reading again next time.")

    browsers = [
        {"uuid": str(s["uuid"]), "name": str(s.get("name") or "Untitled")}
        for s in sessions
        if isinstance(s, dict) and s.get("uuid") and is_open(s)
    ]
    return {
        "uuid": str(desktop.get("uuid") or ""),
        "name": str(desktop.get("name") or ""),
        "team": str(desktop.get("team_name") or ""),
    }, browsers


def send(config: dict, desktop: dict | None, browsers: list[dict]) -> None:
    body = {
        "desk_id": config["desk_id"],
        "vps": config["vps"],
        "linken_ok": desktop is not None,
        "desktop": desktop,
        "browsers": browsers,
    }
    request = urllib.request.Request(
        config["server"].rstrip("/") + "/api/browser-desk/report",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {config['desk_key']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "21snaps-browser-desk/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        json.loads(response.read().decode("utf-8"))


def say(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {message}", flush=True)


def tick(config: dict) -> None:
    try:
        desktop, browsers = read_linken(config)
    except (OSError, ValueError) as error:
        desktop, browsers = None, []
        say(f"Linken: {error}")

    try:
        send(config, desktop, browsers)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            say("21snaps refused the desk key. Close this and run rename.bat.")
        else:
            say(f"21snaps returned {error.code}. Trying again soon.")
        return
    except (OSError, ValueError) as error:
        say(f"Could not reach 21snaps: {error}. Trying again soon.")
        return

    if desktop is not None:
        say(f"{config['vps']}: sent {len(browsers)} open, team {desktop['team'] or desktop['name'] or 'unknown'}")


def check(config: dict) -> None:
    desktops, sessions = linken(config, "/desktops"), linken(config, "/sessions")
    print("Desktops (* = the one Linken is viewing)")
    for item in desktops:
        print(f"  {'*' if item.get('is_active') else ' '} {item.get('name')}  |  team: {item.get('team_name')}")
    print(f"\nSessions: {len(sessions)}")
    for item in sessions:
        if is_open(item) or str(item.get("status") or "").lower() != "stopped":
            print(f"  {'OPEN' if is_open(item) else 'skip'}  {item.get('status')}  |  {item.get('name')}")
    print("\nFields per session:", ", ".join(sorted({key for item in sessions for key in item})))


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    config = load_config()
    if mode == "check":
        try:
            check(config)
        except (OSError, ValueError) as error:
            print(f"Linken did not answer on port {config['linken_port']}: {error}")
        return

    config = setup(config, rename=mode == "rename")
    print(f"\nBrowser desk is running as {config['vps']}. Keep this window open.\n")
    while True:
        try:
            tick(config)
        except Exception as error:  # Keep reporting, whatever one round did.
            say(f"Something went wrong: {error}")
        time.sleep(max(10, int(config["every_seconds"])))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
