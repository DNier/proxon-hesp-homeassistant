"""Complete P2 reference contexts shared by the display and passive recovery."""

MAX_SOURCE_AGE = 6.0
MAX_COMPLETE_FAN_SOURCE_AGE = 7.0

# Exact P2 references requiring a fresh preceding Eco Winter mode receipt.
P2_CONTROLLER_FAN_LEVELS = {"1a130092": 3, "1a930082": 3}

# Complete references include the valve word and whether the compressor is running.
P2_CONTEXT_CONTROLLER_FAN_LEVELS = {
    ("eco_winter", "12110092", "27000000", True): 2,
    ("eco_winter", "12930080", "27000000", True): 2,
    ("eco_winter", "12930092", "a7000000", True): 2,
    ("eco_winter", "12930092", "27000000", True): 2,
    ("comfort", "1a130090", "a7000000", True): 3,
    ("comfort", "1a930090", "a7000000", True): 3,
    ("comfort", "1a130090", "27000000", True): 3,
    ("comfort", "1a130090", "47000000", True): 3,
    ("comfort", "1a130090", "67000000", True): 3,
    ("comfort", "1a130090", "c7000000", True): 3,
    ("comfort", "1a130090", "e7000000", True): 3,
    ("comfort", "1a110080", "27000000", True): 3,
    ("comfort", "1a120080", "a7000000", False): 3,
    ("comfort", "1a120080", "e7000000", False): 3,
}
