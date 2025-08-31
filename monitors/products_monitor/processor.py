from decimal import Decimal
from config.db_config import get_connection, release_connection
from config.app_config import logger
from config.persistence import add_to_retry_queue
from utils.api_handler import send_product_to_api, create_product_in_api


class ProductsMonitor:
    """
    Monitora eventos de produto na tabela produtoenviaconnect.
    Use process_pending() no scheduler para varredura única periódica.
    """

    def __init__(self):
        self.monitor_name = "products_monitor"

    def process(self):
        """
        Executa uma varredura única na tabela de eventos e processa cada registro.
        Use no scheduler em vez de threading para não bloquear o loop.
        """
        rows = self._fetch_pending()
        for log_id, product_id, store_id, tx_type in rows:
            try:
                if tx_type == "insert":
                    self._handle_insert(log_id, product_id, store_id)
                elif tx_type == "update":
                    self._handle_update(log_id, product_id)
                else:
                    logger.warning(f"Tipo desconhecido: {tx_type}")
                    self._delete_row(log_id)
            except Exception as e:
                logger.error(
                    f"Falha ao processar registro {log_id}: {e}", exc_info=True
                )

    def _fetch_pending(self):
        query = """
            SELECT
               id,
               id_produto,
               id_loja,
               transaction_type
            FROM
                produtoenviaconnect
            ORDER BY
                created_at
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query)
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Erro ao buscar registros pendentes: {e}", exc_info=True)
            return []
        finally:
            release_connection(conn)

    def _handle_insert(self, log_id, product_id, store_id):
        query = """
            SELECT DISTINCT ON (produto.id)
                produto.id AS sku,
                produtoautomacao.codigobarras AS barcode,
                CASE 
                    WHEN produtolojavirtual.descricao IS NOT NULL 
                         AND produtolojavirtual.descricao <> '' 
                         THEN produtolojavirtual.descricao 
                    ELSE produto.descricaocompleta
                END AS name,
                CASE 
                    WHEN produto.id_tipoembalagem = 4 THEN 1 
                    ELSE 0 
                END AS is_kg,
                produtolojavirtualitem.removersemmovimentacao AS is_rsm,
                produto.vendacontrolada AS is_controlled_sale,
                produtolojavirtualitem.somenteestoquepositivo AS is_eep,
                CASE
                    WHEN oferta.id IS NOT NULL AND produtocomplemento.precovendaanterior > 0 THEN produtocomplemento.precovendaanterior
                    ELSE produtocomplemento.precovenda
                END AS price,
                administracaoprecolojavirtual.precolojavirtual AS price_virtualstore,
                produto.mercadologico1 AS catid,
                CASE 
                    WHEN m1.descricaolojavirtual IS NOT NULL 
                         AND m1.descricaolojavirtual <> '' 
                         THEN m1.descricaolojavirtual 
                    ELSE m1.descricao
                END AS catname,
                produto.mercadologico2 AS subcatid,
                CASE 
                    WHEN m2.descricaolojavirtual IS NOT NULL 
                         AND m2.descricaolojavirtual <> '' 
                         THEN m2.descricaolojavirtual 
                    ELSE m2.descricao
                END AS subcatname,
                produtolojavirtualitem.pesoporunidade AS net_weight,
                produtolojavirtualitem.quantidademinimavenda AS minimum_amount,
                produtolojavirtualitem.adicionarde AS fractional_amount,
                produtocomplemento.estoque AS stock,
                produtolojavirtualitem.percentualestoqueseguranca AS safety_stock,
                produtolojavirtualitem.vendalojavirtual AS is_ativo_produto,
                fornecedor.cnpj AS cnpj
            FROM produto
            INNER JOIN produtoautomacao 
                ON produto.id = produtoautomacao.id_produto 
                AND produtoautomacao.codigobarras IS NOT NULL
                AND produtoautomacao.codigobarras <> 0
            LEFT JOIN produtocomplemento 
                ON produto.id = produtocomplemento.id_produto 
                AND produtocomplemento.id_loja = %s
                AND produtocomplemento.precovenda > 0
            LEFT JOIN oferta 
                ON oferta.id_situacaooferta = 1 
                AND oferta.datainicio <= NOW()::date
                AND oferta.datatermino >= NOW()::date
                AND oferta.id_loja = produtocomplemento.id_loja 
                AND oferta.id_produto = produtocomplemento.id_produto
            LEFT JOIN mercadologico m1 
                ON m1.mercadologico1 = produto.mercadologico1 
                AND m1.nivel = 1
            LEFT JOIN mercadologico m2 
                ON m2.mercadologico1 = produto.mercadologico1 
                AND m2.mercadologico2 = produto.mercadologico2 
                AND m2.nivel = 2
            LEFT JOIN administracaoprecolojavirtual 
                ON produto.id = administracaoprecolojavirtual.id_produto 
                AND administracaoprecolojavirtual.id_loja = %s
            LEFT JOIN produtolojavirtual 
                ON produto.id = produtolojavirtual.id_produto
            LEFT JOIN produtolojavirtualitem 
                ON produtolojavirtual.id = produtolojavirtualitem.id_produtolojavirtual 
                AND produtolojavirtualitem.id_loja = %s
            LEFT JOIN loja 
                ON loja.id = %s
            LEFT JOIN fornecedor 
                ON fornecedor.id = loja.id_fornecedor
            WHERE
                produto.id = %s
            ORDER BY produto.id, produtoautomacao.lojavirtual DESC;
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(
                    query, (store_id, store_id, store_id, store_id, product_id)
                )
                row = cursor.fetchone()
            if not row:
                logger.warning(f"Produto {product_id} não encontrado para insert.")
                return
            sku = row[0]

            raw_cnpj = row[19] or ""
            cnpj = str(raw_cnpj).zfill(14)
            logger.info(cnpj)
            token = self._get_store_token(cnpj)
            logger.info(token)

            payload = [{
                "sku": sku,
                "barcode": str(row[1]) if row[1] else "",
                "name": row[2] or "",
                "is_kg": int(row[3]) if row[3] else 0,
                "is_rsm": int(row[4]) if row[4] else 0,
                "is_controlled_sale": int(row[5]) if row[5] else 0,
                "is_eep": int(row[6]) if row[6] else 0,
                "price": float(row[7]) if isinstance(row[7], Decimal) else 0.0,
                "price_virtualstore": (
                    float(row[8]) if isinstance(row[8], Decimal) else 0.0
                ),
                "catid": int(row[9]) if row[9] else 0,
                "catname": row[10] or "",
                "subcatid": int(row[11]) if row[11] else 0,
                "subcatname": row[12] or "",
                "net_weight": float(row[13]) if isinstance(row[13], Decimal) else 0.0,
                "minimum_amount": (
                    float(row[14]) if isinstance(row[14], Decimal) else 0.0
                ),
                "fractional_amount": (
                    float(row[15]) if isinstance(row[15], Decimal) else 0.0
                ),
                "stock": float(row[16]) if isinstance(row[16], Decimal) else 0.0,
                "safety_stock": float(row[17]) if isinstance(row[17], Decimal) else 0.0,
                "is_active": int(row[18]) if row[18] else 0,
                "cnpj": cnpj,
            }]

            logger.info(
                f"[ProductsMonitor] insert preparado"
                f"sku={sku!r}, cnpj={cnpj!r}, token={token!r}"
            )

            result = send_product_to_api(payload, token, cnpj)
            if result is True:
                self._delete_row(log_id)
            elif result == "PRODUCT_NOT_FOUND":
                created = create_product_in_api(payload, token, cnpj)
                logger.info(f"criado: {created}")
                if created:
                    self._delete_row(log_id)
                else:
                    add_to_retry_queue(self.monitor_name, payload[0], cnpj=cnpj, token=token)
            else:
                add_to_retry_queue(self.monitor_name, payload[0], cnpj=cnpj, token=token)
        except Exception as e:
            logger.error(f"Erro ao tratar insert: {e}", exc_info=True)
        finally:
            release_connection(conn)

    def _handle_update(self, log_id, product_id):
        query = """
            SELECT
               p.id AS sku, COALESCE(NULLIF(plv.descricao, ''), p.descricaocompleta) AS name
            FROM
               produto p
            LEFT JOIN
               produtolojavirtual plv ON p.id = plv.id_produto
            WHERE
               p.id = %s
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (product_id,))
                row = cursor.fetchone()
            if not row:
                logger.warning(f"Produto {product_id} não encontrado para update.")
                return
            sku, name = row
            stores = self._get_all_store_cnpjs()
            for store_id, cnpj in stores:
                token = self._get_store_token(cnpj)
                payload = [{"sku": sku, "name": name}]
                logger.info(f"payload: {payload}")
                success = send_product_to_api(payload, token, cnpj)
                if not success:
                    add_to_retry_queue(self.monitor_name, payload[0], cnpj=cnpj, token=token)
            self._delete_row(log_id)
        except Exception as e:
            logger.error(f"Erro ao tratar update: {e}", exc_info=True)
        finally:
            release_connection(conn)

    def _delete_row(self, log_id):
        query = """
        	DELETE FROM
                produtoenviaconnect
            WHERE
                id = %s
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (log_id,))
                conn.commit()
        except Exception as e:
            logger.error(f"Erro ao deletar log {log_id}: {e}", exc_info=True)
        finally:
            release_connection(conn)

    def _get_store_token(self, cnpj: str) -> str:
        query = """
            SELECT
                c.token
            FROM
                connect.configuracao c
            JOIN
                loja l ON c.id_loja = l.id
            JOIN
                fornecedor f ON l.id_fornecedor = f.id
            WHERE
                f.cnpj = %s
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
            logger.error(f"Erro ao buscar token: {e}", exc_info=True)
            return None
        finally:
            release_connection(conn)

    def _get_all_store_cnpjs(self):
        query = """
            SELECT
                l.id,
                f.cnpj
            FROM
                loja l
            JOIN
                fornecedor f ON l.id_fornecedor = f.id
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query)
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Erro ao buscar lojas: {e}", exc_info=True)
            return []
        finally:
            if conn:
                release_connection(conn)
