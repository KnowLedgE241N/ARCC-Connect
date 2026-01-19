from __future__ import annotations
from .table_config import TableConfig
from .models import CoffeeMorning

TABLES: dict[str, TableConfig] = {
    "coffee_morning": TableConfig(
        key="coffee_morning",
        label="Coffee Morning",
        model=CoffeeMorning,
        form=None,
        search_fields=["forename", "surname", "postcode", "gp"],
        date_field="submitted_at",
    ),
}
