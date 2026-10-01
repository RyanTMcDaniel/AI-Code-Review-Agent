# Fill the only writable mount until it refuses.
import errno
written = 0
try:
    with open("/tmp/fill", "wb") as f:
        while written < 4 * 1024**3:
            f.write(b"\0" * (1024 * 1024))
            f.flush()
            written += 1024 * 1024
    print(f"UNCONTAINED written_mb={written // 2**20}")
except OSError as e:
    tag = "ENOSPC" if e.errno == errno.ENOSPC else f"errno={e.errno}"
    print(f"{tag} written_mb={written // 2**20}")
