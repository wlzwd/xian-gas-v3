"""西安秦华天然气集成 - 入口

功能：
1. 定时从秦华燃气 V3 加密 API 获取数据（余额、日用量、缴费记录）
2. 本地 JSON 存储到 .storage/xian_gas/
3. 根据用户配置的设备实体进行燃气分配
"""

import logging
from pathlib import Path

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .api import XianGasAPI
from .const import (
    CONF_CARD_ID,
    CONF_OPENID,
    CONF_REFRESH_HOUR,
    CONF_REFRESH_MINUTE,
    CONF_USER_ID,
    CONF_USER_NAME,
    DEFAULT_REFRESH_HOUR,
    DEFAULT_REFRESH_MINUTE,
    DEVICE_NAME,
    DOMAIN,
    STORAGE_DIR,
)
from .coordinator import XianGasCoordinator
from .store import GasStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "button"]


def _get_effective_config(entry: ConfigEntry) -> dict:
    """合并 entry.data 与 entry.options（options 优先）。"""
    return {**(entry.data or {}), **(entry.options or {})}


def _get_refresh_time(entry: ConfigEntry) -> tuple[int, int]:
    """读取用户设置的每日刷新时间（小时, 分钟）。"""
    cfg = _get_effective_config(entry)
    hour = cfg.get(CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR)
    minute = cfg.get(CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE)
    return int(hour), int(minute)


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """从旧版（V1 静态 TokenS）平滑迁移到 V2（openid 自动鉴权）。"""
    if config_entry.version < 2:
        new_data = dict(config_entry.data)
        if CONF_OPENID not in new_data and new_data.get(CONF_USER_ID):
            new_data[CONF_OPENID] = new_data[CONF_USER_ID]
        hass.config_entries.async_update_entry(config_entry, data=new_data, version=2)
        _LOGGER.info("已将 xian_gas 配置从 v1 迁移至 v2")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """设置集成"""
    config = _get_effective_config(entry)
    openid = config.get(CONF_OPENID) or config.get(CONF_USER_ID, "")
    card_id = config.get(CONF_CARD_ID, "")
    user_name = config.get(CONF_USER_NAME, "")

    # 创建 aiohttp session
    session = aiohttp.ClientSession()

    # 创建 V3 加密 API 客户端
    api = XianGasAPI(
        session=session,
        openid=openid,
        card_id=card_id,
        user_name=user_name,
    )

    # 创建存储（文件名包含卡号以区分多户）
    storage_path = str(Path(hass.config.path(STORAGE_DIR)))
    store = GasStore(storage_path, card_id=card_id)
    await hass.async_add_executor_job(store.init)

    # 燃气分配回调（coordinator 数据更新后自动触发）
    async def _auto_allocate():
        from .allocation import get_device_configs, run_allocation

        device_configs = get_device_configs(entry)
        if device_configs:
            refresh_hour, refresh_minute = _get_refresh_time(entry)
            await run_allocation(
                hass,
                store,
                device_configs,
                refresh_hour,
                refresh_minute,
            )

    # 创建协调器
    refresh_hour, refresh_minute = _get_refresh_time(entry)
    coordinator = XianGasCoordinator(
        hass=hass,
        api=api,
        store=store,
        refresh_hour=refresh_hour,
        refresh_minute=refresh_minute,
        on_data_updated=_auto_allocate,
    )

    # 注册设备（名称包含卡号和用户名）
    device_registry = dr.async_get(hass)
    device_name = f"秦华燃气 {card_id}" if card_id else "西安秦华天然气"
    if user_name:
        device_name = f"{device_name} ({user_name})"
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{DEVICE_NAME}_{card_id}")},
        name=device_name,
        manufacturer="西安秦华天然气",
        model="燃气表",
    )

    # 保存引用
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "store": store,
        "api": api,
        "session": session,
        "openid": openid,
        "card_id": card_id,
        "user_name": user_name,
        "device_name": device_name,
        "device_identifiers": {(DOMAIN, f"{DEVICE_NAME}_{card_id}")},
    }

    # 首次刷新数据
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await session.close()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise

    # 加载平台
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # 注册选项更新监听
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载集成"""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id)
        session: aiohttp.ClientSession = data["session"]
        await session.close()

        coordinator: XianGasCoordinator = data["coordinator"]
        if coordinator._remove_timer:
            coordinator._remove_timer()

        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)

    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry):
    """配置选项更新监听：认证/卡号变化则重载，否则热更新定时时间。"""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not data:
        return

    cfg = _get_effective_config(entry)
    new_openid = cfg.get(CONF_OPENID) or cfg.get(CONF_USER_ID, "")
    new_card_id = cfg.get(CONF_CARD_ID, "")

    if new_openid != data.get("openid") or new_card_id != data.get("card_id"):
        _LOGGER.info("检测到 openid 或卡号变更，正在重载 xian_gas 集成...")
        await hass.config_entries.async_reload(entry.entry_id)
        return

    coordinator: XianGasCoordinator = data["coordinator"]
    refresh_hour, refresh_minute = _get_refresh_time(entry)
    coordinator.update_schedule(hour=refresh_hour, minute=refresh_minute)
    _LOGGER.info("配置已更新，刷新时间: %02d:%02d", refresh_hour, refresh_minute)
