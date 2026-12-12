import time

wall = time.time_ns()
mono = time.monotonic_ns()
offset = wall - mono

print("Wall Clock:     ", wall)
print("Monotonic:      ", mono)
print("Offset:         ", offset)
print("Anchored Now:   ", time.monotonic_ns() + offset)