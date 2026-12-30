"""Check evidence explicitly adopted by an output against this run's records."""

from __future__ import annotations

from harness.tools.shared.control_openlca import system_receipts

from . import calculations, mapping_receipts
from .storage import safe_id


def directory(project, run):
    return project._file(f"runs/{safe_id(run)}/systems")


def collect(project, run, data, metadata, records, exported, *, strict=False):
    errors = []
    sources = set(metadata.get("source_ids", ()))
    if metadata.get("has_notes"):
        sources.add("notes")
    systems = {}
    providers = {}
    checked = set()

    def error(path, message):
        if len(errors) < 40:
            errors.append({"path": path, "code": "reference", "message": message})

    def look_up(kind, key, path):
        if not isinstance(key, str) or not key:
            error(path, "回执编号无效。")
            return None
        try:
            if kind == "system_receipt_id":
                if key not in systems:
                    systems[key] = system_receipts.read_record(
                        directory(project, run), key
                    )
                return systems[key]
            if kind == "provider_receipt_id":
                if key not in providers:
                    providers[key] = mapping_receipts.read_provider(
                        mapping_receipts.directory(project, run), key
                    )
                return providers[key]
            if key not in records:
                records[key] = calculations.read_record(
                    calculations.directory(project, run), key, verify_precision=True
                )
            return records[key]
        except (ValueError, OSError, KeyError, TypeError):
            error(path, "本轮无对应的有效回执，请核对编号或重新执行。")
            return None

    def reference(ref, path):
        uid, _, location = ref.partition("#") if isinstance(ref, str) else ("", "", "")
        if not location.strip():
            error(path, "请提供完整资料编号和原件位置。")
        elif uid.startswith("system_"):
            look_up("system_receipt_id", uid, path)
        elif uid not in sources:
            error(path, "资料未被本次任务选中。")

    def calculation(obj, parent, field, path):
        key = obj["calculation_id"]
        record = look_up("calculation_id", key, path + "/calculation_id")
        if not record:
            return
        for name in ("formula", "inputs"):
            if name in obj and obj[name] != record.get(name):
                error(path + "/" + name, "公式及输入须与本轮回执一致。")
        target = parent if field == "calculation" else obj
        if field in ("share_calculation", "relative_calculation"):
            pct = field.removesuffix("_calculation") + "_pct"
            target = {"quantity": parent.get(pct), "unit": "%"}
        if field == "inputs":
            matches = calculations.matches_operand(target, record)
        else:
            matches = (
                "quantity" not in target or target["quantity"] == record["quantity"]
            ) and ("unit" not in target or target["unit"] == record["unit"])
        if not matches:
            error(path, "采用的结果或单位与计算回执不一致。")
        if key not in checked:
            checked.add(key)
            for i, operand in enumerate(record.get("inputs", [])):
                visit(operand, {}, "inputs", f"{path}/inputs/{i}")

    def visit(obj, parent, field, path):
        if len(errors) >= 40:
            return
        if isinstance(obj, list):
            for i, value in enumerate(obj):
                visit(value, parent, field, f"{path}/{i}")
        elif isinstance(obj, dict):
            if "calculation_id" in obj:
                calculation(obj, parent, field, path)
            for kind in ("system_receipt_id", "provider_receipt_id"):
                if kind in obj:
                    look_up(kind, obj[kind], path + "/" + kind)
            if "ref" in obj and (strict or "#" in str(obj["ref"])):
                reference(obj["ref"], path + "/ref")
            if obj.get("origin") == "source" and "ref" not in obj:
                error(path, "缺少资料引用。")
            for k, value in obj.items():
                if k == "inputs" and "calculation_id" in obj:
                    continue  # The immutable operands were already checked above.
                visit(
                    value, obj, k, path + "/" + k.replace("~", "~0").replace("/", "~1")
                )

    visit(data, {}, "", "")
    if systems:
        exported["systems"] = systems
    if providers:
        exported["provider_receipts"] = providers
    return errors
