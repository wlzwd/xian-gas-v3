"""西安秦华天然气集成 - V3 加密 API 客户端

协议说明（wkf.qhgas.com V3 协议）：
1. 鉴权：明文 POST /rs/auth {"openid": ..., "timestamp": ms}，获取 token 和 RSA-2048 公钥。
2. 业务签名：对 {"data": {...}} 紧凑 JSON + "qhgas" 计算 MD5 作为 tokenS。
3. 传输加密：
   - 随机生成 32 字节 AES-256 密钥与 16 字节 nonce
   - 使用 RSA-OAEP (SHA-256) 加密 "aesKeyHex|timestamp|nonceHex|sha256(METHOD\\nPATH\\nUA\\nTOKEN)" 作为请求头 ukey
   - 使用 AES-256-GCM 加密请求体，发送 {"encrypted": "base64(iv):base64(ciphertext+tag)"}
   - 若响应头 X-Enc-Alg == GCM，使用同一次请求的 AES 密钥解密响应体
4. 自动续期：若 token 失效（HTTP 401/403 或响应鉴权异常），自动重登并重试一次。
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from typing import Any
from urllib.parse import unquote, urlparse

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .const import (
    API_AUTH,
    API_FULSE_ANALYSIS,
    API_LAST_BALANCE,
    API_METER_READ,
    API_ORIGIN,
    API_SEARCH_SELLGAS,
    API_USER_CARD,
)

_LOGGER = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/144.0.0.0 Safari/537.36 "
    "NetType/WIFI MicroMessenger/7.0.20.1781(0x6700143B) "
    "WindowsWechat(0x63090a13) UnifiedPCWindowsWechat(0xf254210b) XWEB/26318 Flue"
)

_BASE_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": _USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": API_ORIGIN,
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class XianGasAuthError(Exception):
    """秦华燃气鉴权失败异常。"""


def _compact_json(obj: Any) -> str:
    """与前端 JSON.stringify 一致的紧凑 JSON 序列化。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _compute_token_s(body_dict: dict) -> str:
    """计算旧版兼容字段 tokenS = md5(JSON.stringify(body) + 'qhgas')。"""
    raw = _compact_json(body_dict) + "qhgas"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _normalize_api_path(url_or_path: str) -> str:
    """规范化路径（与前端 normalizeApiPath 完全一致）。"""
    path = urlparse(url_or_path).path if "://" in url_or_path else (url_or_path or "/")
    if "%" in path:
        try:
            path = unquote(path)
        except Exception:
            pass
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    if path.startswith("/api/"):
        path = path[4:]
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return path or "/"


