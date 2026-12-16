"""@brief 两个开始工具的共享请求工厂。"""

from worldmock.state.interaction.requests import StartMainActivityRequest, StartSideActivityRequest


def main_request(action, target, detail=None):
    """@brief start_main_activity：出行写目的地与出行方式，在地点做事写当前地点与单元名，睡眠写分钟数。"""
    return StartMainActivityRequest.model_validate({"action": action, "target": target, "detail": detail})


def side_request(action, *targets, detail=None, prefer=None):
    """@brief start_side_activity：购买逐份写商品名且 detail 为 null；使用内容 app 只写一个 app 名并可写简短意图 detail。"""
    return StartSideActivityRequest.model_validate(
        {"action": action, "target": list(targets), "detail": detail, "prefer": prefer},
    )
