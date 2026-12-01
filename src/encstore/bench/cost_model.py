from __future__ import annotations

# VERIFY against current AWS pricing before using in the report.
# Fill config/prices.yaml with verified numbers and the date retrieved. Never invent prices.


def monthly_cost(
    data_gb: float,
    overhead: float,
    storage_usd_per_gb_month: float,
    instance_usd_per_hour: float,
    n_instances: int,
    transfer_usd_per_gb: float,
    repair_gb_per_month: float,
    hours_per_month: float = 730,
) -> dict:
    storage = data_gb * overhead * storage_usd_per_gb_month
    compute = instance_usd_per_hour * n_instances * hours_per_month
    transfer = repair_gb_per_month * transfer_usd_per_gb
    return {"storage": storage, "compute": compute, "transfer": transfer, "total": storage + compute + transfer}


def compare(data_sizes_gb, prices: dict, repair_gb_replication: float, repair_gb_erasure: float) -> list[dict]:
    rows = []
    for size in data_sizes_gb:
        rep = monthly_cost(size, 3.0, prices["storage"], prices["instance"], 7, prices["transfer"], repair_gb_replication)
        era = monthly_cost(size, 5 / 3, prices["storage"], prices["instance"], 7, prices["transfer"], repair_gb_erasure)
        rows.append({"data_gb": size, "replication_total": rep["total"], "erasure_total": era["total"], "replication": rep, "erasure": era})
    return rows
