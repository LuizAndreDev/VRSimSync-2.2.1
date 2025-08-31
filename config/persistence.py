import json
import sqlite3
import threading
from config.db_config import get_connection, release_connection
from config.app_config import DB_PATH, logger

_sqlite_lock = threading.Lock()


def init_persistence():
    """Inicializa o banco de dados SQLite para persistência."""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS state (
                        id INTEGER PRIMARY KEY,
                        monitor_name TEXT NOT NULL UNIQUE,
                        last_run TIMESTAMP
                    )
                    """
                )
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS retry_queue (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        monitor_name TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        cnpj TEXT NOT NULL,
                        token TEXT NOT NULL,
                        last_attempt TIMESTAMP
                    )
                    """
                )
                
                try:
                    cursor.execute(
                        """
                            ALTER TABLE 
                                retry_queue
                            ADD COLUMN 
                                method TEXT DEFAULT 'POST';
                        """
                    )

                except sqlite3.OperationalError as e:
                    pass

                except Exception:
                    pass


                try:
                    cursor.execute(
                        """
                            UPDATE
                                retry_queue
                            SET
                                method = 'POST';
                        """
                    )
                
                except Exception as e:
                    raise Exception("Não foi possivel atualizar o database!")

                try:
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS running_monitors (
                            monitor_name TEXT NOT NULL,
                            created_at TIMESTAMP
                        )
                        """
                    )
                
                except Exception as e:
                    raise Exception("Não foi possivel atualizar o database!")

                conn.commit()
                logger.info("Banco de dados SQLite inicializado com sucesso.")
                
    except sqlite3.Error as e:
        logger.critical(
            f"Erro ao inicializar o banco de dados SQLite: {e}", exc_info=True
        )

    except Exception as e:
        logger.critical(
            f"Erro inesperado ao inicializar persistência: {e}", exc_info=True
        )


def get_last_run(monitor_name):
    """Recupera o último horário de execução do monitor."""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT last_run FROM state WHERE monitor_name = ?", (monitor_name,)
                )
                result = cursor.fetchone()
                return result[0] if result else None
    except Exception as e:
        logger.error(f"Erro ao buscar o último horário de execução: {e}")
        return None


def update_last_run(monitor_name):
    """Atualiza o último horário de execução do monitor."""

    now_timestamp = None
    conn_pg = None
    try:
        conn_pg = get_connection()
        with conn_pg.cursor() as cursor:
            cursor.execute("SELECT NOW()")
            now_timestamp = cursor.fetchone()[0]
    except Exception as e:
        logger.info(f"Erro ao obter timestamp do PostgreSQL: {e}")
    finally:
        release_connection(conn_pg)

    if not now_timestamp:
        return

    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE state
                    SET last_run = ?
                    WHERE monitor_name = ?
                    """,
                    (now_timestamp, monitor_name),
                )

                if cursor.rowcount == 0:
                    cursor.execute(
                        """
                        INSERT INTO state (monitor_name, last_run)
                        VALUES (?, ?)
                        """,
                        (monitor_name, now_timestamp),
                    )

                conn.commit()
                logger.info(
                    f"Última execução de {monitor_name} atualizada para {now_timestamp}"
                )
    except Exception as e:
        logger.info(
            f"Erro ao atualizar o último horário de execução para {monitor_name}: {e}"
        )

def add_to_retry_queue(monitor_name, payload, cnpj, token, method = "POST"):
    """Adiciona um item à fila de retries."""
    cnpj = str(cnpj)
    token = str(token) if token is not None else ""
    
    try:
        sku_key = "main_sku" if monitor_name == "offers_monitor" else "sku"

        if sku_key not in payload:
            logger.error(f"Erro: Payload recebido sem {sku_key}. Dados: {payload}")
            return

        sku_value = payload[sku_key]

        logger.info(
            f"[add_to_retry_queue] prestes a salvar retry "
            f"monitor={monitor_name!r} sku={sku_value!r} "
            f"cnpj={cnpj!r} token={token!r}"
        )
    
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""
                    SELECT id FROM retry_queue
                    WHERE monitor_name = ? AND json_extract(payload, '$.{sku_key}') = ?
                    """,
                    (monitor_name, sku_value),
                )
                existing = cursor.fetchone()

                if existing:
                    retry_id = existing[0]
                    cursor.execute(
                        """
                        UPDATE retry_queue
                        SET payload = ?, cnpj = ?, token = ?, last_attempt = datetime('now')
                        WHERE id = ?
                        """,
                        (json.dumps(payload), cnpj, token, retry_id),
                    )
                    logger.info(
                        f"Retry atualizado (ID: {retry_id}) para {sku_key} {sku_value}."
                    )
                else:
                    cursor.execute(
                        """
                        INSERT INTO retry_queue (monitor_name, payload, token, cnpj, last_attempt, method)
                        VALUES (?, ?, ?, ?, datetime('now'), ?)
                        """,
                        (monitor_name, json.dumps(payload), token, cnpj, method),
                    )
                    logger.info(f"Novo retry adicionado para {sku_key} {sku_value}.")

                conn.commit()
    except Exception as e:
        logger.critical(f"Erro inesperado ao salvar retry: {e}", exc_info=True)

def insert_running_monitor(monitor_name):
    """Insere um monitor em execução na tabela de running_monitors."""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO running_monitors (monitor_name, created_at)
                    VALUES (?, datetime('now'))
                    """,
                    (monitor_name,),
                )
                conn.commit()
                logger.info(f"Monitor {monitor_name} adicionado à lista de execução.")
    except Exception as e:
        logger.error(f"Erro ao inserir monitor em execução: {e}", exc_info=True)

