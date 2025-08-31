import json
import sqlite3
from config.db_config import get_connection, release_connection
from utils.api_handler import (
    create_product_in_api,
    send_price_to_api,
    send_offers_to_api,
    send_product_to_api
)
from utils.api_points_handler import (
    post_product_points_to_api,
    post_individual_product_points_to_api,
    delete_individual_product_points_to_api,
    post_points_to_queue
)
from config.app_config import DB_PATH, logger


class RetryProcessor:
    def __init__(self):
        self.db_path = DB_PATH

    def _get_store_id_from_cnpj(self, cnpj: str) -> int | None:
        """
        Dado um CNPJ, retorna o ID da loja correspondente, consultando as tabelas 'loja' e 'fornecedor'.
        Retorna None se não encontrar.
        """
        query = """
            SELECT l.id
              FROM loja l
              JOIN fornecedor f ON l.id_fornecedor = f.id
             WHERE f.cnpj = %s
             LIMIT 1
        """
        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (cnpj,))
                row = cursor.fetchone()
                return row[0] if row else None
        except Exception as e:
            logger.error(
                f"[RetryProcessor] Erro ao buscar store_id para CNPJ {cnpj}: {e}",
                exc_info=True,
            )
            return None
        finally:
            if conn:
                release_connection(conn)

    def process_retries(self):
        """Tenta reenviar todas as falhas da fila de retries."""

        def is_zero_price(raw):
            """
            Retorna True se raw for um preço equivalente a zero:
            0, 0.0, "0", "0.0", " 0.00 ", etc.
            """
            try:
                # converte para string, tira espaços e faz float
                return float(str(raw).strip()) == 0.0
            except (TypeError, ValueError):
                return False

        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, monitor_name, payload, token, cnpj, method FROM retry_queue"
                )
                retries = cursor.fetchall()

                if not retries:
                    logger.info("[RetryProcessor] Nenhum item na fila de retries.")
                    return

                logger.info(
                    f"[RetryProcessor] {len(retries)} itens encontrados na fila de retries."
                )

                for retry in retries:
                    retry_id, monitor_name, retry_data, token, cnpj, method = retry

                    if not token or str(token).strip():
                        logger.warning(
                            f"[{monitor_name}] Token vazio no retry {retry_id}, removendo da fila."
                        )
                        cursor.execute(
                            "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                        )
                        conn.commit()
                        continue
                    

                    try:
                        data = json.loads(retry_data)
                        if monitor_name in (
                            "products_monitor",
                            "products_monitor_ondemand",
                        ):
                            items = data if isinstance(data, list) else [data]
                            if all(not item.get("barcode") for item in items):
                                logger.warning(
                                    f"[{monitor_name}] Payload sem barcode, removendo retry {retry_id}: {items}"
                                )
                                cursor.execute(
                                    "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                                )
                                conn.commit()
                                continue

                            if all(not item.get("catname") for item in items):
                                logger.warning(
                                    f"[{monitor_name}] Payload sem catname, removendo retry {retry_id}: {items}"
                                )
                                cursor.execute(
                                    "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                                )
                                conn.commit()
                                continue

                            if all(not item.get("subcatname") for item in items):
                                logger.warning(
                                    f"[{monitor_name}] Payload sem subcatname, removendo retry {retry_id}: {items}"
                                )
                                cursor.execute(
                                    "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                                )
                                conn.commit()
                                continue

                            if all(is_zero_price(item.get("price")) for item in items):
                                logger.warning(
                                    f"[{monitor_name}] Payload com price=0, removendo retry {retry_id}: {items}"
                                )
                                cursor.execute(
                                    "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                                )
                                conn.commit()
                                continue

                        status = None

                        if monitor_name == "price_monitor":
                            status = send_price_to_api(data, token, cnpj)

                        elif monitor_name == "offers_monitor":
                            success, _ = send_offers_to_api([data], token, cnpj)
                            status = success

                        elif monitor_name in (
                            "products_monitor",
                            "products_monitor_ondemand",
                        ):
                            store_id = self._get_store_id_from_cnpj(cnpj)
                            if store_id is None:
                                status = "STORE_ID_NAO_ENCONTRADO"
                            else:
                                payload = data if isinstance(data, list) else [data]
                                status = send_product_to_api(payload, token, cnpj)

                                if status == "PRODUCT_NOT_FOUND":
                                    created_success, _ = create_product_in_api(
                                        payload, token, cnpj
                                    )
                                    status = created_success

                        elif monitor_name == "points_products_monitor":
                            if method == "POST":
                                result = post_individual_product_points_to_api(data, token, cnpj)
                            
                            elif method == "DELETE":
                                result = delete_individual_product_points_to_api(data, token, cnpj)

                        elif monitor_name == "points_monitor_ondemand":
                            result = post_points_to_queue(data, token, cnpj, "no iterr")

                        elif monitor_name == "points_monitor":
                            result = post_points_to_queue(data, token, cnpj, "no iterr")

                        elif monitor_name == "points_products_monitor":
                            if method == "POST":
                                result = post_individual_product_points_to_api(data, token, cnpj)
                            
                            elif method == "DELETE":
                                result = delete_individual_product_points_to_api(data, token, cnpj)

                        elif monitor_name == "points_monitor_ondemand":
                            result = post_points_to_queue(data, token, cnpj, "no iterr")

                        elif monitor_name == "points_monitor":
                            result = post_points_to_queue(data, token, cnpj, "no iterr")

                        else:
                            status = "MONITOR_DESCONHECIDO"

                        if status is True:
                            cursor.execute(
                                "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                            )
                            conn.commit()
                            logger.info(
                                f"[{monitor_name}] Retry enviado com sucesso: {data}"
                            )

                        elif status in (
                            "PRODUCT_NOT_FOUND",
                            "UNCONTRACTED_MODULE",
                            "PRICE_ZERO_IGNORED",
                            "STORE_ID_NAO_ENCONTRADO",
                        ):
                            logger.info(f"[{monitor_name}] Retry enviado com sucesso")
                        
                        elif status in ("PRODUCT_NOT_FOUND", "UNCONTRACTED_MODULE"):
                            cursor.execute(
                                "DELETE FROM retry_queue WHERE id = ?", (retry_id,)
                            )
                            conn.commit()
                            logger.info(
                                f"[{monitor_name}] Retry removido (status: {status}): {data}"
                            )

                        elif status == "MONITOR_DESCONHECIDO":
                            logger.warning(
                                f"[{monitor_name}] Retry ignorado (monitor desconhecido): {data}"
                            )

                        elif status == "EXCEPTION":
                            if type(data) in [dict, list] and len(data) > 10:
                                logger.warning(f"[{monitor_name}] Erro ao processar retry (exception capturada).")
                            else:
                                logger.warning(f"[{monitor_name}] Erro ao processar retry (exception capturada): {data}")
                        
                        else:
                            if type(data) in [dict, list] and len(data) > 10:
                                logger.warning(f"[{monitor_name}] Erro ao processar retry (exception capturada).")
                            else:
                                logger.warning(f"[{monitor_name}] Falha ao reprocessar retry: {data} (status={status})")

                    except Exception as e:
                        logger.error(
                            f"[RetryProcessor] Erro ao processar retry {retry_id}: {e}",
                            exc_info=True,
                        )

        except sqlite3.DatabaseError as db_err:
            logger.critical(
                f"[RetryProcessor] Erro no banco de dados ao processar retries: {db_err}",
                exc_info=True,
            )
