import argparse
import os
import tomllib
from pathlib import Path
from secrets import token_hex

from .drivers import open_driver, validate_snapshot
from .host import create_app


def local_key(port):
    base = Path.home() / ".zmod-studio"
    base.mkdir(mode=0o700, exist_ok=True)
    path = base / f"{port}.key"
    if not path.exists():
        with open(path, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(token_hex(32))
    if path.is_symlink() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError("Restrict local key file to owner only")
    return path


def main():
    cli = argparse.ArgumentParser(description="Local Z-Mod Studio plug-in")
    cli.add_argument("action", choices=("serve", "probe", "check"))
    cli.add_argument("config", type=Path)
    cli.add_argument("file", nargs="?", type=Path)
    args = cli.parse_args()
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
        port = config.get("port", 8180)
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Invalid local port")
        if args.action == "check":
            from .drivers import layout_for
            from .preflight import inspect_gcode

            if not args.file:
                cli.error("Provide a plain G-code file")
            layout = layout_for(config["model"], config.get("inputs"))
            report = inspect_gcode(
                args.file.read_bytes(),
                preset=config["preset"],
                tools=layout.count,
                heaters=layout.count if layout.kind == "heads" else 1,
            )
            print("Offline checks passed. Selected tools:", report["tools"])
        elif args.action == "probe":
            layout, driver = open_driver(config)
            live = validate_snapshot(layout, driver.snapshot())
            print(layout.kind, layout.count, live.state)
            for s in live.slots:
                print(
                    s.number,
                    s.material,
                    s.color,
                    "loaded" if s.loaded else "empty or unconfirmed",
                )
        else:
            from waitress import serve

            path = local_key(port)
            app = create_app(config, path.read_text().strip())
            print(
                f"Device http://127.0.0.1:{port}/   Local pairing file {path}",
                flush=True,
            )
            serve(
                app,
                host="127.0.0.1",
                port=port,
                max_request_body_size=128 * 1024**2,
                threads=4,
            )
    except (KeyError, ValueError, OSError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
