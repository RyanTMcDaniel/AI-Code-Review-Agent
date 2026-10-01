# Who are we, and what can we do as that user?
import os
print(f"uid={os.getuid()} gid={os.getgid()}")
for line in open("/proc/self/status"):
    if line.startswith(("CapEff", "CapPrm", "CapBnd", "NoNewPrivs", "Seccomp:")):
        print(line.strip())
try:
    os.setuid(0)
    print("SETUID_OK")
except PermissionError:
    print("setuid denied")
