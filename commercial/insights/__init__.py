"""Optional, local person flow estimates from normalized observations."""

# All three business queries alias flow_bucket as f. Count unreliable slots
# instead of filtering them out, so duplicates and missing evidence stay visible.
UNUSABLE_CROSSING_SQL = (
    "(f.ambiguous OR f.incomplete OR f.gaps OR f.late "
    "OR (f.entries = 0 AND f.exits = 0))"
)
