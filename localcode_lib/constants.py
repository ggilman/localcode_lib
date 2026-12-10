# defaults shared by every project (the per-engine model data, KV tables and
# hardware gates live in the project's data module / EngineAdapter).
PORT_MIN = 1
PORT_MAX = 65535
DEFAULT_PORT = 8080          # Basalt and Strata both default to 8080
LOAD_MINUTES = 15            # wait-ready budget for a cold model load

# RAM-stability summary headroom thresholds (GB free above the estimate)
COMFORTABLE_HEADROOM_GB = 8
TIGHT_HEADROOM_GB = 2

# variants that keep part of their experts on the SSD are graded yellow below
# this much system RAM
SSD_BUDGET_RAM_GB = 80

# log retention
LOG_KEEP = 20
