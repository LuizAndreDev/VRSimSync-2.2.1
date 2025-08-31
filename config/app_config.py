import os
import logging
import configparser
from pathlib import Path
from logging.handlers import RotatingFileHandler

CONFIG_FILE = Path(os.getenv("CONFIG_FILE", "/app/volumes/config.ini"))
DB_PATH = Path(os.getenv("DB_CONFIG_PATH", "/app/volumes/state.db"))

config = configparser.ConfigParser()
config.read(CONFIG_FILE)

# Tempo entre execuções (em SEGUNDOS)
MONITOR_INTERVAL        = int(config.get("monitoring", "MONITOR_INTERVAL", fallback=600))
MONITOR_POINTS_INTERVAL = int(config.get("monitoring", "MONITOR_POINTS_INTERVAL", fallback=120))
RETRY_INTERVAL          = int(config.get("monitoring", "RETRY_INTERVAL", fallback=600))

API_ENDPOINT = os.getenv("API_ENDPOINT", "https://api.mobilesim.com.br")
API_ENDPOINT_LOCAL = "http://192.168.0.122:5000"

LOG_DIR = Path(os.getenv("LOG_DIR", "/app/volumes/logs"))
LOG_FILE = LOG_DIR / os.getenv("LOG_FILE", "monitoring.log")

LOG_DIR.mkdir(parents=True, exist_ok=True)

LOG_LEVEL = logging.INFO

logger = logging.getLogger("MonitoringSystem")
logger.setLevel(LOG_LEVEL)

formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

file_handler = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3)
file_handler.setFormatter(formatter)

if not logger.handlers:
    logger.addHandler(file_handler)
