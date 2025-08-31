import os
import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from config.app_config import logger
from config.pontos_migration import pontos_migrations_query
from contextlib import contextmanager

CONFIG_PATH = os.getenv("VR_CONFIG_PATH", "/app/vr.properties")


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


props = load_properties(CONFIG_PATH)

DB_CONFIG = {
    "dbname": props.get("database.nome"),
    "user": props.get("database.usuario"),
    "password": props.get("database.senha"),
    "host": props.get("database.ip"),
    "port": props.get("database.porta"),
}

connection_pool = ThreadedConnectionPool(minconn=1, maxconn=10, **DB_CONFIG)

@contextmanager
def pooled_connection():
    """Obtem as conexoes para o uso com o With (faz a conexao e libera ao final do With)"""
    conn = None
    try:
        conn = connection_pool.getconn()
        yield conn

    except Exception as e:
        logger.error(f"Erro ao obter conexão do pool: {e}", exc_info=True)
        raise

    finally:
        if conn:
            connection_pool.putconn(conn)

def get_connection():
    """Retorna uma conexão com o banco de dados."""
    try:
        conn = connection_pool.getconn()
        return conn
    except Exception as e:
        logger.error(f"Erro ao obter conexão do pool: {e}", exc_info=True)
        raise


def release_connection(conn):
    if conn:
        try:
            connection_pool.putconn(conn)
        except Exception as e:
            logger.error(f"Erro ao liberar conexão para o pool: {e}", exc_info=True)


def create_indexes():
    """Cria índices no banco de dados PostgreSQL caso ainda não existam."""
    index_queries = [
        """
        CREATE INDEX IF NOT EXISTS idx_logpreco_id_produto_id_loja_datahora 
        ON logpreco (id_produto, id_loja, datahora DESC);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_logpreco_datahora_imediato_observacao 
        ON logpreco (datahora, imediato, observacao);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_administracaoprecolojavirtual_id_produto_id_loja 
        ON administracaoprecolojavirtual (id_produto, id_loja);
        """,
    ]

    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cursor:
            for query in index_queries:
                cursor.execute(query)
                logger.info(f"Índice criado/verificado: {query.split('ON')[1].strip()}")
        conn.commit()
        logger.info("Verificação/criação de índices concluída.")
    except Exception as e:
        logger.error(f"Erro ao criar índices no banco de dados: {e}", exc_info=True)
    finally:
        release_connection(conn)


def create_triggers():
    """Cria tabela de log e triggers para insert em produtocomplemento e update em produto."""
    trigger_queries = [
        # Tabela de log
        """
        CREATE TABLE IF NOT EXISTS produtoenviaconnect (
            id SERIAL PRIMARY KEY,
            id_produto INTEGER NOT NULL,
            id_loja INTEGER,
            transaction_type VARCHAR(10) NOT NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now()
        );
        """,
        # Função de insert
        """
        CREATE OR REPLACE FUNCTION trg_produtocomplemento_after_insert()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO produtoenviaconnect(id_produto, id_loja, transaction_type)
            VALUES (NEW.id_produto, NEW.id_loja, 'insert');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        # Trigger de insert
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'produtocomplemento_after_insert'
            ) THEN
                CREATE TRIGGER produtocomplemento_after_insert
                AFTER INSERT ON produtocomplemento
                FOR EACH ROW
                EXECUTE FUNCTION trg_produtocomplemento_after_insert();
            END IF;
        END;
        $$;
        """,
        # Função de update
        """
        CREATE OR REPLACE FUNCTION trg_produto_after_update()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO produtoenviaconnect(id_produto, transaction_type)
            VALUES (NEW.id, 'update');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        # Trigger de update
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'produto_after_update'
            ) THEN
                CREATE TRIGGER produto_after_update
                AFTER UPDATE ON produto
                FOR EACH ROW
                EXECUTE FUNCTION trg_produto_after_update();
            END IF;
        END;
        $$;
        """
    ]

    # Adicionando Migrations Pontos
    for migration in pontos_migrations_query():
        trigger_queries.append(migration)

    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cursor:
            for query in trigger_queries:
                cursor.execute(query)
                # Logging simplificado da execução
                logger.info("Trigger/tabela executada.")
        conn.commit()
        logger.info("Verificação/criação de triggers concluída.")
    except Exception as e:
        logger.error(f"Erro ao criar/verificar triggers: {e}", exc_info=True)
    finally:
        release_connection(conn)
