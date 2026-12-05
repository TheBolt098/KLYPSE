"""Prepare Railway's persistent volume, then start both services as the studio user."""
import os
import pwd
import sys
from pathlib import Path

from .hosted import run


def main():
    data = Path("/data")
    with open("/proc/self/mountinfo", encoding="utf-8") as mounts:
        mounted = any(line.split()[4] == str(data) for line in mounts)
    if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") != str(data) or not mounted:
        raise SystemExit("Attach a persistent Railway volume at /data before starting KLYPSE.")
    storage = Path(os.environ.setdefault("KLYPSE_DATA_DIR", str(data))).resolve()
    if not storage.is_relative_to(data):
        raise SystemExit("KLYPSE_DATA_DIR must be on the persistent /data volume.")

    if os.geteuid() == 0:
        studio = pwd.getpwnam("studio")
        os.chown(data, studio.pw_uid, studio.pw_gid)
        os.chmod(data, 0o700)
        os.setgroups([])
        os.setgid(studio.pw_gid)
        os.setuid(studio.pw_uid)
    if not os.access(data, os.W_OK | os.X_OK):
        raise SystemExit("Set RAILWAY_RUN_UID=0 so startup can grant the studio user access to /data.")

    os.environ.setdefault("KLYPSE_WEB_ORIGINS", "https://spliceform-studio.kirti-hooda547214.chatgpt.site")
    if public_domain := os.getenv("RAILWAY_PUBLIC_DOMAIN"):
        os.environ.setdefault("KLYPSE_PUBLIC_API_URL", "https://" + public_domain)
    return run()


if __name__ == "__main__":
    sys.exit(main())
