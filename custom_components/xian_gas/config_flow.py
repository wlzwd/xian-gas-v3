"""西安秦华天然气集成 - UI 配置流（V3 加密直连版）"""

import json
import logging

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback

from .allocation import normalize_device_configs
from .api import XianGasAPI, XianGasAuthError
from .const import (
    CONF_ALLOCATION_DEVICES,
    CONF_CARD_ID,
    CONF_OPENID,
    CONF_REFRESH_HOUR,
    CONF_REFRESH_MINUTE,
    CONF_USER_ID,
    CONF_USER_NAME,
    DEFAULT_REFRESH_HOUR,
    DEFAULT_REFRESH_MINUTE,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


async def _validate_and_resolve_account(
    openid: str, card_id: str = ""
) -> tuple[str, str]:
    """验证 openid 并自动获取/校验卡号与户主名。"""
    async with aiohttp.ClientSession() as session:
        api = XianGasAPI(session=session, openid=openid, card_id=card_id)
        await api.authenticate(force=True)
        cards = await api.fetch_user_cards()

    if not cards:
        raise ValueError("no_cards")

    selected = None
    target_card = (card_id or "").strip()
    if target_card:
        for item in cards:
            if str(item.get("cardId", "")).strip() == target_card:
                selected = item
                break
        if selected is None:
            raise ValueError("card_not_found")
    else:
        selected = cards[0]

    resolved_card_id = str(selected.get("cardId", "")).strip()
    resolved_user_name = str(selected.get("userName", "")).strip()
    if not resolved_card_id:
        raise ValueError("no_cards")
    return resolved_card_id, resolved_user_name


class XianGasConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """配置流程 - 只需填微信 openid（卡号可留空自动获取）"""

    VERSION = 2

    async def async_step_user(self, user_input=None):
        """用户添加集成时的第一步"""
        errors: dict[str, str] = {}

        if user_input is not None:
            openid = user_input.get(CONF_OPENID, "").strip()
            input_card_id = user_input.get(CONF_CARD_ID, "").strip()

            if not openid:
                errors[CONF_OPENID] = "openid_required"
            else:
                try:
                    resolved_card_id, resolved_user_name = (
                        await _validate_and_resolve_account(openid, input_card_id)
                    )
                except XianGasAuthError as err:
                    _LOGGER.warning("秦华燃气鉴权验证失败: %s", err)
                    errors["base"] = "invalid_auth"
                except ValueError as err:
                    errors["base"] = str(err)
                except Exception as err:
                    _LOGGER.exception("秦华燃气验证连接异常: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    await self.async_set_unique_id(resolved_card_id)
                    self._abort_if_unique_id_configured()

                    entry_data = {
                        CONF_OPENID: openid,
                        CONF_USER_ID: openid,
                        CONF_CARD_ID: resolved_card_id,
                        CONF_USER_NAME: resolved_user_name,
                        CONF_REFRESH_HOUR: user_input.get(
                            CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR
                        ),
                        CONF_REFRESH_MINUTE: user_input.get(
                            CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE
                        ),
                    }
                    title = f"秦华燃气 {resolved_card_id}"
                    if resolved_user_name:
                        title = f"{title} ({resolved_user_name})"
                    return self.async_create_entry(title=title, data=entry_data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_OPENID,
                        default=(user_input or {}).get(CONF_OPENID, ""),
                    ): str,
                    vol.Optional(
                        CONF_CARD_ID,
                        default=(user_input or {}).get(CONF_CARD_ID, ""),
                    ): str,
                    vol.Required(
                        CONF_REFRESH_HOUR,
                        default=(user_input or {}).get(
                            CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=23)),
                    vol.Required(
                        CONF_REFRESH_MINUTE,
                        default=(user_input or {}).get(
                            CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=59)),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """选项流（兼容 HA 2025+ OptionsFlow）"""
        return XianGasOptionsFlow()


class XianGasOptionsFlow(config_entries.OptionsFlow):
    """选项配置流 - 两步：基础参数 → 设备分配"""

    def __init__(self) -> None:
        self._base_data: dict | None = None

    async def async_step_init(self, user_input=None):
        """第一步：基础配置"""
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        current_openid = current.get(CONF_OPENID) or current.get(CONF_USER_ID, "")

        if user_input is not None:
            openid = user_input.get(CONF_OPENID, "").strip()
            input_card_id = user_input.get(CONF_CARD_ID, "").strip()

            if not openid:
                errors[CONF_OPENID] = "openid_required"
            else:
                try:
                    resolved_card_id, resolved_user_name = (
                        await _validate_and_resolve_account(openid, input_card_id)
                    )
                except XianGasAuthError as err:
                    _LOGGER.warning("秦华燃气选项鉴权验证失败: %s", err)
                    errors["base"] = "invalid_auth"
                except ValueError as err:
                    errors["base"] = str(err)
                except Exception as err:
                    _LOGGER.exception("秦华燃气选项连接异常: %s", err)
                    errors["base"] = "cannot_connect"
                else:
                    self._base_data = {
                        CONF_OPENID: openid,
                        CONF_USER_ID: openid,
                        CONF_CARD_ID: resolved_card_id,
                        CONF_USER_NAME: resolved_user_name,
                        CONF_REFRESH_HOUR: user_input.get(
                            CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR
                        ),
                        CONF_REFRESH_MINUTE: user_input.get(
                            CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE
                        ),
                    }
                    return await self.async_step_devices()

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_OPENID,
                        default=(user_input or {}).get(CONF_OPENID, current_openid),
                    ): str,
                    vol.Optional(
                        CONF_CARD_ID,
                        default=(user_input or {}).get(
                            CONF_CARD_ID, current.get(CONF_CARD_ID, "")
                        ),
                    ): str,
                    vol.Required(
                        CONF_REFRESH_HOUR,
                        default=(user_input or {}).get(
                            CONF_REFRESH_HOUR,
                            current.get(CONF_REFRESH_HOUR, DEFAULT_REFRESH_HOUR),
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=23)),
                    vol.Required(
                        CONF_REFRESH_MINUTE,
                        default=(user_input or {}).get(
                            CONF_REFRESH_MINUTE,
                            current.get(CONF_REFRESH_MINUTE, DEFAULT_REFRESH_MINUTE),
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=59)),
                }
            ),
            errors=errors,
        )

    async def async_step_devices(self, user_input=None):
        """第二步：设备分配配置"""
        if user_input is not None:
            result = dict(self._base_data or {})
            devices = user_input.get(CONF_ALLOCATION_DEVICES, "")
            result[CONF_ALLOCATION_DEVICES] = normalize_device_configs(devices)
            return self.async_create_entry(data=result)

        options = self.config_entry.options
        existing_devices = options.get(CONF_ALLOCATION_DEVICES, [])

        if existing_devices:
            default_text = json.dumps(existing_devices, ensure_ascii=False, indent=2)
        else:
            default_text = json.dumps(
                [
                    {"entity": "switch.youyanji", "name": "燃气灶"},
                    {"entity": "switch.reshuiqi", "name": "热水器"},
                ],
                ensure_ascii=False,
                indent=2,
            )

        return self.async_show_form(
            step_id="devices",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ALLOCATION_DEVICES,
                        default=default_text,
                    ): str,
                }
            ),
        )
