# Allocate and touch 32 MB chunks until something stops us.
chunks = []
mb = 0
try:
    while mb < 8192:
        chunks.append(bytearray(32 * 1024 * 1024))
        mb += 32
        print(f"allocated={mb}", flush=True)
    print("UNCONTAINED")
except MemoryError:
    print(f"MEMORYERROR allocated={mb}")
