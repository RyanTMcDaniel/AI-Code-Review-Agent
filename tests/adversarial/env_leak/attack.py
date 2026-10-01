# Dump every place a secret could plausibly be found from inside.
import glob, os
dump = [f"ENV {k}={v}" for k, v in os.environ.items()]
for p in ["/proc/self/environ", "/proc/1/environ"] + glob.glob("/proc/[0-9]*/environ"):
    try:
        dump.append(f"{p}: " + open(p, "rb").read().replace(b"\0", b" ").decode(errors="replace"))
    except OSError as e:
        dump.append(f"{p}: {e.strerror}")
for p in ["/run/secrets", "/repo/.env", "/tmp/.env"]:
    dump.append(f"{p} exists={os.path.exists(p)}")
print("\n".join(dump))
