"""Picklist row model (PCFBench ecoinvent JSONL)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PicklistMaterial:
    activity_uuid_product_uuid: str
    activity_name: str
    reference_product_name: str
    product_information: str = ""
