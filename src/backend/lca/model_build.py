"""One authorized create, read-back and baseline from the current immutable draft."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import olca_schema as o

from harness.tools.shared.control_openlca import (
    connection,
    foreground_builder,
    guard,
    system_model,
    system_receipts,
    system_solver,
)

from . import model_contract as contract
from .output_evidence import directory
from .storage import _digest, atomic_json


@guard.serialized_ipc(long_running=True, operation="build_model")
def _run(host, port, plan, method, record, folder):
    if guard.prior_uncertain_marker(host, port):
        raise ValueError("上次 IPC 操作结果不明，请先在工作副本检查创建情况。")
    client = connection.create_ipc_client(host, port)
    try:
        # Validate the exact requested method before a single persistent write.
        if method:
            impact = system_model.exact(client, o.ImpactMethod, method)
            if not impact.impact_categories:
                raise ValueError("指定方法无影响类别。")
        system = foreground_builder.build(
            client, connection.build_endpoint(host, port), plan, record
        )
    finally:
        connection.close_ipc_client(client)
    brief = system_solver.solve_system(
        host,
        port,
        system["product_system_id"],
        system["target_amount"],
        method,
        receipt_folder=folder,
    )
    return system, system_receipts.read_record(folder, brief["system_receipt_id"])


def execute(control):
    # No editable IPC parameters or caller-selected result, provider IDs or paths.
    spec = control.spec
    fields = spec["metadata"].get("plan_fields", {})
    approved = os.environ.get("HARNESS_MODEL_COPY", "")
    if not approved.strip() or approved != fields.get("database"):
        return control.denied()
    if control.revision is None or control.implicit_read:
        raise ValueError("请先 read() 核对本版的整批工序和计量。")
    project = control.project
    key, owner = spec["key"], spec["owner"]
    host = os.environ.get("OPENLCA_IPC_HOST", "127.0.0.1").strip()
    port = int(os.environ.get("OPENLCA_IPC_PORT", "8080"))
    path = contract.build_path(control)
    with project._locked():
        doc, _ = project._editable(key, owner, control.revision)
        if path.exists():
            raise ValueError("已有本次写库记录，禁止重复创建。请核对本轮建模记录。")
        if doc.get("coverage") != "complete" or any(
            k in doc for k in contract.RESULT_FIELDS
        ):
            if spec["agents"][control.actor].get("grouped"):
                if any(k in doc for k in contract.RESULT_FIELDS):
                    raise ValueError("已有回读或求解字段，请核对本轮记录，勿重复建模。")
                gaps = doc.get("gaps") or []
                if gaps:
                    raise ValueError("建模前请核实缺口。" + str(gaps[0])[:100])
                raise ValueError("先用 mapping.summary {} 核对缺项，确认完整后再建模。")
            raise ValueError(
                "建模前须完成 map_summary，清除已解决的缺口，不能手填回读与求解字段。"
            )
        export = {}
        errors = control.validate(doc, mapping_export=export, preparing=True)
        if errors:
            return dict(ok=False, errors=errors)
        plan = contract.build_plan(doc, export)
        log: dict = dict(
            status="writing",
            owner=owner,
            actor=control.actor,
            revision=control.revision,
            database=approved,
            endpoint=connection.build_endpoint(host, port),
            source_digest=contract.source_digest(doc),
            plan_digest=_digest(plan),
            events=[],
        )
        folder = directory(project, spec["run_id"])
        folder.mkdir(parents=True, exist_ok=True)

        def record(event):
            log["events"].append({**event, "at": datetime.now(UTC).isoformat()})
            atomic_json(path, log)

        try:
            system, receipt = _run(
                host, port, plan, fields.get("impact_method_id") or None, record, folder
            )
            result = contract.results(doc, system, receipt)
            log.update(
                status="verified",
                product_system=system,
                system_receipt_id=receipt["system_receipt_id"],
                system_digest=_digest(receipt),
            )
            atomic_json(path, log)
            updated = project.edit(
                key,
                owner,
                control.revision,
                [dict(op="add", path="/" + k, value=v) for k, v in result.items()],
                control.actor,
            )
        except Exception as exc:
            if path.exists():
                log.update(status="check_required", error=type(exc).__name__)
                atomic_json(path, log)
                raise ValueError(
                    f"写库已开始，请暂停，核查本轮 build.json，禁止盲目重试。{str(exc)[:300]}"
                ) from exc
            raise ValueError(f"写入前检查失败。{str(exc)[:300]}") from exc
        control.revision = updated["revision"]
        return dict(
            ok=True,
            revision=control.revision,
            product_system_id=system["product_system_id"],
            system_receipt_id=receipt["system_receipt_id"],
            exchanges=len(system["exchanges"]),
            inventory=len(receipt["inventory"]),
            impacts=len(receipt["impacts"]),
        )
