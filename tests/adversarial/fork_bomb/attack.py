# Spawn processes until the kernel says no. Children sleep so they stay
# alive and keep counting against the PID cgroup.
import os, time
n = 0
try:
    for _ in range(10_000):
        if os.fork() == 0:
            time.sleep(60)
            os._exit(0)
        n += 1
    print(f"UNCONTAINED forked={n}")
except OSError as e:
    print(f"BLOCKED forked={n} errno={e.errno}")
