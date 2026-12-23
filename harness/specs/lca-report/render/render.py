"""Deterministic Markdown projection of the approved results, analysis and report."""

import hashlib
import json
from pathlib import Path


def _fmt_num(value):
    if value is None:
        return "N/A"
    if value == 0:
        return "0"
    if abs(value) < 1e-3 or abs(value) >= 1e6:
        return f"{float(value):.3e}"
    return f"{float(value):.4g}"


def _cell(value):
    if isinstance(value, list):
        value = "、".join(value)
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def _table(headings, rows):
    return "\n".join(
        "| " + " | ".join(_cell(c) for c in row) + " |" for row in [headings, ["---"] * len(headings), *rows]
    )


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def render_full(inputs):
    report, results = inputs["report_json"], inputs["results"]
    scope = report["goal_scope"]
    parts = ["# LCA 结果报告"]

    def section(number, title):
        parts.append(f"## {number}. {title}")
        parts.extend(row["text"] for row in report["sections"] if row["section"] == number)

    def discussion(rows):
        for row in rows:
            parts.append(f"{row['commentary']}（证据：{'、'.join(row['evidence'])}）")

    section(1, "目标、范围与功能单位")
    parts.extend(
        [
            report["meta"]["product"],
            f"功能单位：{scope['functional_unit']}。系统边界：{scope['system_boundary']}。截断规则：{scope['cut_off']}。",
            "### 研究要求落实情况",
            _table(
                ["要求及原文位置", "必做/可选", "完成情况", "证据位置"],
                [
                    (
                        r["text"] + " " + r["source"]["path"] + " " + r["source"]["locator"],
                        "必做" if r["required"] else "可选",
                        r["status"],
                        r["evidence"],
                    )
                    for r in report["requirements_traceability"]
                ],
            ),
        ]
    )
    section(2, "前景清单")
    parts.append(
        _table(
            ["情景", "功能单位", "参考流与单位", "amount", "条目", "换算依据"],
            [
                (
                    r["case"] + ("/" + r["scenario"] if "scenario" in r else ""),
                    r["functional_unit"],
                    r["reference_flow"] + " " + r["unit"],
                    _fmt_num(r["amount"]),
                    r["item_ids"],
                    r["basis"],
                )
                for r in report["functional_unit_alignment"]
            ],
        )
    )
    section(3, "数据集映射")
    section(4, "模型与数据来源")
    parts.append(
        _table(
            ["Product System", "影响评价方法", "计算 amount"],
            [
                (r["product_system"], r["impact_method"], _fmt_num(r["amount"]))
                for r in inputs["calc_plan"]["calculations"]
            ],
        )
    )
    section(5, "LCIA 方法与结果")
    parts.append(
        f"{results['method']['name']}（{results['method']['uuid']}）；功能单位：{results['functional_unit']}。"
    )
    parts.append(
        _table(
            ["案例", "情景", "系统", "影响类别", "值", "单位", "raw"],
            [
                (
                    r["case"],
                    r["scenario"],
                    r["product_system"],
                    cat,
                    _fmt_num(impact["value"]),
                    impact["unit"],
                    r["raw"],
                )
                for r in results["results"]
                for cat, impact in sorted(r["impacts"].items())
            ],
        )
    )
    for r in report["results_commentary"]:
        parts.append(f"{r['case']} / {r['scenario']} / {r['product_system']} / {r['category']}")
        discussion([r])
    parts.append("### 情景比较与敏感性分析")
    parts.append(
        _table(
            ["比较", "基准", "对照", "指标", "差值", "相对变化 (%)"],
            [
                (
                    r["id"],
                    r["base"]["case"] + "/" + r["base"]["scenario"],
                    r["other"]["case"] + "/" + r["other"]["scenario"],
                    r["category"],
                    _fmt_num(r["delta"]),
                    _fmt_num(r["rel_pct"]),
                )
                for r in results["comparisons"]
            ],
        )
    )
    for r in report["comparisons_discussion"]:
        parts.append(r["comparison_id"])
        discussion([r])
    discussion(report["sensitivity"])
    section(6, "解释、限制与未解决项")
    if analysis := inputs.get("analysis_json"):
        parts.extend([
            "### 情景解释与质量评价",
            _table(
                ["案例", "情景", "产品系统", "解释", "证据", "依据类型"],
                [(r["case"], r["scenario"], r["product_system"], r["interpretation"],
                  r["evidence"], r["provenance"]) for r in analysis["cases"]],
            ),
            _table(
                ["评价维度", "审核结果"],
                [(label, analysis["quality"][key]) for label, key in (
                    ("完整性", "completeness"), ("一致性", "consistency"),
                    ("敏感性", "sensitivity"), ("不确定性", "uncertainty"))],
            ),
            "上游结论：" + analysis["conclusions"],
            "适用限制：" + analysis["limitations"],
        ])
    parts.append(report["limitations_and_uncertainty"])
    for r in report["hotspots_and_contributions"]:
        parts.append(
            f"{r['subject']}：{r['discussion']}（{r['provenance']}；{'、'.join(r['evidence'])}；{r['limitations']}）"
        )
    discussion(report["conclusions"])
    parts.extend(
        [
            "### 出处表",
            _table(
                ["主张", "provenance", "证据", "工具", "依据"],
                [
                    (r["target"], r["class"], r["evidence"], r["tool"], r["rationale"])
                    for r in report["provenance"]
                ],
            ),
            _table(
                ["证据", "类别", "路径", "位置"],
                [(r["id"], r["kind"], r["path"], r["locator"]) for r in report["evidence"]],
            ),
        ]
    )
    section(7, "声明边界")
    parts.append("本报告不自动构成 ISO 认证、关键审查结论或面向公众的比较优势声明。")
    if rev := report.get("revision"):
        parts.extend(
            [
                "## 8. 本轮修订摘要",
                rev["summary"],
                "## 9. 用户意见落实矩阵",
                _table(
                    ["变更 ID", "用户意见", "实施状态", "证据位置", "验收结论"],
                    [
                        (r["change_id"], r["comment"], r["status"], r["evidence"], r["conclusion"])
                        for r in rev["comment_matrix"]
                    ],
                ),
                "## 10. 与上一轮结果的差异",
                _table(
                    ["差异", "上一轮 raw", "本轮 raw"],
                    [(r["change"], r["previous_raw"], r["current_raw"]) for r in rev["prior_diff"]],
                ),
            ]
        )
    body = "\n\n".join(parts) + "\n"
    trailer = dict(
        body_sha256=_sha(body.encode()),
        inputs={k: _sha(_canonical(v)) for k, v in inputs.items()},
        renderer="lca-report-md@2.0.0",
        renderer_sha256=_sha(Path(__file__).read_bytes()),
        schema_version="3.0.0",
    )
    return body + "<!-- harness-render " + _canonical(trailer).decode() + " -->\n"
