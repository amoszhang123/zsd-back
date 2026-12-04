"""打卡地理围栏：距离计算 + 地址转坐标。

为什么单独一个模块：
  * 距离要用 Haversine（球面），不能用平面勾股 —— 精度差在几百米量级上不可忽略
  * 地址转坐标要调腾讯位置服务的 **WebService API**（不是 JS API），
    key 只放在服务器 .env 里，前端拿不到，也不用配安全域名
"""

from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request

EARTH_RADIUS_M = 6_371_000

# 腾讯位置服务的地址解析接口（免费额度足够一个小厂用）
_GEOCODE_URL = "https://apis.map.qq.com/ws/geocoder/v1/"


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两点间球面距离（米）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def judge(
    settings: dict,
    lat: float | None,
    lng: float | None,
) -> tuple[float | None, bool, str]:
    """判断一次打卡是否在允许范围内。

    返回 (距打卡点米数, 是否越界标记, 拒绝原因)。
    拒绝原因非空表示这次打卡应该被拦下。

    分级规则（与产品确认过）：
      * 未配置打卡点，或未启用校验 → 不拦、不标记
      * 半径内            → 正常
      * 半径 ~ 半径×容差  → **放行但标记**（GPS 在厂房里漂移是常态，直接拦会让人打不了卡）
      * 超过 半径×容差    → 拒绝
      * 没有定位          → 拒绝（产品明确要求"必须定位才能打卡"）
    """
    w_lat = settings.get("work_lat")
    w_lng = settings.get("work_lng")

    # 没配打卡点 = 还没启用这个功能，一切照旧
    if w_lat is None or w_lng is None:
        return None, False, ""

    if lat is None or lng is None:
        if settings.get("enforce_geofence"):
            return None, False, (
                "打卡需要位置信息。请在手机上允许小程序获取位置，"
                "并到厂区内再试；如果一直拿不到，请联系管理员手动补卡。"
            )
        return None, False, ""

    d = distance_m(lat, lng, float(w_lat), float(w_lng))
    radius = float(settings.get("radius_m") or 300)
    tol = float(settings.get("tolerance_ratio") or 1.5)
    limit = radius * tol

    if not settings.get("enforce_geofence"):
        # 未启用校验：只记距离，方便上线前先观察真实漂移有多大
        return round(d), False, ""

    if d <= radius:
        return round(d), False, ""
    if d <= limit:
        return round(d), True, ""
    return round(d), True, (
        f"你当前位置距打卡点约 {d:.0f} 米，超出允许范围（{limit:.0f} 米）。"
        f"请到厂区内再打卡；如确实在厂内，可能是信号问题，请联系管理员补卡。"
    )


def geocode(address: str, key: str) -> tuple[float, float, str]:
    """地址 → 经纬度（腾讯位置服务 WebService）。

    返回 (lat, lng, 规范化后的地址)。失败抛 ValueError，消息可直接展示给用户。
    """
    if not key:
        raise ValueError(
            "服务器还没配置腾讯位置服务的 key（TMAP_KEY），暂时无法按地址定位。"
            "可以先用「用我的当前位置」取坐标。"
        )
    query = urllib.parse.urlencode({"address": address, "key": key})
    req = urllib.request.Request(f"{_GEOCODE_URL}?{query}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"地址解析服务暂时不可用：{exc}") from exc

    if data.get("status") != 0:
        raise ValueError(f"找不到这个地址（{data.get('message') or '请写得更具体一些'}）")

    loc = (data.get("result") or {}).get("location") or {}
    lat, lng = loc.get("lat"), loc.get("lng")
    if lat is None or lng is None:
        raise ValueError("地址解析没有返回坐标，请换个更具体的写法")
    title = (data.get("result") or {}).get("title") or address
    return float(lat), float(lng), title
