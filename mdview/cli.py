"""The command: talk to the resident process, starting it if needed."""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

from . import __version__, ipc

_ROOT = Path(__file__).resolve().parent.parent
_LAUNCHER = _ROOT / "bin" / "mdview"
_FONTS = _ROOT / "data" / "fonts.conf"
_FORWARDED = (
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_DATA_DIRS",
    "PATH", "LANG", "LC_ALL", "MDVIEW_THEME", "MDVIEW_BUS_NAME", "FONTCONFIG_FILE",
)
# The server went away between our lookup and our call: start another one.
_GONE = ("NameHasNoOwner", "ServiceUnknown", "NoReply", "UnknownMethod", "UnknownObject")


class Failure(Exception):
    pass


def _call(bus, name, interface, path, method, args, reply, timeout=20000):
    return bus.call_sync(
        name, path, interface, method, args, GLib.VariantType(reply),
        Gio.DBusCallFlags.NO_AUTO_START, timeout, None,
    ).unpack()


def _running(bus):
    return _call(
        bus, "org.freedesktop.DBus", "org.freedesktop.DBus", "/org/freedesktop/DBus",
        "NameHasOwner", GLib.Variant("(s)", (ipc.NAME,)), "(b)",
    )[0]


def _spawn():
    """Start the server detached from this process and its terminal."""
    command = [sys.executable, str(_LAUNCHER), "--serve"]
    if shutil.which("systemd-run"):
        env = [f"--setenv={k}={os.environ[k]}" for k in _FORWARDED if k in os.environ]
        unit = f"--unit=mdview-{time.time_ns()}"
        started = subprocess.run(
            ["systemd-run", "--user", "--quiet", "--collect", unit, *env, "--", *command],
            stdin=subprocess.DEVNULL, capture_output=True,
        )
        if started.returncode == 0:
            return
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "mdview"
    state.mkdir(parents=True, exist_ok=True)
    with open(state / "server.log", "ab") as log:
        subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
        )


def _start(bus):
    _spawn()
    deadline = time.monotonic() + 15
    while not _running(bus):
        if time.monotonic() > deadline:
            raise Failure("the viewer did not start; see: journalctl --user -u 'mdview-*'")
        time.sleep(0.05)


def _open(bus, path, workspace):
    for attempt in (1, 2):
        if not _running(bus):
            _start(bus)
        try:
            return _call(
                bus, ipc.NAME, ipc.NAME, ipc.PATH, "Open",
                GLib.Variant("(su)", (str(path), workspace)), "(bs)",
            )
        except GLib.Error as error:
            remote = Gio.DBusError.get_remote_error(error) or ""
            if attempt == 2 or not remote.endswith(_GONE):
                Gio.DBusError.strip_remote_error(error)
                raise Failure(error.message) from None
            time.sleep(0.3)


def _edit(bus, path):
    try:
        bus.call_sync(
            ipc.NAME, ipc.PATH, ipc.NAME, "Edit", GLib.Variant("(s)", (str(path),)), None,
            Gio.DBusCallFlags.NO_AUTO_START, 20000, None,
        )
    except GLib.Error as error:
        if (Gio.DBusError.get_remote_error(error) or "").endswith("UnknownMethod"):
            raise Failure(
                "the running viewer is an older version: close all its windows and try again"
            ) from None
        Gio.DBusError.strip_remote_error(error)
        raise Failure(error.message) from None


def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("workspaces are numbered from 1")
    return number


def _parse(argv):
    parser = argparse.ArgumentParser(
        prog="mdview",
        description="Show Markdown files, one window each, reloaded when they change.",
    )
    parser.add_argument("files", nargs="*", metavar="FILE")
    parser.add_argument(
        "-w", "--workspace", type=_positive, metavar="N",
        help="open on workspace N (1 is the first); default: the current one",
    )
    parser.add_argument("-e", "--edit", action="store_true", help="open with the editor shown")
    parser.add_argument("-l", "--list", action="store_true", help="list the open windows")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"mdview {__version__}")
    args = parser.parse_args(argv)
    if not (args.files or args.list or args.serve):
        parser.error("give at least one file, or --list")
    return args


def main(argv=None):
    args = _parse(argv)
    if args.serve:
        # Must be set before anything loads fontconfig; WebKit inherits it.
        os.environ.setdefault("FONTCONFIG_FILE", str(_FONTS))
        from .server import serve

        return serve()
    status = 0
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        if args.list:
            if _running(bus):
                windows = _call(
                    bus, ipc.NAME, ipc.NAME, ipc.PATH, "List", None, "(a(ss))"
                )[0]
                for path, title in windows:
                    print(f"{path}\t{title}")
            return 0
        for name in args.files:
            path = Path(name).expanduser().resolve()
            if not path.is_file():
                print(f"mdview: {name}: no such file", file=sys.stderr)
                status = 1
                continue
            raised, title = _open(bus, path, args.workspace or 0)
            if args.edit:
                _edit(bus, path)
            verb = "raised" if raised else "opened"
            where = f" on workspace {args.workspace}" if args.workspace else ""
            print(f"{verb}{where}: {path} ({title})")
    except (Failure, GLib.Error) as error:
        print(f"mdview: {getattr(error, 'message', error)}", file=sys.stderr)
        return 1
    return status
