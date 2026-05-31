"""Home Assistant REST API integratsiyasi.

Ovozli buyruqlar → HA entities → real qurilmalar
"Chiroqni yoq" → light.turn_on → Zigbee/WiFi lamp ON

Config (config.yaml):
  home_assistant:
    url: http://homeassistant.local:8123
    token: "your_long_lived_token"
    entities:
      chiroq: light.living_room
      konditsioner: climate.bedroom
"""

import asyncio
from typing import Optional
import structlog

logger = structlog.get_logger()

try:
    import httpx
    _HTTPX_OK = True
except ImportError:
    _HTTPX_OK = False


# O'zbek buyruq → HA service map
_COMMAND_MAP = {
    # Yoqish
    "yoq":    "turn_on",
    "yoqil":  "turn_on",
    "ishga":  "turn_on",
    "ochiq":  "turn_on",
    # O'chirish
    "o'chir": "turn_off",
    "ochir":  "turn_off",
    "yopiq":  "turn_off",
    "band":   "turn_off",
}

# Entity domain → HA domain
_DOMAIN_MAP = {
    "light":   "light",
    "switch":  "switch",
    "climate": "climate",
    "fan":     "fan",
    "cover":   "cover",
    "media":   "media_player",
    "scene":   "scene",
    "script":  "script",
    "automation": "automation",
    "input_boolean": "input_boolean",
}


class HomeAssistant:
    """Home Assistant REST API client."""

    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        self._entities: dict = {}

    # ------------------------------------------------------------------ #

    async def call_service(self, domain: str, service: str, entity_id: str,
                           extra: dict = None) -> bool:
        """HA service chaqirish."""
        if not _HTTPX_OK:
            logger.error("httpx_not_available")
            return False
        payload = {"entity_id": entity_id}
        if extra:
            payload.update(extra)
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(
                    f"{self.url}/api/services/{domain}/{service}",
                    headers=self.headers, json=payload,
                )
                ok = r.status_code in (200, 201)
                logger.info("ha_service_called", domain=domain, service=service,
                            entity=entity_id, ok=ok)
                return ok
        except Exception as e:
            logger.error("ha_call_failed", error=str(e))
            return False

    async def get_state(self, entity_id: str) -> Optional[dict]:
        """Entity holatini olish."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(
                    f"{self.url}/api/states/{entity_id}",
                    headers=self.headers,
                )
                if r.status_code == 200:
                    return r.json()
        except Exception as e:
            logger.error("ha_state_failed", error=str(e))
        return None

    async def get_all_states(self) -> list:
        """Barcha entities olish."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"{self.url}/api/states", headers=self.headers)
                if r.status_code == 200:
                    return r.json()
        except Exception as e:
            logger.error("ha_states_failed", error=str(e))
        return []

    async def is_online(self) -> bool:
        """HA serverga ulanish tekshirish."""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.url}/api/", headers=self.headers)
                return r.status_code == 200
        except Exception:
            return False


# Global instance
_ha_instance: Optional[HomeAssistant] = None


def get_ha() -> Optional[HomeAssistant]:
    """Config dan HA instanceni olish (singleton)."""
    global _ha_instance
    if _ha_instance is not None:
        return _ha_instance

    try:
        from alisa.core.config import get_config
        cfg = get_config().get("home_assistant", {})
        url = cfg.get("url", "")
        token = cfg.get("token", "")
        if url and token:
            _ha_instance = HomeAssistant(url, token)
            logger.info("ha_initialized", url=url)
    except Exception as e:
        logger.error("ha_init_failed", error=str(e))
    return _ha_instance


async def handle_ha_command(text: str) -> Optional[str]:
    """Matndan HA buyrug'ini aniqlash va bajarish.

    Returns: javob matni yoki None (HA buyrug'i emas)
    """
    ha = get_ha()
    if not ha:
        return None

    try:
        from alisa.core.config import get_config
        cfg = get_config().get("home_assistant", {})
        entities = cfg.get("entities", {})  # {"chiroq": "light.living_room", ...}
    except Exception:
        entities = {}

    t = text.lower()

    # Buyruqni aniqlash
    service = None
    for uz_word, ha_service in _COMMAND_MAP.items():
        if uz_word in t:
            service = ha_service
            break
    if not service:
        return None

    # Qurilmani aniqlash
    entity_id = None
    device_name = None
    for name, eid in entities.items():
        if name.lower() in t:
            entity_id = eid
            device_name = name
            break

    if not entity_id:
        return None

    # Domain aniqlash
    domain = entity_id.split(".")[0] if "." in entity_id else "switch"

    ok = await ha.call_service(domain, service, entity_id)
    if ok:
        action = "yoqildi" if service == "turn_on" else "o'chirildi"
        return f"{device_name.capitalize()} {action}."
    return f"Kechirasiz, {device_name} bilan bog'lanishda xato."


async def get_ha_state_text(entity_name: str) -> Optional[str]:
    """Entity holatini o'zbek tilida qaytarish."""
    ha = get_ha()
    if not ha:
        return None
    try:
        from alisa.core.config import get_config
        cfg = get_config().get("home_assistant", {})
        entities = cfg.get("entities", {})
        entity_id = entities.get(entity_name.lower())
        if not entity_id:
            return None
        state = await ha.get_state(entity_id)
        if state:
            s = state.get("state", "unknown")
            attrs = state.get("attributes", {})
            name = attrs.get("friendly_name", entity_name)
            state_uz = {"on": "yoqilgan", "off": "o'chirilgan",
                        "home": "uyda", "away": "tashqarida",
                        "unavailable": "mavjud emas"}.get(s, s)
            return f"{name}: {state_uz}."
    except Exception as e:
        logger.error("ha_state_text_error", error=str(e))
    return None