class XianGasAPI:
    """秦华燃气 V3 加密 API 客户端。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        openid: str = "",
        card_id: str = "",
        user_name: str = "",
        user_id: str = "",
        **_legacy_kwargs: Any,
    ):
        self._session = session
        self._openid = (openid or user_id or "").strip()
        self._card_id = (card_id or "").strip()
        self._user_name = (user_name or "").strip()
        self._token: str = ""
        self._public_key: Any = None
        self._auth_lock = asyncio.Lock()

    @property
    def openid(self) -> str:
        return self._openid

    @property
    def card_id(self) -> str:
        return self._card_id

    @property
    def user_name(self) -> str:
        return self._user_name

    def _build_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = dict(_BASE_HEADERS)
        headers["Referer"] = f"{API_ORIGIN}/index.html?type=1&openid={self._openid}"
        if extra:
            headers.update(extra)
        return headers

    async def authenticate(self, force: bool = False) -> None:
        """通过 openid 调用 /rs/auth 获取会话 token 与 RSA 公钥。"""
        async with self._auth_lock:
            if not force and self._token and self._public_key is not None:
                return

            if not self._openid:
                raise XianGasAuthError("未配置微信 openid")

            payload = {
                "openid": self._openid,
                "timestamp": int(time.time() * 1000),
            }
            body = _compact_json(payload)
            _LOGGER.debug("Authenticating with %s", API_AUTH)

            try:
                async with self._session.post(
                    API_AUTH,
                    data=body,
                    headers=self._build_headers(),
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        raise XianGasAuthError(
                            f"鉴权请求失败 HTTP {resp.status}: {text[:200]}"
                        )
                    result = json.loads(text)
            except XianGasAuthError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise XianGasAuthError(f"鉴权网络请求失败: {err}") from err
            except json.JSONDecodeError as err:
                raise XianGasAuthError(f"鉴权响应 JSON 解析失败: {err}") from err

            if not isinstance(result, dict) or result.get("code") != 200 or not result.get("token"):
                raise XianGasAuthError(f"鉴权被拒绝: {str(result)[:200]}")

            session_info = result.get("session") or {}
            pub_b64 = session_info.get("publicKey")
            if not pub_b64:
                raise XianGasAuthError("鉴权响应缺少 publicKey")

            try:
                der = base64.b64decode(pub_b64)
                self._public_key = serialization.load_der_public_key(der)
            except Exception as err:
                raise XianGasAuthError(f"解析服务端 RSA 公钥失败: {err}") from err

            self._token = str(result["token"]).strip()
            if self._token.startswith("Bearer "):
                self._token = self._token[7:]
            _LOGGER.debug("秦华燃气 V3 鉴权成功")

    def _seal_request(self, method: str, url: str, body_dict: dict) -> tuple[str, dict, bytes]:
        """对请求执行 V3 混合加密，返回 (ukey_b64, encrypted_body_dict, aes_key)。"""
        aes_key = os.urandom(32)
        aes_key_hex = aes_key.hex()
        nonce_hex = os.urandom(16).hex()

        norm_path = _normalize_api_path(url)
        sig_input = f"{method.upper()}\n{norm_path}\n{_USER_AGENT}\n{self._token}"
        req_hash = hashlib.sha256(sig_input.encode("utf-8")).hexdigest()

        ukey_plain = (
            f"{aes_key_hex}|{int(time.time() * 1000)}|{nonce_hex}|{req_hash}"
        ).encode("utf-8")
        ukey_cipher = self._public_key.encrypt(
            ukey_plain,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
        ukey_b64 = base64.b64encode(ukey_cipher).decode("ascii")

        iv = os.urandom(12)
        plaintext = _compact_json(body_dict).encode("utf-8")
        ct_and_tag = AESGCM(aes_key).encrypt(iv, plaintext, None)
        encrypted_str = (
            base64.b64encode(iv).decode("ascii")
            + ":"
            + base64.b64encode(ct_and_tag).decode("ascii")
        )
        return ukey_b64, {"encrypted": encrypted_str}, aes_key

    @staticmethod
    def _unseal_response(text: str, aes_key: bytes) -> Any:
        """解密 AES-256-GCM 响应体并解析 JSON。"""
        idx = text.find(":")
        if idx <= 0:
            return json.loads(text)
        iv = base64.b64decode(text[:idx])
        ct_and_tag = base64.b64decode(text[idx + 1 :])
        plaintext = AESGCM(aes_key).decrypt(iv, ct_and_tag, None).decode("utf-8")
        try:
            return json.loads(plaintext)
        except json.JSONDecodeError:
            return plaintext

    async def _post_wx(self, url: str, data_payload: dict, _retry: bool = True) -> Any:
        """发送加密的 /rs/WX/* POST 请求，必要时自动续期并重试。"""
        await self.authenticate(force=False)

        raw_body: dict[str, Any] = {"data": data_payload}
        raw_body["tokenS"] = _compute_token_s(raw_body)

        ukey_b64, enc_body, aes_key = self._seal_request("POST", url, raw_body)
        headers = self._build_headers(
            {
                "Authorization": f"Bearer {self._token}",
                "Token": self._openid,
                "Cookie": f"Authorization={self._token}",
                "ukey": ukey_b64,
            }
        )

        endpoint = url.split("/")[-1]
        try:
            async with self._session.post(
                url,
                data=_compact_json(enc_body),
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                text = await resp.text()
                enc_alg = resp.headers.get("X-Enc-Alg", "").upper()

                if resp.status in (401, 403):
                    if _retry:
                        _LOGGER.info("Token 可能已过期 (%s)，正在重新鉴权重试 %s", resp.status, endpoint)
                        await self.authenticate(force=True)
                        return await self._post_wx(url, data_payload, _retry=False)
                    _LOGGER.error("API 鉴权失败 %s (%s): %s", resp.status, endpoint, text[:200])
                    return None

                if resp.status != 200:
                    _LOGGER.error("API error %s from %s: %s", resp.status, endpoint, text[:200])
                    return None

                if enc_alg == "GCM":
                    data = self._unseal_response(text, aes_key)
                else:
                    data = json.loads(text)

                # 若返回体提示 token/会话失效，重登再试一次
                if (
                    _retry
                    and isinstance(data, dict)
                    and data.get("code") in (401, 403)
                ):
                    _LOGGER.info("响应提示鉴权失效，重新鉴权重试 %s", endpoint)
                    await self.authenticate(force=True)
                    return await self._post_wx(url, data_payload, _retry=False)

                return data

        except aiohttp.ClientError as err:
            _LOGGER.error("Request to %s failed: %s", url, err)
            return None
        except asyncio.TimeoutError:
            _LOGGER.error("Request to %s timed out", url)
            return None
        except Exception as err:
            _LOGGER.error("Unexpected error for %s: %s", url, err)
            return None

    async def fetch_user_cards(self) -> list[dict]:
        """获取当前微信 openid 绑定的燃气卡列表。"""
        result = await self._post_wx(API_USER_CARD, {"userId": self._openid})
        if isinstance(result, list):
            return result
        return []

    async def _ensure_card_info(self) -> None:
        """若未填写卡号或户主名，自动从 userCard 接口补全。"""
        if self._card_id and self._user_name:
            return
        cards = await self.fetch_user_cards()
        if not cards:
            return
        matched = None
        if self._card_id:
            for item in cards:
                if str(item.get("cardId", "")).strip() == self._card_id:
                    matched = item
                    break
        if matched is None:
            matched = cards[0]
        if not self._card_id:
            self._card_id = str(matched.get("cardId", "")).strip()
        if not self._user_name:
            self._user_name = str(matched.get("userName", "")).strip()

    async def fetch_meter_read(self) -> list[dict] | None:
        """获取基础数据（余额、累计用气、单价、更新日期）。"""
        await self._ensure_card_info()
        if not self._card_id:
            _LOGGER.error("未能获取到有效的卡号 cardId")
            return None
        data = {
            "cardId": self._card_id,
            "userName": self._user_name,
            "nowPrice": "2.18",
        }
        result = await self._post_wx(API_METER_READ, data)
        if isinstance(result, list) and result:
            return result

        # 若 meterRead 为空，尝试用 getLastBalance 兜底构建兼容结构
        bal = await self.fetch_last_balance()
        if isinstance(bal, dict) and bal.get("resultValue") == 0:
            return [
                {
                    "f_hand_date": bal.get("date", ""),
                    "f_jval": float(bal["balance"]) if bal.get("balance") not in (None, "") else None,
                    "f_now_price": float(bal["nowPrice"]) if bal.get("nowPrice") not in (None, "") else None,
                    "f_tablebase": None,
                }
            ]
        return result if isinstance(result, list) else None

    async def fetch_last_balance(self) -> dict | None:
        """获取最新余额/表具状态（电池、阀门、信号）。"""
        await self._ensure_card_info()
        if not self._card_id:
            return None
        result = await self._post_wx(API_LAST_BALANCE, {"cardId": self._card_id})
        return result if isinstance(result, dict) else None

    async def fetch_fulse_analysis(self, date_type: str) -> list[dict] | None:
        """获取用气分析数据（date_type: '本月' 或 '上月'）。"""
        await self._ensure_card_info()
        if not self._card_id:
            return None
        data = {
            "f_card_id": self._card_id,
            "dateType": date_type,
            "groupname": "day",
        }
        result = await self._post_wx(API_FULSE_ANALYSIS, data)
        return result if isinstance(result, list) else None

    async def fetch_search_sellgas(self) -> list[dict] | None:
        """获取缴费记录。"""
        await self._ensure_card_info()
        if not self._card_id:
            return None
        data = {
            "userId": self._openid,
            "cardId": self._card_id,
        }
        result = await self._post_wx(API_SEARCH_SELLGAS, data)
        return result if isinstance(result, list) else None

    async def fetch_all(self) -> dict:
        """一次性获取所有数据。"""
        await self.authenticate(force=False)
        await self._ensure_card_info()

        balance = await self.fetch_last_balance()
        ranqi = await self.fetch_meter_read()
        if not ranqi and isinstance(balance, dict) and balance.get("resultValue") == 0:
            ranqi = [
                {
                    "f_hand_date": balance.get("date", ""),
                    "f_jval": float(balance["balance"]) if balance.get("balance") not in (None, "") else None,
                    "f_now_price": float(balance["nowPrice"]) if balance.get("nowPrice") not in (None, "") else None,
                    "f_tablebase": None,
                }
            ]
        benyue = await self.fetch_fulse_analysis("本月")
        shangyue = await self.fetch_fulse_analysis("上月")
        jiaofei = await self.fetch_search_sellgas()

        return {
            "ranqi": ranqi,
            "balance": balance,
            "benyue": benyue,
            "shangyue": shangyue,
            "jiaofei": jiaofei,
        }
