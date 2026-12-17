from datetime import datetime, timedelta, timezone
import json
import os
import urllib.request
import tinytuya

API_KEY = os.environ["TUYA_ACCESS_ID"]
API_SECRET = os.environ["TUYA_ACCESS_SECRET"]
DEVICE_ID = os.environ["TUYA_DEVICE_ID"]
POWER_DEVICE_ID = os.environ.get("TUYA_POWER_ID") or DEVICE_ID

cloud = tinytuya.Cloud(apiRegion="eu", apiKey=API_KEY, apiSecret=API_SECRET)

# 1. Проверяем статус online устройства в глобальном облаке Tuya
power_ok = True
try:
  devices = cloud.getdevices()
  for dev in devices:
    if dev.get("id") == POWER_DEVICE_ID:
      power_ok = bool(dev.get("online", True))
      break
except Exception:
  power_ok = True

# 2. Забираем температуру, влажность и заряд батареи с датчика
res = cloud.getstatus(DEVICE_ID)
if not res.get("success"):
  raise RuntimeError(f"Ошибка Tuya API: {res}")

metrics = {item["code"]: item["value"] for item in res.get("result", [])}
temp = round(metrics.get("va_temperature", 0) / 10.0, 1)
hum = metrics.get("va_humidity", 0)
bat = metrics.get("battery_percentage", 0)

# 3. Забираем текущее давление (мм рт. ст.) для вашей точки
press_mm = None
try:
  om_host = "api" + "." + "open-meteo.com"
  om_url = (
      f"https://{om_host}/v1/forecast?latitude=55.145692&longitude=38.504903"
      "&current=surface_pressure&timezone=Europe%2FMoscow"
  )
  with urllib.request.urlopen(om_url, timeout=8) as r:
    om_data = json.loads(r.read().decode("utf-8"))
    sp = om_data.get("current", {}).get("surface_pressure")
    if sp:
      press_mm = round(sp * 0.750062)
except Exception:
  press_mm = None

msk_tz = timezone(timedelta(hours=3))
now_dt = datetime.now(msk_tz)
now_str = now_dt.strftime("%Y-%m-%d %H:%M")

data_file = "data.json"
if os.path.exists(data_file):
  with open(data_file, "r", encoding="utf-8") as f:
    try:
      history = json.load(f)
    except json.JSONDecodeError:
      history = []
else:
  history = []

# 4. Одноразовая подгрузка архива за 365 дней, если история ещё короткая (< 1000 записей)
backfilled = False
if len(history) < 1000:
  try:
    first_t = history[0]["t"][:10] if history else now_dt.strftime("%Y-%m-%d")
    end_dt = datetime.strptime(first_t, "%Y-%m-%d") - timedelta(days=1)
    start_dt = end_dt - timedelta(days=365)
    arch_host = "archive-api" + "." + "open-meteo.com"
    arch_url = (
        f"https://{arch_host}/v1/archive?latitude=55.145692&longitude=38.504903"
        f"&start_date={start_dt.strftime('%Y-%m-%d')}&end_date={end_dt.strftime('%Y-%m-%d')}"
        "&hourly=temperature_2m,relative_humidity_2m,surface_pressure&timezone=Europe%2FMoscow"
    )
    with urllib.request.urlopen(arch_url, timeout=15) as r:
      arch = json.loads(r.read().decode("utf-8")).get("hourly", {})
      times = arch.get("time", [])
      temps = arch.get("temperature_2m", [])
      hums = arch.get("relative_humidity_2m", [])
      presss = arch.get("surface_pressure", [])
      backfill = []
      for i in range(len(times)):
        if temps[i] is not None and hums[i] is not None:
          p_val = (
              round(presss[i] * 0.750062)
              if (i < len(presss) and presss[i])
              else None
          )
          rec = {
              "t": times[i].replace("T", " "),
              "temp": round(temps[i], 1),
              "hum": round(hums[i]),
              "bat": bat,
              "power": True,
          }
          if p_val:
            rec["press"] = p_val
          backfill.append(rec)
      history = backfill + history
      backfilled = True
      print(f"Подгружен архив за год: {len(backfill)} записей")
  except Exception as e:
    print(f"Архив не загружен: {e}")

# 5. Запись свежего замера (и обязательное сохранение при подгрузке архива)
last_power = history[-1].get("power", True) if history else True
last_time = history[-1].get("t", "") if history else ""
is_half_hour = (now_dt.minute < 5) or (30 <= now_dt.minute < 35)

if (
    backfilled
    or (power_ok != last_power)
    or is_half_hour
    or (last_time[:13] != now_str[:13])
):
  new_rec = {
      "t": now_str,
      "temp": temp,
      "hum": hum,
      "bat": bat,
      "power": power_ok,
  }
  if press_mm:
    new_rec["press"] = press_mm
  history.append(new_rec)
  history = history[-100000:]
  with open(data_file, "w", encoding="utf-8") as f:
    json.dump(history, f, ensure_ascii=False, indent=2)

print(
    f"Проверка: {now_str} | {temp}°C | {hum}% | Давление: {press_mm} мм |"
    f" Сеть 220В: {power_ok}"
)
