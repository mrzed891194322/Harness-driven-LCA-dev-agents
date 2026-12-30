按 impact_analysis@1 交付。保留 context 中全部计划字段及空字符串。直接读取原始资料、已有清单或影响结果，也可在授权范围内对已有模型重算。用 upstream 记录所用文件和版本定位。研究说明非空时可引用 notes#段落。ref 用完整资料 ID#位置，引用上游导出资料时追到其具体条目。按研究范围确定一个 metric，区分环境流 elementary、影响指标 impact 和外部因子试算 factor_estimate。核对功能单位、基准、边界、方法、方向及单位。evidence 摘述主要数字和证据，conclusions 和 limitations 说明结论及适用条件。

贡献采用同一口径下互斥的直接量，不叠加已含上游的总量。保留负值并核对合计。使用单项因子时分别填 activity、factor 和 amount。已有分解可直接引用。仅有部分计量时标明缺项和范围，使用 subtotal，不能作全系统占比。只有基准总量时可以报告 total，但无依据不得分摊或假设参数关系。每个独立情景回到同一基准，记录参数 before、after、固定项 held_fixed、结果 result 和变化 delta。basis 分 reported、recomputed 和 openlca。相对变化和占比用百分数，基准为零时填 null。有部分结果用 partial。没有可核结果用 no_data，此时 metric 可留空对象，contributions 和 scenarios 留空数组。gaps 写出缺口，不以零补缺。

推算用 calculation.evaluate，具名 inputs 给出数量、单位及 ref，连续计算可用 calculation_id。将真实回执的 calculation_id、formula、inputs 写入结果的 calculation。百分数另用 share_calculation 和 relative_calculation，单位填 %，保留未舍入值。局部复核按贡献 ID 定位，情景或整稿复核可不填 ID。

数据库栏只记录计划，自动填入的库名不能证明实际使用。使用本轮 openLCA 结果时先核对已有系统、功能单位、方法和参数原值。read_system_result 可分页取回各段。solver 填回执号、系统 ID、数量、单位及所用方法 ID。metric 中保留 target_id，环境流另记方向与 location_id。贡献用 process_id、flow_id 标明过程及其技术流。场景按 low、high 标注 variant。ref 用回执号#结果位置。无本轮求解回执时，明确引用已有资料或记录缺口。