def delete_running_monitor(monitor_name):
    """Remove um monitor da tabela de running_monitors."""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    DELETE FROM running_monitors
                    WHERE monitor_name = ?
                    """,
                    (monitor_name,),
                )
                conn.commit()
                logger.info(f"Monitor {monitor_name} removido da lista de execução.")

    except Exception as e:
        logger.error(f"Erro ao remover monitor em execução: {e}", exc_info=True)

def delete_retry_by_monitor(monitor_name):
    """Limpa todos os registros de um monitor na fila de Retry"""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    DELETE FROM retry_queue
                    WHERE monitor_name = ?
                    """,
                    (monitor_name,),
                )
                conn.commit()
                logger.info(f"Fila de Retry do Monitor: {monitor_name}, removida da lista de execução.")

    except Exception as e:
        logger.error(f"Erro ao remover monitor em execução (Fila Retry): {e}", exc_info=True)

def check_running_monitor(monitor_name):
    """Verifica se um monitor está em execução."""
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) AS qtd FROM running_monitors WHERE monitor_name = ?",
                    (monitor_name,),
                )
                result = cursor.fetchone()

                return True if result is not None and result[0] > 0 else False

    except Exception as e:
        logger.error(f"Erro ao verificar monitor em execução: {e}")
        return False

def custom_check_retry_points_queue(monitor_name, cnpj, keys_validator: dict, is_payload_list: bool = False):
    """ 
        Verifica se foi encontrado algum registro se baseando no Dicionario de keys_validator (Pontos)
        True:  Existe (Não pode seguir)
        False: Não Existe (Pode seguir)
    """
    try:
        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                existing = False
                cursor = conn.cursor()

                if keys_validator:
                    # Parametros do Where
                    where_keys_to_validade = ["monitor_name = ?", "cnpj = ?", "last_attempt >= datetime('now', '-2 hours')"]
                    # Valores para os Parametros do Where
                    params_where_clausules = [monitor_name, cnpj]

                    # Adicionando os valores para a Query (Where) se tornar dinâmica
                    for key, value in keys_validator.items():
                        if is_payload_list:
                            where_keys_to_validade.append(f"json_extract(payload, '$[0].{key}') = ?")  # Pega a primeira ocorrencia do retorno
                        else:
                            where_keys_to_validade.append(f"json_extract(payload, '$.{key}') = ?")

                        params_where_clausules.append(value)
                    
                    # Montando a estrutura da Query                    
                    query_builded = f"""
                        SELECT 
                            id 
                        FROM 
                            retry_queue
                        WHERE 
                            {
                                ' AND '.join(where_keys_to_validade)
                            }
                    """

                    cursor.execute(query_builded, params_where_clausules)
                    existing = cursor.fetchone()

                if existing:
                    return True
                
                else:
                    return False

    except Exception as e:
        logger.warning(f"Erro inesperado ao consultar retry: {e} #2", exc_info=True)
        return False

def custom_add_to_retry_queue(monitor_name, payload, cnpj, token, keys_validator = False, method = "POST"):
    """ 
        Adiciona um item à fila de retries. 

        Diferente da função anterior, o 'key_validator' não necessáriamente será sempre um SKU.
        O mesmo pode ser qualquer campo identificavel para evitar a duplicidade do registro em fila.
    """
    try:
        if keys_validator:
            for key, value in keys_validator.items():
                if key not in payload:
                    logger.error(f"Erro: Payload recebido sem {key}. Dados: {payload}")
                    return

        with _sqlite_lock:
            with sqlite3.connect(DB_PATH) as conn:
                existing = False
                cursor = conn.cursor()

                if keys_validator:
                    # Parametros do Where
                    where_keys_to_validade = ["monitor_name = ?"]
                    # Valores para os Parametros do Where
                    params_where_clausules = [monitor_name]

                    # Adicionando os valores para a Query (Where) se tornar dinâmica
                    for key, value in keys_validator.items():
                        where_keys_to_validade.append(f"json_extract(payload, '$.{key}') = ?")
                        params_where_clausules.append(value)
                    
                    # Montando a estrutura da Query                    
                    query_builded = f"""
                        SELECT 
                            id 
                        FROM 
                            retry_queue
                        WHERE 
                            {
                                ' AND '.join(where_keys_to_validade)
                            }
                    """
                    cursor.execute(query_builded, params_where_clausules)
                    existing = cursor.fetchone()

                if existing:
                    retry_id = existing[0]
                    cursor.execute(
                        """
                            UPDATE 
                                retry_queue
                            SET 
                                payload = ?, 
                                cnpj = ?, 
                                token = ?, 
                                last_attempt = datetime('now')
                            WHERE
                                id = ?
                        """,
                        (
                            json.dumps(payload), 
                            cnpj, 
                            token, 
                            retry_id
                        ),
                    )
                    
                    logger.info(f"Retry atualizado (ID: {retry_id}).")
                
                else:
                    cursor.execute(
                        """
                            INSERT INTO 
                                retry_queue 
                            (
                                monitor_name, 
                                payload, 
                                token, 
                                cnpj, 
                                last_attempt, 
                                method
                            )
                            VALUES 
                            (
                                ?, 
                                ?, 
                                ?, 
                                ?, 
                                datetime('now'), 
                                ?
                            )
                        """,
                        (
                            monitor_name, 
                            json.dumps(payload), 
                            token, 
                            cnpj, 
                            method
                        ),
                    )
                    
                    logger.info(f"Novo retry adicionado para {monitor_name}.")

                conn.commit()

    except Exception as e:
        logger.critical(f"Erro inesperado ao salvar retry: {e} #2", exc_info=True)
