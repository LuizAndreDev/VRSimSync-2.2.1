from decimal import Decimal
from tqdm import tqdm
import math
from config.app_config import logger
from config.db_config import get_connection, release_connection
from config.persistence import add_to_retry_queue, update_last_run
from utils.api_handler import create_product_in_api, send_product_to_api


class ProductsMonitorOnDemand:
    def __init__(self):
        self.monitor_name = "products_monitor_ondemand"

    def get_token_by_cnpj(self, cnpj: str) -> str:
        """
        Busca o token correspondente ao CNPJ informado no banco.
        """
        query = """
            SELECT c.token 
            FROM connect.configuracao c
            INNER JOIN loja l ON c.id_loja = l.id
            INNER JOIN fornecedor f ON l.id_fornecedor = f.id
            WHERE f.cnpj = %s
            LIMIT 1;
        """
        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (cnpj,))
                result = cursor.fetchone()
                return result[0] if result else ""

        except Exception as e:
            logger.error(f"Erro ao buscar token para CNPJ {cnpj}: {e}")
            return ""

        finally:
            release_connection(conn)

    def fetch_products(self, store_id: int) -> list[dict]:
        """
        Busca os produtos correspondente a uma store especifica.
        """
        query = """
        SELECT
            p.id                                                AS sku,
            sel.barcode,
            sel.name,
            CASE WHEN p.id_tipoembalagem = 4 THEN 1 ELSE 0 END  AS is_kg,
            plvi.removersemmovimentacao                         AS is_rsm,
            p.vendacontrolada                                   AS is_controlled_sale,
            plvi.somenteestoquepositivo                         AS is_eep,
            CASE
                WHEN oferta.id IS NOT NULL AND pc.precovendaanterior > 0 THEN pc.precovendaanterior 
                ELSE pc.precovenda 
            END AS price,
            COALESCE(av.precolojavirtual, 0.0)                  AS price_virtualstore,
            p.mercadologico1                                    AS catid,
            CASE 
                WHEN m1.descricaolojavirtual IS NOT NULL 
                     AND m1.descricaolojavirtual <> '' 
                     THEN m1.descricaolojavirtual 
                ELSE m1.descricao
            END AS catname,
            p.mercadologico2                                    AS subcatid,
            CASE 
                WHEN m2.descricaolojavirtual IS NOT NULL 
                     AND m2.descricaolojavirtual <> '' 
                     THEN m2.descricaolojavirtual 
                ELSE m2.descricao
            END AS subcatname,
            plvi.pesoporunidade                                 AS net_weight,
            plvi.quantidademinimavenda                          AS minimum_amount,
            plvi.adicionarde                                    AS fractional_amount,
            pc.estoque                                          AS stock,
            plvi.percentualestoqueseguranca                     AS safety_stock,
            plvi.vendalojavirtual                               AS is_ativo_produto,
            f.cnpj
        FROM produto p
        INNER JOIN produtocomplemento pc
            ON pc.id_produto = p.id
            AND pc.id_loja = %s
            AND pc.id_situacaocadastro = 1
            AND pc.precovenda > 0
        LEFT JOIN oferta 
            ON oferta.id_situacaooferta = 1 
            AND oferta.datainicio <= NOW()::date
            AND oferta.datatermino >= NOW()::date
            AND oferta.id_loja = pc.id_loja 
            AND oferta.id_produto = pc.id_produto
        LEFT JOIN produtolojavirtual plv
            ON plv.id_produto = p.id
        LEFT JOIN produtolojavirtualitem plvi
            ON plvi.id_produtolojavirtual = plv.id
            AND plvi.id_loja = %s
        JOIN LATERAL (
            SELECT
                pa.codigobarras AS barcode,
                CASE
                    WHEN plv.descricao IS NOT NULL AND plv.descricao <> ''
                        THEN plv.descricao
                    ELSE p.descricaocompleta
                END AS name
            FROM produtoautomacao pa
            WHERE pa.id_produto = p.id
                AND pa.codigobarras IS NOT NULL
            ORDER BY pa.lojavirtual DESC
            LIMIT 1
        ) sel ON TRUE
        LEFT JOIN administracaoprecolojavirtual av
            ON av.id_produto = p.id
            AND av.id_loja = %s
        LEFT JOIN mercadologico m1
            ON m1.mercadologico1 = p.mercadologico1
            AND m1.nivel = 1
        LEFT JOIN mercadologico m2
            ON m2.mercadologico1 = p.mercadologico1
            AND m2.mercadologico2 = p.mercadologico2
            AND m2.nivel = 2
        LEFT JOIN loja l
            ON l.id = %s
        LEFT JOIN fornecedor f
            ON f.id = l.id_fornecedor
        WHERE
            p.id IS NOT NULL
            AND COALESCE(sel.name, '') <> ''
            AND sel.barcode IS NOT NULL
            AND COALESCE(
                NULLIF(plv.descricao, ''),
                NULLIF(p.descricaocompleta, '')
            ) IS NOT NULL
        ORDER BY
            p.id;
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(
                    query,
                    (
                        store_id,
                        store_id,
                        store_id,
                        store_id,
                    ),
                )
                produtos = cursor.fetchall()

            return produtos

        except Exception as e:
            logger.error(f"Erro ao buscar produtos no DB (store {store_id}): {e}")
            return []
        finally:
            if conn:
                release_connection(conn)

    def chunk_products(self, products: list, batch_size: int):
        """
        Gera fatias da lista de produtos com no máximo `batch_size` itens.
        """
        for i in range(0, len(products), batch_size):
            yield products[i : i + batch_size]

    def mark_last_run(self):
        """
        Atualiza a persistência com a data/hora da última execução.
        """
        update_last_run(self.monitor_name)

    def send_batch(self, batch: list[tuple], token: str, cnpj: str):
        """
        Converte cada tupla em dict e envia o lote com POST ([{…}, …]) usando o helper send_products_to_api.
        """
        payload = []
        for row in batch:
            sku = row[0]
            barcode = str(row[1]) if row[1] else None
            if not barcode:
                logger.warning(
                    f"[send_batch] SKU {sku} sem barcode — pulando este item"
                )
                continue
            if not row[10]:
                logger.warning(
                    f"[send_batch] SKU {sku} sem catname — pulando este item"
                )
                continue
            if not row[12]:
                logger.warning(
                    f"[send_batch] SKU {sku} sem subcatname — pulando este item"
                )
                continue
            product_payload = {
                "sku": sku,
                "barcode": barcode,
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
                "cnpj": str(int(row[19])) if row[19] else "",
            }
            payload.append(product_payload)

        success, resp_data = create_product_in_api(payload, token, cnpj)
        if success:
            logger.info(
                f"[send_batch] Batch de {len(batch)} produtos criado com sucesso."
            )
            return

        cod = resp_data.get("cod")
        dup_pos = resp_data.get("data", [])

        if cod == 201 and dup_pos:
            for pos in dup_pos:
                if 1 <= pos <= len(batch):
                    product = batch[pos - 1]
                    add_to_retry_queue(self.monitor_name, product, cnpj=cnpj, token=token)
            logger.info(
                f"[send_batch] {len(dup_pos)} duplicados empilhados para retry."
            )
            return

        # 3. Caso geral de falha
        msg = resp_data.get("msg", "sem mensagem")
        logger.error(
            f"[send_batch] Erro no lote ({len(batch)} itens): cod={cod}, msg={msg}"
        )
        for produto in payload:
            add_to_retry_queue(self.monitor_name, produto, cnpj=cnpj, token=token)
        logger.info(f"[send_batch] {len(batch)} produtos empilhados para retry.")

    def process(self, store_id: int, batch_size: int = 400):
        products = self.fetch_products(store_id)
        if not products:
            logger.info(f"[process] Loja {store_id}: sem produtos para envio.")
            self.mark_last_run()
            return

        total = len(products)
        total_batches = math.ceil(total / batch_size)

        cnpj = str(products[0][19]).zfill(14)
        token = self.get_token_by_cnpj(cnpj)

        with tqdm(total=total, unit="prod", desc="Enviando produtos") as pbar:
            for idx, batch in enumerate(self.chunk_products(products, batch_size), start=1):
                logger.info(
                    f"[process] Enviando batch {idx}/{total_batches} com {len(batch)} produtos"
                )
                self.send_batch(batch, token, cnpj)
                # avança a barra pelo número de itens desse batch
                pbar.update(len(batch))

        self.mark_last_run()
