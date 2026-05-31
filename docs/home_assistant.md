# Home Assistant integratsiya

## 1. HA Long-Lived Token olish

1. Home Assistant → Profil (pastki chap) → "Long-Lived Access Tokens"
2. "Create Token" → nom bering → tokenni nusxalang

## 2. config.yaml sozlash

```yaml
home_assistant:
  url: 'http://192.168.1.100:8123'   # yoki homeassistant.local:8123
  token: 'eyJ0eXAiOiJKV1Qi...'       # yuqorida olingan token
  entities:
    chiroq: light.living_room          # "chiroqni yoq" → bu entity
    yotoq: light.bedroom
    konditsioner: climate.bedroom_ac
    televizor: media_player.samsung_tv
    fanatik: fan.living_room
```

## 3. Ovozli buyruqlar

```
"Chiroqni yoq"      → light.turn_on
"Chiroqni o'chir"   → light.turn_off
"Konditsionerni yoq" → climate.turn_on
"Televizorni o'chir" → media_player.turn_off
```

## 4. Test

```bash
cd ~/alisa_ai
source .venv/bin/activate
python -c "
import asyncio
from alisa.services.home_assistant import get_ha

async def test():
    ha = get_ha()
    if ha:
        ok = await ha.is_online()
        print('HA ulanish:', ok)
    else:
        print('HA sozlanmagan')

asyncio.run(test())
"
```
