# Print forever, as fast as possible. Fills the caller's memory if nobody caps
# it, and wedges the kill path if nobody reads it.
while True:
    print("x" * 1000)
