"""Browser desk: tells 21snaps which Linken Sphere and AdsPower browsers are open on this VPS.

It never opens or closes a browser. Linken only names the browsers of the desktop it is viewing,
so the desk sometimes switches to the other desktops for a moment, and then switches back.

    python desk.py           run the desk
    python desk.py rename    change the VPS name or desk key, then run
    python desk.py check     show what Linken and AdsPower return, send nothing
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / "config.json"
KNOWN = CONFIG.with_name("known.json")
DEFAULTS = {
    "vps": "",
    "desk_id": "",
    "desk_key": "",
    "server": "https://21snaps.laravel.cloud",
    "linken_port": 40080,
    "adspower_port": 50325,
    "adspower_key": "",
    "every_seconds": 30,
    "refresh_hours": 6,
}
OPEN_STATUSES = {"running", "started", "open", "warmup", "automationrunning"}
BROWSER_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
TRIES: Counter = Counter()
LAST_LOOK: dict = {}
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


def ask(question: str, current: str, optional: bool = False) -> str:
    while True:
        answer = input(f"{question}{f' [{current}]' if current else ''}: ").strip() or current
        if answer or optional:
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
    if rename:
        config["adspower_key"] = ask("AdsPower API key (press Enter if you have none)", config["adspower_key"], True)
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


def local_processes() -> list[dict]:
    """Name and command line of every program running on this machine."""
    command = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "ConvertTo-Json -Compress @(Get-CimInstance Win32_Process | Select-Object Name,CommandLine)"
    )
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            timeout=120,
            check=True,
        )
        return json.loads(done.stdout.decode("utf-8", "replace"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f"Could not read the programs running on this VPS: {error}") from error


def plain(value) -> str:
    return str(value or "").lower().replace("-", "")


def command_lines(processes: list[dict]) -> str:
    browsers = [p for p in processes if str(p.get("Name") or "").lower() == "ls.exe"]
    # Windows hides the command line of programs that another user or an administrator started.
    if browsers and not any(p.get("CommandLine") for p in browsers):
        raise ValueError("Windows is hiding the Linken browsers. Right-click run.bat > Run as administrator.")
    return "\n".join(plain(p.get("CommandLine")) for p in processes)


def load_known() -> dict:
    try:
        known = json.loads(KNOWN.read_text(encoding="utf-8"))
        if isinstance(known["desktops"], dict) and isinstance(known["sessions"], dict):
            return known
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"desktops": {}, "sessions": {}}


def remember(desktop: dict, sessions: list[dict]) -> dict:
    """Linken only names the browsers of the desktop it is viewing, so keep the names of every desktop seen."""
    known = load_known()
    before = json.dumps(known, sort_keys=True)
    here = desktop["uuid"]
    known["desktops"][here] = desktop
    known["sessions"] = {key: s for key, s in known["sessions"].items() if s["desktop"] != here}
    for s in sessions:
        known["sessions"][str(s["uuid"])] = {"name": str(s.get("name") or "Untitled"), "desktop": here}
    if json.dumps(known, sort_keys=True) != before:
        save_known(known)
    return known


def save_known(known: dict) -> None:
    fresh = KNOWN.with_suffix(".tmp")
    fresh.write_text(json.dumps(known), encoding="utf-8")
    fresh.replace(KNOWN)


def read_viewed(config: dict) -> tuple[dict, list[dict], list[dict]]:
    """The desktop Linken is viewing, its browsers, and the list of all desktops."""

    def desktops() -> list[dict]:
        answer = linken(config, "/desktops")
        if not isinstance(answer, list):
            raise ValueError("Linken did not return its desktops.")
        return [d for d in answer if isinstance(d, dict) and d.get("uuid")]

    def active(rows: list[dict]) -> dict:
        return next((d for d in rows if d.get("is_active")), {})

    rows = desktops()
    desktop = active(rows)
    sessions = linken(config, "/sessions")
    if not isinstance(sessions, list):
        raise ValueError("Linken did not return its sessions.")
    # Someone switched desktops between the two reads, so the browsers could get the wrong team.
    if active(desktops()).get("uuid") != desktop.get("uuid"):
        raise ValueError("The Linken desktop was just switched. Reading again next time.")
    return describe(desktop), [s for s in sessions if isinstance(s, dict) and s.get("uuid")], rows


def describe(desktop: dict) -> dict:
    return {
        "uuid": str(desktop.get("uuid") or ""),
        "name": str(desktop.get("name") or ""),
        "team": str(desktop.get("team_name") or ""),
    }


def switch(config: dict, desktop_uuid: str) -> None:
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(config['linken_port'])}/desktops",
        data=json.dumps({"uuid": desktop_uuid}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with LOCAL.open(request, timeout=20) as response:
        response.read()


def settled(config: dict, desktop_uuid: str, previous: set[str]) -> list[dict] | None:
    """The browsers of a desktop after a switch, once Linken stops returning the previous ones."""
    last = None
    for _ in range(8):
        time.sleep(1.5)
        try:
            viewing, sessions, _rows = read_viewed(config)
        except (OSError, ValueError):
            last = None
            continue
        ids = {str(s["uuid"]) for s in sessions}
        if viewing["uuid"] != desktop_uuid or (ids and ids == previous):
            last = None
            continue
        # The same answer twice means the list has finished loading.
        if ids and ids == last:
            return sessions
        last = ids
    return [] if last == set() else None


def unnamed(programs: str, known: dict) -> set[str]:
    """Browsers running on this VPS that are in no desktop read so far, such as newly created ones."""
    names = {plain(key) for key in known["sessions"]}
    found = []
    for line in programs.splitlines():
        end = 0
        for match in BROWSER_ID.finditer(line):
            found.append((match.group(), line[end : match.start()][-12:]))
            end = match.end()
    # Other ids can be in a command line too. Only trust the spot where known browsers have theirs.
    spots = {before for key, before in found if key in names}
    return {key for key, before in found if before in spots and key not in names}


def read_linken(config: dict, full: bool = False) -> tuple[dict | None, list[dict]]:
    """The desktop Linken is viewing, and the browsers open on this VPS in every desktop."""
    if full:
        TRIES.clear()
    home, sessions, desktops = read_viewed(config)
    known = remember(home, sessions)
    stopped = {str(s["uuid"]) for s in sessions if not is_open(s)}
    programs = command_lines(local_processes())

    def unseen() -> list[dict]:
        return [d for d in desktops if str(d["uuid"]) not in known["desktops"]]

    # Look into the other desktops only when needed: never read, a new browser, or names that may be old.
    others = sorted((d for d in desktops if str(d["uuid"]) != home["uuid"]), key=lambda d: d not in unseen())
    new = {key for key in unnamed(programs, known) if TRIES[key] < 3}
    unread = [d for d in unseen() if TRIES[str(d["uuid"])] < 3]
    old = full or time.time() - known.get("read_at", 0) > float(config["refresh_hours"]) * 3600
    rested = full or time.monotonic() - LAST_LOOK.get("at", float("-inf")) >= 120
    targets = (others if old or new else unread) if rested else []
    if targets and home["uuid"]:
        LAST_LOOK["at"] = time.monotonic()
        TRIES.update(new)
        say(f"Reading the other Linken desktops for a moment, then back to {home['name']}.")
        previous = {str(s["uuid"]) for s in sessions}
        try:
            for target in targets:
                if new and not old and not unseen() and not new & unnamed(programs, known):
                    break
                TRIES[str(target["uuid"])] += 1
                switch(config, str(target["uuid"]))
                rows = settled(config, str(target["uuid"]), previous)
                if rows is None:
                    say(f"  Linken did not finish loading {target.get('name')}. Trying again later.")
                    continue
                previous = {str(s["uuid"]) for s in rows}
                known = remember(describe(target), rows)
                stopped |= {str(s["uuid"]) for s in rows if not is_open(s)}
        except (OSError, ValueError) as error:
            say(f"  Linken did not switch desktops: {error}")
        finally:
            try:
                switch(config, home["uuid"])
            except OSError as error:
                say(f"  Could not go back to {home['name']}: {error}")
        if old:
            known["read_at"] = time.time()
            save_known(known)

    browsers = [
        {"uuid": key, "name": s["name"], "desktop": known["desktops"][s["desktop"]]}
        for key, s in known["sessions"].items()
        if key not in stopped and plain(key) in programs
    ]
    return {
        **home,
        "unseen": [str(d.get("name")) for d in unseen()],
        "unnamed": len(unnamed(programs, known)),
    }, browsers


def refused(error: Exception) -> bool:
    """Nothing is listening, so that app is not running on this VPS."""
    return isinstance(getattr(error, "reason", error), ConnectionRefusedError)


def adspower_port(config: dict) -> int:
    """AdsPower writes its address to a file, because it takes another port when the usual one is busy."""
    file = Path(os.environ.get("APPDATA", "")) / "adspower_global" / "cwd_global" / "source" / "local_api"
    try:
        return urllib.parse.urlsplit(file.read_text(encoding="utf-8").strip()).port or int(config["adspower_port"])
    except (OSError, ValueError):
        return int(config["adspower_port"])


def adspower(config: dict, path: str) -> list[dict]:
    headers = {"Accept": "application/json"}
    if config["adspower_key"]:
        headers["Authorization"] = f"Bearer {config['adspower_key']}"
    request = urllib.request.Request(f"http://127.0.0.1:{adspower_port(config)}{path}", headers=headers)
    with LOCAL.open(request, timeout=15) as response:
        answer = json.loads(response.read().decode("utf-8") or "null")
    if not isinstance(answer, dict) or str(answer.get("code")) != "0":
        raise ValueError(str(answer.get("msg") if isinstance(answer, dict) else "") or "no clear answer")
    data = answer.get("data")
    rows = data.get("list") if isinstance(data, dict) else None
    return [row for row in rows or [] if isinstance(row, dict) and row.get("user_id")]


def read_adspower(config: dict, full: bool = False) -> tuple[list[dict], int]:
    """The AdsPower browsers open on this VPS, and how many of them have no name yet."""
    opened = list(dict.fromkeys(str(row["user_id"]) for row in adspower(config, "/api/v1/browser/local-active")))
    known = load_known()
    names = known.setdefault("adspower", {})
    limit = 0 if full else time.time() - float(config["refresh_hours"]) * 3600

    # AdsPower allows one profile lookup per second, so look up new ones first and only some per round.
    due = [key for key in opened if key not in names and (full or TRIES[key] < 3)]
    due += [key for key in opened if key in names and (full or names[key]["read_at"] < limit)]
    for key in due[: 100 if full else 40]:
        TRIES[key] += 1
        try:
            rows = adspower(config, f"/api/v1/user/list?user_id={urllib.parse.quote(key)}")
        except (OSError, ValueError) as error:
            say(f"AdsPower did not give every name: {error}")
            break
        profile = next((row for row in rows if str(row["user_id"]) == key), None)
        if profile:
            name = str(profile.get("name") or "").strip() or f"AdsPower {profile.get('serial_number') or key}"
            names[key] = {"name": name, "group": str(profile.get("group_name") or ""), "read_at": time.time()}
        time.sleep(1.1)
    if due:
        save_known(known)

    browsers = [
        {"uuid": key, "app": "adspower", "name": names[key]["name"], "desktop": {"name": names[key]["group"]}}
        for key in opened
        if key in names
    ]
    return browsers, len(opened) - len(browsers)


def send(config: dict, desktop: dict | None, adspower_ok: bool, scanned: bool, browsers: list[dict]) -> dict:
    body = {
        "desk_id": config["desk_id"],
        "vps": config["vps"],
        "linken_ok": desktop is not None,
        "local_only": True,
        "adspower_ok": adspower_ok,
        "scanned": scanned,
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
        return json.loads(response.read().decode("utf-8"))


def say(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {message}", flush=True)


def tick(config: dict, full: bool = False) -> bool:
    """Report once. True when 21snaps asks this VPS for a full scan."""
    linken_error = None
    try:
        desktop, browsers = read_linken(config, full)
    except (OSError, ValueError) as error:
        desktop, browsers, linken_error = None, [], error

    ads, ads_unnamed = None, 0
    try:
        ads, ads_unnamed = read_adspower(config, full)
    except (OSError, ValueError) as error:
        if not refused(error):
            say(f"AdsPower: {error}. If it asks for an API key, close this and run rename.bat.")

    # A VPS with only AdsPower is normal, so a closed Linken is not a problem there.
    only_adspower = linken_error is not None and ads is not None and refused(linken_error)
    if linken_error is not None and not only_adspower:
        say(f"Linken: {linken_error}")

    scanned = full and (desktop is not None or only_adspower)
    try:
        answer = send(config, desktop, ads is not None, scanned, browsers + (ads or []))
    except urllib.error.HTTPError as error:
        if error.code == 401:
            say("21snaps refused the desk key. Close this and run rename.bat.")
        else:
            say(f"21snaps returned {error.code}. Trying again soon.")
        return False
    except (OSError, ValueError) as error:
        say(f"Could not reach 21snaps: {error}. Trying again soon.")
        return False

    if desktop is not None:
        per_desktop = Counter(f"{b['desktop']['name']} ({b['desktop']['team']})" for b in browsers)
        parts = ", ".join(f"{name}: {count}" for name, count in per_desktop.most_common())
        say(f"{config['vps']}: sent {len(browsers)} open in Linken. {parts}")
        if desktop["unseen"]:
            say(f"  Not read yet: {', '.join(desktop['unseen'])}.")
        if desktop["unnamed"]:
            say(f"  {desktop['unnamed']} more open here, but Linken gave no name for them yet.")
    if ads is not None:
        per_group = Counter(b["desktop"]["name"] or "no group" for b in ads)
        parts = ", ".join(f"{name}: {count}" for name, count in per_group.most_common())
        say(f"{config['vps']}: sent {len(ads)} open in AdsPower. {parts}")
        if ads_unnamed:
            say(f"  {ads_unnamed} more open in AdsPower, but it gave no name for them yet.")
    return bool(answer.get("scan"))


def check(config: dict) -> None:
    """A short summary that is safe to share: counts and field names, no proxies or keys."""
    desktops, sessions = linken(config, "/desktops"), linken(config, "/sessions")
    print("Desktops (* = the one Linken is viewing)")
    for item in desktops:
        print(f"  {'*' if item.get('is_active') else ' '} {item.get('name')}  |  team: {item.get('team_name')}")

    opened = [item for item in sessions if is_open(item)]
    print(f"\nSessions in this desktop: {len(sessions)}")
    print("By status:", dict(Counter(str(item.get("status")) for item in sessions)))
    processes = local_processes()
    programs = command_lines(processes)
    here = [item for item in opened if item.get("uuid") and plain(item["uuid"]) in programs]
    print("Running in the whole team:", len(opened))
    print("Open on this VPS:", len(here))
    print("\nMost common programs:", dict(Counter(p.get("Name") for p in processes).most_common(8)))

    print("\nFields per session:", ", ".join(sorted({key for item in sessions for key in item})))


def check_adspower(config: dict) -> None:
    opened = adspower(config, "/api/v1/browser/local-active")
    print(f"\nAdsPower answers on port {adspower_port(config)}. Open on this VPS: {len(opened)}")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    config = load_config()
    if mode == "check":
        for app, look in (("Linken", check), ("AdsPower", check_adspower)):
            try:
                look(config)
            except (OSError, ValueError) as error:
                print(f"\n{app}: {'not running here' if refused(error) else error}")
        return

    config = setup(config, rename=mode == "rename")
    print(f"\nBrowser desk is running as {config['vps']}. Keep this window open.\n")
    while True:
        try:
            if tick(config):
                say("21snaps asked for a scan.")
                tick(config, full=True)
        except Exception as error:  # Keep reporting, whatever one round did.
            say(f"Something went wrong: {error}")
        time.sleep(max(10, int(config["every_seconds"])))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
