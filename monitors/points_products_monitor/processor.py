from config.db_config import get_connection, release_connection, pooled_connection
from utils.api_points_handler import post_individual_product_points_to_api, delete_individual_product_points_to_api
from utils.api_metrics_handler import send_metric_to_api
from config.app_config import logger
from config.persistence import (
    get_last_run,
    update_last_run,
    add_to_retry_queue,
)


class PointsProductsMonitor:
    def __init__(self):
        self.monitor_name = "points_products_monitor"

    def delete_products_after_success(self, product_id: int):
        """
            Após o sucesso da Request, limpa o produto da tabela 'connect.produtopontosconnect'
        """

        query = """
            DELETE FROM 
                connect.produtopontosconnect
            WHERE
                id = %s;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, (product_id,))  
                conn.commit()  

        except Exception as e:
            logger.error(f"Erro ao deletar produto do banco: {e}")
            return False

    def get_stores_with_points_enabled(self):
        """
            Obter as Lojas que possuem pontuacao ativada
        """

        query = """
            SELECT
                vr_loja.id,
                vr_fornecedor.cnpj,
                token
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
            LEFT JOIN
                connect.configuracao c_config
            ON
                c_loja.id_loja = c_config.id_loja
            WHERE
                c_loja.utilizapontuacao = true;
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

    def get_products_updates(self):
        """
            Obtém os produtos com alteração
        """

        last_run = get_last_run(self.monitor_name)

        if last_run is None:
            last_run = "(NOW() - INTERVAL '10 MINUTES')"
        
        else:
            last_run = f"'{last_run}'"

        query = f"""
            SELECT 
                pc.id                                                          AS id,
                COALESCE(NULLIF(p.descricaoreduzida, ''), p.descricaocompleta) AS name,
                pc.pontos                                                      AS value,
                pc.observacao                                                  AS description,
                pa.codigobarras                                                AS barcode,
                pc.id_produto                                                  AS sku,
                pc.situacao													   AS status,
                pc.transaction_type,											
                pc.created_at												   AS dt_created
            FROM 
                connect.produtopontosconnect pc
            INNER JOIN
                public.produto p
            ON
                p.id = pc.id_produto
            INNER JOIN
                produtoautomacao pa 
            ON
                p.id = pa.id_produto
            WHERE
                pc.created_at >= {last_run};
        """

        conn = None
        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query)
                    return cursor.fetchall()
            
        except Exception as e:
            logger.error(f"Erro ao buscar dados do banco (PointsProductsMonitor): {e}")
            return []
        
    def process(self):
        """
            Faz continuamente o processo de envio de Produtos Pontos para API.
            - POST
            - PATCH
            - DELETE
            As alterações de produtos por lado no master são o gatilho para essa Rotina.
            Obs.: Infelizmente precisamos fazer desta forma, pois não temos como saber quando o dado
            do produto na tabela de Produto Pontos é alterado.
        """

        try:
            stores_with_points = self.get_stores_with_points_enabled()
            
            if not stores_with_points:
                logger.info("Nenhuma loja configurada com Pontos.")
                return
            
            updates = self.get_products_updates()

            if not updates:
                logger.info("Nenhuma atualização encontrada.")
                update_last_run(self.monitor_name)
                return

            logger.info(f"{len(updates)} registros encontrados.")

            for row in updates:
                for store in stores_with_points:
                    try:
                        result = False
                        cnpj   = str(store[1]).zfill(14)

                        # Indentificando o tipo da operacao
                        type_request = row[7]
                        formatted_data = {
                            "sku":         row[5],
                            "description": row[3],
                            "name":        row[1],
                            "imghash":     "",
                            "value":       row[2]
                        }

                        # POST
                        if type_request == "insert":
                            result = post_individual_product_points_to_api(
                                product_data={
                                    "barcode": str(row[4]),
                                    **formatted_data
                                }, 
                                token=store[2], 
                                cnpj=cnpj
                            )
                            
                            if result is False:
                                logger.info(f"Falha ao cadastrar Produto: {cnpj} {formatted_data}")
                                add_to_retry_queue(
                                    self.monitor_name, 
                                    {
                                        "barcode": str(row[4]),
                                        **formatted_data
                                    }, 
                                    cnpj, 
                                    store[2],
                                    "POST"
                                )

                        # DELETE
                        elif type_request == "update" and row[6] == 0:
                            result = delete_individual_product_points_to_api(product_data=formatted_data, token=store[2], cnpj=cnpj)
                            if result is False:
                                logger.info(f"Falha ao remover Produto: {cnpj} {formatted_data}")
                                add_to_retry_queue(
                                    self.monitor_name, 
                                    {
                                        "product_skus": [row[5]]
                                    }, 
                                    cnpj, 
                                    store[2],
                                    "DELETE"
                                )
                                
                        # PUT - (Porém é tratado como POST devido a VR não ter um Cenário para "Voltar" o Produto Inativo)
                        elif type_request == "update":
                            result = post_individual_product_points_to_api(
                                product_data={
                                    "barcode": str(row[4]),
                                    **formatted_data
                                }, 
                                token=store[2], 
                                cnpj=cnpj
                            )

                            if result is False:
                                logger.info(f"Falha ao cadastrar ou atualizar Produto: {cnpj} {formatted_data}")
                                add_to_retry_queue(
                                    self.monitor_name, 
                                    {
                                        "barcode": str(row[4]),
                                        **formatted_data
                                    },
                                    cnpj, 
                                    store[2],
                                    "POST"
                                )
                        
                        self.delete_products_after_success(product_id=row[0])

                    except Exception as e:
                        logger.error(f"Erro ao processar item {row}: {e}", exc_info=True)

                update_last_run(self.monitor_name)

                # Registrando o ultimo envio do Monitor para a OCI
                try:
                    token_list = [str(store[2]) for store in stores_with_points]
                    send_metric_to_api(tokens=token_list, monitor_name=self.monitor_name)
                    
                except Exception:
                    pass

        except Exception as e:
            logger.critical(
                f"Erro crítico no processamento de preços: {e}", exc_info=True
            )
