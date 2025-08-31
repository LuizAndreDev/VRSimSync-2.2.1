from datetime import datetime
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor, as_completed
from config.db_config import get_connection, pooled_connection
from config.app_config import logger
from config.persistence import (
    update_last_run,
    add_to_retry_queue,
)
from utils.api_points_handler import post_product_points_to_api, post_setup_points_to_store_api


class PointsProductsMonitorOnDemand:
    def __init__(self):
        self.monitor_name = "points_products_monitor_ondemand"

    def get_stores_with_points_enabled(self):
        """
            Obter as Lojas que possuem pontuacao ativada
        """

        query = """
            SELECT
                vr_loja.id,
                vr_fornecedor.cnpj
            FROM
                connect.lojaconfiguracao c_loja
            INNER JOIN 
                public.loja vr_loja 
            ON 
                c_loja.id_loja = vr_loja.id
            LEFT JOIN 
                fornecedor vr_fornecedor 
            ON 
                vr_fornecedor.id = vr_loja.id_fornecedor
            WHERE
                c_loja.utilizapontuacao = true
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, ())
                    rows = cursor.fetchall()

            return rows

        except Exception as e:
            logger.error(f"Erro ao buscar dados de produtos no banco: {e}")
            return []

    def get_points_products(self):
        """
            Consulta no Database da VR os Produtos cadastrados para a troca.
        """

        query = """
            SELECT 
                -- DISTINCT ON (p.id)
                COALESCE(NULLIF(p.descricaoreduzida, ''), p.descricaocompleta) AS name,
                pp.pontos                                                      AS value,
                pp.observacao                                                  AS description,
                pa.codigobarras                                                AS barcode,
                p.id                                                           AS sku,
                vr_loja.cnpj                                                   AS store
            FROM 
                produto p
            LEFT JOIN 
                produtoautomacao pa 
            ON 
                p.id = pa.id_produto
            LEFT JOIN 
                produtocomplemento pc 
            ON 
                p.id = pc.id_produto
            INNER JOIN 
                pdv.produtopontuacao pp 
            ON 
                p.id = pp.id_produto
            INNER JOIN (
                SELECT
                    vr_loja.id,
                    vr_fornecedor.cnpj
                FROM
                    connect.lojaconfiguracao c_loja
                INNER JOIN 
                    public.loja vr_loja 
                ON 
                    c_loja.id_loja = vr_loja.id
                LEFT JOIN 
                    fornecedor vr_fornecedor 
                ON 
                    vr_fornecedor.id = vr_loja.id_fornecedor
                WHERE
                    c_loja.utilizapontuacao = true
            ) 
                vr_loja 
            ON 
                pc.id_loja = vr_loja.id
            WHERE
                pp.id_situacaocadastro = 1;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, ())
                    rows = cursor.fetchall()

            return rows

        except Exception as e:
            logger.error(f"Erro ao buscar dados de produtos no banco: {e}")
            return []

    def get_store_token(self, cnpj: str):
        """
            Busca o token correspondente ao CNPJ informado.

            Executa uma query para realizar o join entre as tabelas de configuração, loja e fornecedor,
            e retorna o token associado ao CNPJ do fornecedor.

            Parâmetros:
                cnpj (str): CNPJ da loja (garantido como string de 14 dígitos).

            Retorno:
                token (str) se encontrado; caso contrário, None.
        """

        query = """
            SELECT 
                c.token 
            FROM 
                connect.configuracao c
            INNER JOIN 
                loja l 
            ON 
                c.id_loja = l.id
            INNER JOIN 
                fornecedor f 
            ON 
                l.id_fornecedor = f.id
            WHERE 
                f.cnpj = %s
            LIMIT 
                1;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, (cnpj,))
                    result = cursor.fetchone()

                    return result[0] if result else None

        except Exception as e:
            logger.error(f"Erro ao buscar token para CNPJ {cnpj}: {e}")
            return None

    def process(self):
        """
            Processa os Produtos cadastrados para Troca para envio à API.
        """

        try:
            stores_with_points = self.get_stores_with_points_enabled()

            if not stores_with_points:
                logger.info("Nenhuma loja configurada com Pontos.")
                return

            products_data = self.get_points_products()

            if not products_data:
                logger.info("Nenhum produto (Pontos) encontrado para envio.")
                # update_last_run(self.monitor_name)
                return

            logger.info(f"{len(products_data)} produtos (Pontos) encontrados.")
            first_cnpj = str(products_data[0][5]).zfill(14)
            token      = self.get_store_token(first_cnpj)

            for store in stores_with_points:
                post_setup_points_to_store_api(token=token, cnpj=store[1])

            def send_point_product(new_product):
                """
                    Função interna para enviar os dados individuais dos produtos (Pontos)
                """
                cnpj    = str(new_product[5]).zfill(14)
                product = {
                    "name":          new_product[0],
                    "description":   new_product[2],
                    "status":        1,
                    "imghash":       "",
                    "value":         new_product[1],
                    "barcode":       str(new_product[3]),
                    "sku":           new_product[4],
                    "stores":        [cnpj],
                    "last_updated":  datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }

                result = post_product_points_to_api(product, token, cnpj)
                sku    = product["sku"]

                if result is True:
                    return

                elif result is False:
                    add_to_retry_queue(self.monitor_name, product, cnpj, token)
                    print(f"SKU {sku} - erro ao cadastrar o produto.")

                elif result.find("PRODDUCT_POINT_POST_ERROR"):
                    add_to_retry_queue(self.monitor_name, product, cnpj, token)
                    print(f"SKU {sku} - erro ao cadastrar o produto {result}.")

                else:
                    add_to_retry_queue(self.monitor_name, product, cnpj, token)
                    print(f"SKU {sku} - erro ao cadastrar o produto {result}.")

            print("\n>>> Iniciando envio dos produtos (Pontos)...\n")

            for product in products_data:
                try:
                    send_point_product(new_product=product)

                except Exception as e:
                    logger.error(f"Erro ao cadastrar o produto SKU: {product[5]}, {str(e)}.")
            
            update_last_run(self.monitor_name)
            print("\n>>> Finalizado...\n")

        except Exception as e:
            logger.critical(
                f"Erro crítico no cadastro de produtos (pontos): {e}", exc_info=True
            )
