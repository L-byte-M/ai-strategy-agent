RETURN_TYPE_ENUM = ["total", "im_long", "im_short"]
RETURN_TYPE_ENUM_WITH_ALL = ["total", "im_long", "im_short", "all"]

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "get_player_return",
            "description": "查询某选手某期某类收益。返回name(选手真实姓名，展示用)、player(内部标识)、value(小数)、value_display(百分比字符串)、交易次数、是否有效、无效原因、rank(排名)。展示选手必须用name字段，展示收益必须用value_display。注意：总收益有效性规则——任一类策略（IM日内多或空）无效则总收益视为无效(is_valid=false)，但value/value_display仍返回原始收益值，必须展示该数值并标注无效原因；仅当value_display为null时才表示无收益数据。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数，如1表示第一期"},
                    "player": {"type": "string", "description": "选手标识，支持'第1名'、'15号'、'15'或姓名"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型：total总收益/im_long IM-日内多/im_short IM-日内空，默认total"},
                },
                "required": ["period", "player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_history",
            "description": "查询某选手所有期的某类收益历史。返回count与items（含各期value_display、交易次数、有效性、排名）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "选手标识，支持'第1名'、'15号'或姓名"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_period_ranking",
            "description": "查询某期某类收益排名（仅有效策略，按收益 value 降序）。任一类策略无效的选手会被排除。返回 items 中每项含 rank(有效榜单排名，1=收益最高)、name(真实姓名)、player(内部标识，禁展示)、value_display、trades。展示'第N名'直接用 rank 字段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                    "top_n": {"type": "integer", "description": "返回前N名，默认10", "default": 10},
                },
                "required": ["period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_best",
            "description": "查询某选手某类收益【数值最高】的一期（仅有效策略，按 value 排序，非按 rank 排序）。返回期数、value_display、rank 等。⚠️重要：本工具返回的是'最高收益期'，不是'最佳排名期'。'最佳排名'指 rank 最小值（1=冠军），请改用 get_player_rank_summary 直接获取，禁止用本工具替代。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "选手标识"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_worst",
            "description": "查询某选手某类收益【数值最低】的一期（仅有效策略，按 value 排序）。注意：'最低收益'=value 最小（可能是大亏的负数），不是'最差排名'。最差排名请用 get_player_rank_summary 取 worst_rank 字段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "选手标识"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_period_top",
            "description": "查询某期某类收益最高的选手（仅有效策略，按 value 降序取第1位）。用于回答「第N期谁收益最高」或「第N期冠军」（在有效榜单中 rank=1 即收益最高）。注意：若原始 rank=1 的选手策略无效被排除，本工具返回的是有效榜单中收益最高的另一位选手。返回name(选手真实姓名)、player(内部标识)、rank(排名)与value_display。展示选手用name字段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_period_bottom",
            "description": "查询某期某类收益最低的选手（仅有效策略，按 value 升序取第1位）。注意：'最低收益'=value 最小（可能是大亏的负数），不是'最差排名'。返回name、player、rank与value_display。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_global_ranking",
            "description": "全局某类收益排名（按各期有效收益累计）。返回total_value_display/avg_value_display。总收益排名自动排除任一类无效的选手记录。",
            "parameters": {
                "type": "object",
                "properties": {
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                    "top_n": {"type": "integer", "description": "返回前N名，默认10", "default": 10},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_players",
            "description": "对比两名选手同一期同一类收益。返回双方详情、差值diff_display、winner与conclusion。对比问题必须调用此工具，禁止自行心算。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "player_a": {"type": "string", "description": "选手A，支持'第1名'/'1号'"},
                    "player_b": {"type": "string", "description": "选手B，支持'第2名'/'2号'"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["period", "player_a", "player_b"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_invalid_strategies",
            "description": "查询某期所有无效策略及原因。可按收益类型过滤。每个收益类型独立判断；总收益遵循实质有效规则。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM_WITH_ALL, "description": "收益类型，all表示所有类型，默认all"},
                },
                "required": ["period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_invalid",
            "description": "查询某选手所有期的无效记录（含各收益类型）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "选手标识"},
                },
                "required": ["player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_invalid_stats",
            "description": "查询各期无效策略统计，按无效数量降序。返回无效数、总数、无效率、Top3无效原因。用于回答'哪期无效最多'。",
            "parameters": {
                "type": "object",
                "properties": {
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM_WITH_ALL, "description": "收益类型，all表示所有类型，默认all"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_period_list",
            "description": "列出所有期数及每期选手数、有效数、无效数（总收益实质有效：三类都有效才算有效）。不确定有哪些期时先调用此工具。",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_period_rank_range",
            "description": "查询某期指定 rank 区间或末尾N名的有效选手（仅有效策略，按收益降序重新编号 rank，与 get_period_ranking 同口径）。用于回答'后三名/倒数第N名/第N名到第M名/中间名次/前半段/后半段'等区间查询。返回 total_count(有效策略总数)、items(含 rank/name/value_display，rank=1为有效策略中收益最高)。展示'第N名'直接用 rank 字段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "start_rank": {"type": "integer", "description": "起始 rank（闭区间，正整数）。如查第5名到第10名传 start_rank=5, end_rank=10"},
                    "end_rank": {"type": "integer", "description": "结束 rank（闭区间，正整数）"},
                    "last_n": {"type": "integer", "description": "末尾N名（rank 最大的N位）。如查后三名传 last_n=3。提供此参数时忽略 start_rank/end_rank"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                },
                "required": ["period"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_rank_summary",
            "description": "返回某选手的排名摘要：参赛期数、有效参赛期数、最佳排名(有效榜rank最小值)、最差排名(有效榜rank最大值)、夺冠次数(有效榜rank=1的期数)、取得最佳排名的期数列表、各期 rank 与收益明细。rank=有效榜单排名(1=该期有效策略中收益最高，无效选手不计入)。用于回答'某选手最佳排名/最差排名/拿过几次冠军/排名变化'等问题。⚠️查询'最佳排名'必须用本工具，禁止用 get_player_best（后者按收益值排序）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "player": {"type": "string", "description": "选手标识，支持'第1名'、'15号'或姓名"},
                },
                "required": ["player"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_player_by_value",
            "description": "查询某期某类收益等于指定数值的选手（包含有效和无效选手，默认精确匹配）。用于回答'收益是X%的选手是谁'/'收益等于X的选手'等按数值查找的问题。value传小数：0%传0.0，14.85%传0.1485，-6.96%传-0.0696。返回items含name/value_display/is_valid/invalid_reason，可能有多人匹配。",
            "parameters": {
                "type": "object",
                "properties": {
                    "period": {"type": "integer", "description": "期数（整数）。第十九期传19，第三期传3"},
                    "value": {"type": "number", "description": "目标收益小数。0%传0.0，14.85%传0.1485，-6.96%传-0.0696"},
                    "return_type": {"type": "string", "enum": RETURN_TYPE_ENUM, "description": "收益类型，默认total"},
                    "tolerance": {"type": "number", "description": "匹配容差，单位与 value 相同（小数）。'±0.5个百分点'传0.005，'±1%'传0.01，'附近/左右'建议传0.005；精确匹配传0或不传"},
                },
                "required": ["period", "value"],
            },
        },
    },
]
