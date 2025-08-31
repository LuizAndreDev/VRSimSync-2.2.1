import os
from psycopg2.pool import SimpleConnectionPool

def load_properties(file_path):
    """Carrega propriedades de um arquivo .properties"""

    properties = {}
    try:
        with open(file_path, "r") as file:
            for line in file:
                line = line.strip()
                if not line or line.startswith("[") or "=" not in line:
                    continue

                key, value = line.split("=", 1)
                properties[key.strip()] = value.strip()
    except Exception as e:
        raise RuntimeError(f"Erro ao carregar arquivo de propriedades {file_path}: {e}")

    return properties

class PointsPoolConnection:

    CONFIG_PATH = os.getenv("VR_CONFIG_PATH", "/app/vr.properties")
    props       = load_properties(CONFIG_PATH)
    DB_CONFIG   = {
        "dbname":   props.get("database.nome"),
        "user":     props.get("database.usuario"),
        "password": props.get("database.senha"),
        "host":     props.get("database.ip"),
        "port":     props.get("database.porta")
    }

    def __init__(self, max_conn = 10):
        self.pool = SimpleConnectionPool(
            minconn=1,
            maxconn=max_conn,
            **PointsPoolConnection.DB_CONFIG
        )

    def get_conn(self):
        return self.pool.getconn()

    def put_conn(self, conn):
        self.pool.putconn(conn)

    def close_all(self):
        self.pool.closeall()
    
