只读本次计划和获准资料。可使用原件、已有模型说明或导出的结果，不要求特定输入结构。按 system_lci@1 交付。先核对功能单位、边界、版本、缺口及计入依据。引用其他成果时注明原版和条目，正式计入表缺失就说明限制。保留 context 中全部计划字段及空字符串，upstream 列出资料及位置，provenance 记录系统来源与适用范围，evidence 摘述基准、关键证据和局限。研究说明非空时可引用 notes#段落。ref 用完整资料 ID#位置。推算用 calculation.evaluate 的具名 inputs，给出数量、单位、ref 或前次 calculation_id。把实际返回的 calculation_id、formula、inputs 放在结果的 calculation，保留未舍入值。

建模时在 processes 按过程记录单位参考产出，scale 为达到本次需求的过程倍数，单位填 1。data.items 的 reference 记录最终需求量，link 为每份过程参考产出所需的供方产品，provider 指向供方过程。连接前统一产品名称与单位。external 为单列外购量，elementary 为直接环境流。alternative 用 alternative_to 指明已选表示，internal 保留内部回用，两者均 excluded。未核实的交换暂标 held，写明原因。缺数量填 null 并标 unknown，不得补零。只交模型时 stage=assembly，inventory、impacts 留空。

求解时先确认过程连接和倍率。可直接读取已有结果，或对关系明确的模型按流、流向、介质、地点和单位分别汇总倍率乘直接量，保留各过程分量 parts。已求出环境流用 stage=lci，另有影响指标用 lcia。inventory 与 impacts 分别列基本流和影响指标。来源 source 选 reported（资料）、scaled_exchanges（缩放汇总，仅清单）或 openlca（本轮求解）。只有外购量或影响因子不能证明求得了环境流。缺供方、未解循环、单位不明或方法不符时交 partial，并逐条写 gaps。完全无可用结果时 stage=unresolved、coverage=no_data，upstream 留下查阅位置。

数据库栏只记录计划，自动填入的库名不能证明实际使用。使用本轮 openLCA 结果时，核对系统、参考单位和方法。用 read_system_result 分页检查 inventory 和 impacts。solver 记录回执号、产品系统 ID、数量、单位及所用方法 ID。回执按版本留存，主稿可摘录研究要求的结果，保留 flow_id、方向、location_id 或 impact_id，ref 用本轮回执号#结果位置。工具不可用或没有合适模型时记录缺口，禁止捏造求解记录或修改数据库。
