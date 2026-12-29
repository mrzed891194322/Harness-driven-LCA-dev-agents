交付 mapping@4。分清实测、原始采用量、供方量。缺证保留待核，不用零或其他口径代替。选用供方须有本轮 inspect_provider 回执。核对过程类型与计划。比较重叠及遗漏，输入数量或否定描述不足以证明覆盖，证据冲突未解时保留待核和相关行号。计划要求的附加环节若已覆盖，用 included 并以 scope_quote 引用支持覆盖的过程原文，另行覆盖用 separate 和 covered_by 行号；确实无需附加环节才用 not_required。未核清用 unknown 或 missing。原文单位含糊时保留原文，禁止擅定换算。对附带组分核实是否已由供方覆盖，另计要有依据。缺口不妨碍独立行计入。
复核记录独立保存，勿把 trace.review 设为 verified。认可缺口不等于证实数值。
已查证但仅部分可用时填 partial 和 gaps。无可支持条目用 no_data、空 data.items、evidence 查证记录及 gaps。读取出错应先纠正，不能据此断言没有数据。
只有需要保留备选且已有映射行时才补候选，用 read(index=true) 核对行 ID。可直接选供方，尚未建行时保留回执编号，按需交接，不要原样重试。
