按 foreground@5 交付。只核对计划范围。非空稿填 reference_flow 的 name、quantity、unit。覆盖完整填 coverage=complete 和 gaps=[]。范围内缺证填 partial 和 gaps。确无可用行才填 no_data、evidence、gaps，保留空清单。
schema.edit 单传 items 数组新增，每行填 id、flow、kind、process。沿用原编号。流默认按计划 basis，指定情景时填 scenario。exchange 如 external_input、internal_input、waste_output。其他基准观测用 role=observation，参数用 role=parameter 且省略 exchange，两者写明 basis。
普通流省略 role。分项加 parent_id 指向直属汇总，汇总加 map_as 选 total 或 components，小计两者都加。不要重复计量。
读数填 ref、value、unit。定位如 S1#L3、S2#表名!B2、S3#word/document.xml#P2、S4#Slide1#P1。缺量用 missing 照录原文替代 value。更正保留原值，同一行加 correction，填 ref、value、reason、decision，只有 adopted 生效。冲突未决保留各自证据并标 unknown。
跨行计算用 item_id 引用已知量。采纳回执用 calculation_id 代替读数和 ref。PDF 或复杂证据用 path="data.items[]" 和 fields 填完整行，按原件定位。
