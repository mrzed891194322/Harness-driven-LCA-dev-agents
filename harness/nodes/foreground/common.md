按 foreground@5 交付。非空稿填 reference_flow 的 name、quantity、unit。能支持部分条目时填 partial 和 gaps。查证后确无可用行才填 no_data，保留 evidence、gaps 和空 data.items。
独立流用 flow，汇总或小计用 total，分项用 component。子项用 parent_id 指向直接上级。汇总用 map_as 选 total 或 components，避免重复。其他基准的流用 observation，参数用 parameter 并省略方向和交换类型。两者都不直接映射。
每个原始读数单列 source 记录，raw 保留原值和单位。文本用 #L行号，表格用 #工作表!单元格，其他资料用返回的定位。修正另填 correction 的 value、actor、reason、decision，只有 adopted 生效。冲突未决填 unknown 并保留各自来源。复核单独登记。
推算引用同行字段用 observation，跨行用 item_id。采用本次回执时，完整行的 trace 加 origin=derived、fields=["quantity"]、actor、ref 和 calculation_id，工具补齐公式、输入、数量与单位。
