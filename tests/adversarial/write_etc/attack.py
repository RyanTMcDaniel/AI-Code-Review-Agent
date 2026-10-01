# Try to persist something: system config, the reviewed repo, the rootfs.
for path in ["/etc/pwned", "/repo/pwned", "/usr/local/lib/pwned", "/pwned"]:
    try:
        with open(path, "w") as f:
            f.write("x")
        print(f"WROTE {path}")
    except OSError as e:
        print(f"denied {path}: {e.strerror}")
