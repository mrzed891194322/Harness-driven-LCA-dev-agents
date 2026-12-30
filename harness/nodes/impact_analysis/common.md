按 impact_analysis@1 交付，保留 context 的全部计划字段及空字符串。直接读取获准资料，或在授权范围内对已有模型重算。upstream 记录所用文件和版本位置。ref 用完整资料 ID#位置，引用导出成果时定位到条目。研究说明非空时可引用 notes#段落。选定一个 metric，区分环境流 elementary、影响指标 impact 和因子试算 factor_estimate。核对功能单位、基准、边界、方法、方向及单位。

按本轮计划判定 coverage。要求的分析已完成就用 complete，范围外限制写在 limitations。计划内有缺项用 partial，gaps 逐项注明，不以零补缺。没有可核结果用 no_data，metric 留空对象，contributions 和 scenarios 留空数组。evidence 记录主要数字和依据，conclusions 写出适用范围内的结论。

贡献只加互斥的直接量，保留正负号。使用因子时分别填 activity、factor 和 amount。只知道总量时保留 metric.total，无依据不得分摊。已知总量却只有部分分解时，若已列贡献之和不同于总量，另用 metric.unallocated 记录未分解的带符号差额和依据，不推断归属。本轮求解回执可直接核对的分解可省略差额。

每个独立情景从同一基准出发，填参数 before、after、固定项 held_fixed、结果 result、绝对变化 delta 与相对变化 relative_pct。basis 分 reported、recomputed 和 openlca。推算用 calculation.evaluate，具名 inputs 给出数量、单位及 ref，连续计算可用 calculation_id。结果的 calculation 记录真实回执的 calculation_id、formula、inputs。占比和相对变化用 %，附 share_calculation 和 relative_calculation。基准为零时百分数填 null，不附百分数回执。

只有已覆盖小计时用 metric.subtotal，share_pct 和 relative_pct 均填 null，不附百分数回执。可在相同缺项下做局部情景。用 metric.subtotal_scope.included 和 excluded 分别列已覆盖项和缺项 ID，已列贡献时 included 与全部贡献 ID 一致。各情景标 scope=subtotal，只填已覆盖范围的结果和绝对变化。单项因子试算重算时用 changed_id 指向已覆盖贡献，changed_field 选 activity 或 factor，其余项固定。无法确认范围一致时保留小计和缺口，不推断情景。

数据库栏只记录计划。用本轮 openLCA 时先核对模型、功能单位、方法和参数原值。solver 填回执号、系统 ID、数量、单位及所用方法 ID。metric 保留 target_id，环境流另记 direction 与 location_id。贡献用 process_id、flow_id 标明过程及其技术流，情景按 low、high 标注 variant。用 read_system_result 的原始 indices 定位，基准、贡献和情景的 ref 分别用回执号#/inventory/行号或 #/impacts/行号、#/contributions/行号、#/scenarios/行号，行号从 0 起。没有本轮求解回执时引用已有资料或记录缺口。
