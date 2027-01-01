按委托的计量基准和系统边界，从文献、工单、报表或已有清单中提取各工序的投入、产出、废物和排放。按前景清单 Schema（foreground@5）组织数据，保留原始编号、数量、单位与出处，区分原始记录、推算和假设。缺量保留未知，注明范围内的证据缺口。
按工序边界判断流向。外购物料、水、能源及接收处理的废料为 external_input，产品和副产品为 external_output，废物为 waste_output，排放为 emission_output。厂内流转区分提供方 internal_output 和接收方 internal_input。计算方式不决定流向，参数没有流向。
