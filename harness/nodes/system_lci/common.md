按 system_lci@1 交付。只读计划和获准资料，可用原件、模型说明或已有结果，不要求特定输入结构。保留 context 中全部计划字段及空字符串，upstream 列出资料及位置，provenance 记录系统来源和边界，evidence 摘述基准与依据。ref 用完整资料 ID#位置，研究说明非空时可引用 notes#段落。引用其他成果时注明原版和条目。本轮求解有 system_result 写入权限时，直接采用回执和选定目标，不手抄计划或计算字段。手工推算用 calculation.evaluate，具名 inputs 给出数量、单位、ref 或前次 calculation_id。把真实回执的 calculation_id、formula、inputs 放在结果的 calculation，保留未舍入值。

按本轮计划范围判断 coverage。仅要求前景建模且约定的交换已核实时，stage=assembly、coverage=complete，inventory 和 impacts 留空。不要求的背景求解或评价只在 provenance 简述边界。整份主稿都不要转录计划排除的因子、情景或试验提示。计划内已取得部分结果但有缺项用 partial，gaps 逐项说明。连最终需求也待核时，可用 stage=unresolved 保留已知过程。完全没有可用数据用 stage=unresolved、coverage=no_data，upstream 保留查阅位置。

建模时 processes 记录单位参考产出，scale 为达到本次需求的过程倍数，单位填 1。data.items 的 reference 记录最终需求量，link 为每份过程参考产出所需的供方产品，provider 指向供方过程。连接前统一产品名称与单位。核对每个已知的参考产出乘倍率是否等于最终需求与下游连接量之和。external 为单列外购量，elementary 为直接环境流。alternative 用 alternative_to 指明已选表示，internal 保留内部回用，两者均 excluded。待核交换标 held 并说明原因，缺数量填 null、状态 unknown，不补零。

求解时先核对功能单位、版本、供方连接和倍率。可读取已有结果，或按环境流、流向、介质、地点和单位分别汇总倍率乘直接量，保留各过程分量 parts。已有环境流用 stage=lci，另有影响指标用 lcia。inventory 与 impacts 分别列基本流和影响指标。来源 source 选 reported（资料）、scaled_exchanges（缩放汇总，仅清单）或 openlca（本轮求解）。仅有外购量或影响因子不能证明求得了环境流。

数据库栏只记录计划。用本轮 openLCA 时核对系统、参考单位和方法。手动填写时 solver 记录回执号、产品系统 ID、数量、单位及所用方法 ID。主稿可摘录研究要求的结果，保留 flow_id、方向与 location_id 或 impact_id。用 read_system_result 的原始 indices 定位，ref 填回执号#/inventory/行号或回执号#/impacts/行号，行号从 0 起。无可用模型时记录缺口，禁止捏造求解记录或修改数据库。
