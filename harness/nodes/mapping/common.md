交付 mapping@4。分清实测、原始采用量、供方量。缺证保留待核，不用零或其他口径代替。选用供方须有本轮 inspect_provider 回执。核对过程类型与计划。工具引用选定供方时，trace.ref 只填本轮供方回执编号，说明写在 reason。核对服务覆盖时区分通用流与具体过程，说明截断或相互矛盾时补查过程或交换，无法确认则暂缓。比较重叠及遗漏，输入数量或否定描述不足以证明覆盖，证据冲突未解时保留待核和相关行号。计划要求的附加环节若已覆盖，用 included 并以 scope_quote 引用支持覆盖的过程原文，另行覆盖用 separate 和 covered_by 行号；确实无需附加环节才用 not_required。未核清用 unknown 或 missing。原文单位含糊时保留原文，禁止擅定换算。对附带组分核实是否已由供方覆盖，另计要有依据。缺口不妨碍独立行计入。
复核记录独立保存，勿把 trace.review 设为 verified。认可缺口不等于证实数值。
已查证但仅部分可用时填 partial 和 gaps。无可支持条目用 no_data、空 data.items、evidence 查证记录及 gaps。读取出错应先纠正，不能据此断言没有数据。
只有需要保留备选且已有映射行时才补候选，用 read(index=true) 核对行 ID。可直接选供方，尚未建行时保留回执编号，按需交接，不要原样重试。
按本轮计划范围判断完整度。partial 中已记录的计量、折算与供方回执仍须逐项核对。原件同时列出同一需求的合计、小计和明细时，在 map_record 用 parent_id 指向本映射内直属合计行 ID，可逐级关联。只计入合计或其下级中的一个层级，其他表示保留并注明排除原因。独立订单即使数量相同、供方相同也分别保留原始定位。无法判明是否重叠时暂缓相关行，继续处理独立需求。
从原件推算主量，在 map_record 提交 observations 和本轮 calculation_id。map_select 的同量纲自动换算会沿用推算回执的精确值。需自行折算推算主量时，用主量 calculation_id 作输入，结果编号作为 conversion_id。推算交付基准用 map_summary 的 reference_flow.calculation_id。rounded_quantity 仅供展示。
