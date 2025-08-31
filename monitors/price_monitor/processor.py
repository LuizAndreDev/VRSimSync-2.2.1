from config.db_config import get_connection, release_connection
from utils.api_handler import send_price_to_api
from config.app_config import logger
from config.persistence import (
    get_last_run,
    update_last_run,
    add_to_retry_queue,
)


class PriceMonitor:
    def __init__(self):
        self.monitor_name = "price_monitor"

    def get_price_updates(self):
        """
        Busca atualizações de preço desde o último monitoramento.

        - Obtém a última execução registrada utilizando a função 'get_last_run'.
        - Caso não haja registro, define um intervalo padrão de 10 minutos.
        - Executa uma query no banco de dados que utiliza subconsulta (WITH max_datahora)
          para obter o último registro (por id_produto e id_loja) onde a datahora é
          superior ou igual ao valor de last_run, filtrando determinadas observações.

        Retornos:
            Uma lista de registros resultantes da query, contendo:
                - id_produto
                - precovenda (preço de venda)
                - id_loja
                - observacao
                - precolojavirtual (preço da loja virtual, com valor padrão 0 se nulo)
                - cnpj do fornecedor
        Em caso de erro, registra o erro e retorna uma lista vazia.
        """

        last_run = get_last_run(self.monitor_name)

        if last_run is None:
            last_run = "NOW() - INTERVAL '10 MINUTES'"
        else:
            last_run = f"'{last_run}'"

        query = f"""
        WITH max_datahora AS (
            SELECT
                id_produto,
                id_loja,
                MAX(datahora) AS max_datahora
            FROM logpreco
            WHERE 
                observacao NOT IN ('INICIO OFERTA', 'TERMINO OFERTA', 'CANCELAMENTO OFERTA')
                AND LOWER(observacao) NOT LIKE '%ataca%'
                AND datahora >= {last_run}
                AND imediato = TRUE
            GROUP BY id_produto, id_loja
        )
        SELECT
            lp.id_produto AS id_produto,
            lp.precovenda AS precovenda,
            lp.id_loja AS id_loja,
            lp.observacao AS observacao,
            COALESCE(pv.precolojavirtual, 0) AS precolojavirtual,
            f.cnpj AS cnpj
        FROM logpreco lp
        LEFT JOIN administracaoprecolojavirtual pv
            ON lp.id_produto = pv.id_produto
            AND lp.id_loja = pv.id_loja
        INNER JOIN loja l
            ON lp.id_loja = l.id
        INNER JOIN fornecedor f
            ON l.id_fornecedor = f.id
        INNER JOIN max_datahora md
            ON lp.id_produto = md.id_produto
            AND lp.id_loja = md.id_loja
            AND lp.datahora = md.max_datahora
        WHERE lp.observacao NOT IN ('INICIO OFERTA', 'TERMINO OFERTA', 'CANCELAMENTO OFERTA')
            AND LOWER(lp.observacao) NOT LIKE '%ataca%';
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query)
                return cursor.fetchall()
        except Exception as e:
            logger.error(f"Erro ao buscar dados do banco (PriceMonitor): {e}")
            return []
        finally:
            release_connection(conn)

    def process(self):
        """
        Processa as atualizações de preço obtidas do banco de dados.

        - Chama get_price_updates para recuperar os registros de preço.
        - Se nenhum registro for retornado, atualiza o registro de última execução e encerra.
        - Para cada registro, formata os dados em um dicionário para enviar à API:
              * Converte os valores numéricos para float.
              * Obtém o token da loja utilizando get_store_token.
              * Formata o CNPJ com 14 dígitos, completando com zeros à esquerda se necessário.
        - Chama a função send_price_to_api para enviar os dados.
        - Se a chamada falhar, adiciona o registro à fila de retry usando add_to_retry_queue.
        - Se o status retornar "PRODUCT_NOT_FOUND" ou "UNCONTRACTED_MODULE", apenas registra um aviso.
        - Ao final, atualiza a última execução do monitor (update_last_run).

        Em caso de exceção crítica, registra o erro em nível crítico.
        """

        try:
            updates = self.get_price_updates()
            if not updates:
                logger.info("Nenhuma atualização encontrada.")
                update_last_run(self.monitor_name)
                return

            logger.info(f"{len(updates)} registros encontrados.")

            for row in updates:
                try:
                    formatted_data = {
                        "sku": row[0],
                        "price": float(row[1]),
                        "price_virtualstore": float(row[4]),
                    }
                    token = self.get_store_token(row[2])
                    cnpj = str(row[5]).rjust(14, "0")

                    result = send_price_to_api(formatted_data, token, cnpj)
                    if result is False:
                        logger.info(f"Falha ao enviar dados: {formatted_data}")
                        add_to_retry_queue(
                            self.monitor_name, formatted_data, cnpj=cnpj, token=token
                        )

                    elif result == "PRODUCT_NOT_FOUND":
                        logger.warning(
                            f"Produto SKU {formatted_data['sku']} não encontrado. Não será salvo no retry."
                        )

                    elif result == "UNCONTRACTED_MODULE":
                        logger.warning(
                            f"Produto SKU {formatted_data['sku']} apresenta erro 'Uncontracted module'. Não será salvo no retry."
                        )

                except Exception as e:
                    logger.error(f"Erro ao processar item {row}: {e}", exc_info=True)

            update_last_run(self.monitor_name)

        except Exception as e:
            logger.critical(
                f"Erro crítico no processamento de preços: {e}", exc_info=True
            )

    def get_store_token(self, id_loja):
        """
        Busca o token para uma loja específica com base no id_loja.

        - Executa uma query no banco de dados que procura o token na tabela 'connect.configuracao'.
        - Retorna o token se encontrado; caso contrário, retorna None.

        Parâmetros:
            id_loja (int): Identificador da loja cuja configuração se deseja recuperar.

        Retornos:
            token (str) ou None, caso não seja encontrado ou ocorra um erro.
        """

        query = "SELECT token FROM connect.configuracao WHERE id_loja = %s"
        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (id_loja,))
                result = cursor.fetchone()
                return result[0] if result else None
        except Exception as e:
            logger.error(f"Erro ao buscar token para id_loja {id_loja}: {e}")
            return None
        finally:
            release_connection(conn)
