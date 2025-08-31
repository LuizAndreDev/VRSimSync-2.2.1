from datetime import date, datetime
from config.db_config import get_connection, release_connection
from utils.api_handler import send_offers_to_api, get_image_hash
from config.app_config import logger
from config.persistence import (
    update_last_run,
    add_to_retry_queue,
)


class OffersMonitor:
    def __init__(self):
        self.monitor_name = "offers_monitor"

    def get_offers(self):
        """
        Busca as ofertas ativas no banco de dados.

        Essa função executa uma query SQL que realiza as seguintes operações:
          - Seleciona registros distintos com base no id_produto e no CNPJ do fornecedor.
          - Utiliza a cláusula WITH (max_datahora) para obter a última data/hora
            de atualização de preços para cada produto e loja.
          - Faz joins com diversas tabelas (loja, fornecedor, produto, produtoautomacao,
            mercadologico e connect.oferta) para agregar informações adicionais.
          - Aplica filtros para selecionar apenas ofertas ativas (data de início menor ou
            igual à data atual e data de término maior ou igual à data atual) e de situação ativa.
          - Ordena os resultados por id_produto, CNPJ e loja virtual.

        Retorno:
          - Uma lista de tuplas contendo os campos selecionados na query.
          - Em caso de erro, retorna uma lista vazia e registra o erro via logger.
        """

        query = """
            SELECT DISTINCT ON (oferta.id_produto, fornecedor.cnpj)
                oferta.id_produto AS main_sku,
                fornecedor.cnpj AS store, 
                oferta.controle AS offer_id,
                produtoautomacao.codigobarras AS barcode,
                produto.mercadologico1 AS catid,
                CASE 
                    WHEN m1.descricaolojavirtual IS NOT NULL 
            			AND m1.descricaolojavirtual <> '' THEN m1.descricaolojavirtual 
                    ELSE m1.descricao
                END AS catname,
                produto.mercadologico2 AS subcatid,
                CASE 
                    WHEN m2.descricaolojavirtual IS NOT NULL 
            			AND m2.descricaolojavirtual <> '' THEN m2.descricaolojavirtual 
                    ELSE m2.descricao
                END AS subcatname,
                produto.vendacontrolada AS is_controlled_sale,
                CASE 
                    WHEN produto.id_tipoembalagem = 4 THEN 1 
                    ELSE 0 
                END AS is_kg,
                co.hashimagem AS imghash,
                0 AS is_direct_offer,
                CASE
                    WHEN co.id_imagemconnect >= 0 THEN 1
                    ELSE 0
                END AS is_connect,
                co.ativeepague AS is_offer_club,
                co.limitaroferta AS is_offer_unlimited,
                co.quantidadelimitaroferta AS qty_offer_connect,
                oferta.preconormal AS price,
                oferta.precooferta AS offer_price,
                co.precoconnect AS offer_connect,
                oferta.cashback AS cashback,
            	CASE
                    WHEN co.descricao <> '' THEN co.descricao
                    ELSE produto.descricaocompleta
                END AS name,
                oferta.datainicio AS offer_start_date,
                oferta.datatermino AS offer_finish_date,
                co.observacao AS obs,
                co.prioridade AS is_priority,
                3 AS priority
            FROM oferta
            INNER JOIN loja 
                ON loja.id = oferta.id_loja
            INNER JOIN fornecedor 
                ON fornecedor.id = loja.id_fornecedor
            INNER JOIN produto 
                ON produto.id = oferta.id_produto
            INNER JOIN produtoautomacao 
                ON produto.id = produtoautomacao.id_produto
            LEFT JOIN mercadologico m1 
                ON m1.mercadologico1 = produto.mercadologico1 
                AND m1.nivel = 1
            LEFT JOIN mercadologico m2 
                ON m2.mercadologico1 = produto.mercadologico1 
                AND m2.mercadologico2 = produto.mercadologico2 
                AND m2.nivel = 2
            LEFT JOIN connect.oferta co 
                ON co.id_oferta = oferta.id
            WHERE 
                oferta.datainicio <= NOW()::date 
                AND oferta.datatermino >= NOW()::date
                AND oferta.id_situacaooferta = 1
            ORDER BY oferta.id_produto, fornecedor.cnpj, produtoautomacao.lojavirtual DESC;
        """

        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query)
                return cursor.fetchall()
        except Exception as e:
            logger.error(
                f"Erro ao buscar dados do banco (OffersMonitor): {e}", exc_info=True
            )
            return []
        finally:
            release_connection(conn)

    def get_first_product_for_offer(self, offer_id):
        """
        Retorna o id_produto da primeira linha (ORDER BY id ASC LIMIT 1)
        para um determinado controle (offer_id).

        Essa função busca na tabela de ofertas o primeiro produto relacionado a um
        determinado offer_id (controle), para ser utilizado como oferta principal.

        *USADO EM OFERTA FAMILIA*

        Parâmetros:
            offer_id (int): Valor que identifica o controle da oferta.

        Retornos:
            Uma tupla contendo:
              - o id_produto da primeira linha
              - o nome associado a essa oferta (pode ser derivado da descrição de 'connect.oferta'
                ou da descrição completa do produto)
            Se não encontrar registros, retorna (None, None).
        """

        query = """
            SELECT
                oferta.id_produto,
                CASE
                    WHEN co.descricao <> '' THEN co.descricao
                    ELSE produto.descricaocompleta
                END AS name
            FROM oferta
            INNER JOIN produto
                ON produto.id = oferta.id_produto
            LEFT JOIN connect.oferta co
                ON co.id_oferta = oferta.id
            WHERE oferta.controle = %s
            ORDER BY oferta.id ASC
            LIMIT 1;
        """
        conn = None
        try:
            conn = get_connection()
            with conn.cursor() as cursor:
                cursor.execute(query, (offer_id,))
                row = cursor.fetchone()
                if row:
                    return row[0], row[1]
                return None, None
        except Exception as e:
            logger.error(
                f"Erro ao buscar primeiro produto para controle {offer_id}: {e}",
                exc_info=True,
            )
            return None, None
        finally:
            release_connection(conn)

    def process(self):
        """
        Processa e envia as ofertas em batelada.

        - Obtém todas as ofertas ativas chamando get_offers.
        - Se não houver ofertas, atualiza o registro de última execução e encerra.
        - Agrupa as ofertas por (offer_id, CNPJ) para consolidar registros relacionados à mesma oferta.
        - Para cada grupo:
           - Ordena as ofertas de acordo com critérios definidos (por ex.: se há hash de imagem e prioridade).
           - Obtém o token da loja pelo CNPJ.
           - Determina se a oferta possui valores "unlimited" ou se é oferta de clube, ajustando os valores de controle.
           - Chama get_first_product_for_offer para definir o produto principal da oferta.
           - Monta um dicionário 'offer' com todos os campos necessários para o envio à API.
           - Se a oferta for do tipo conectada (is_connect), tenta atualizar o imghash (hash de imagem) usando get_image_hash.
           - Ajusta a data de início da oferta se for anterior à data atual.
           - Envia a oferta para a API utilizando send_offers_to_api.
           - Se o envio falhar, verifica o código e mensagem da resposta e, em alguns casos,
             adiciona a oferta à fila de retry.
        - Ao final, atualiza o registro de última execução do monitor (update_last_run).

        Em caso de exceção crítica, registra o erro com nível crítico.
        """
        try:
            offers_data = self.get_offers()
            if not offers_data:
                logger.info("Nenhuma oferta encontrada.")
                update_last_run(self.monitor_name)
                return

            logger.info(f"{len(offers_data)} ofertas encontradas.")

            grouped_offers = {}
            for row in offers_data:
                offer_id = int(row[2])
                cnpj = str(row[1]).zfill(14)

                key = (offer_id, cnpj)
                if key not in grouped_offers:
                    grouped_offers[key] = []
                grouped_offers[key].append(row)

            for (offer_id, cnpj), rows in grouped_offers.items():
                rows.sort(
                    key=lambda r: (
                        0 if (r[10] and str(r[10]).strip() != "") else 1,
                        0 if r[13] else 1,
                    )
                )
                rep = rows[0]
                token = self.get_store_token(cnpj)

                # logger.info(f"CNPJ: {cnpj}")
                # logger.info(f"TOKEN: {token}")

                unlimited_value = 0 if rep[14] is True else 1
                offer_club_value = 0 if rep[13] is True else 1

                first_product_id, first_product_name = self.get_first_product_for_offer(
                    offer_id
                )
                main_sku = first_product_id if first_product_id else int(rep[0])
                main_name = (
                    first_product_name
                    if first_product_name
                    else (str(rep[20]) if rep[20] else "")
                )

                offer = {
                    "main_sku": main_sku,
                    "barcode": str(rep[3]),
                    "stores": [cnpj],
                    "offer_id": offer_id,
                    "catid": int(rep[4]),
                    "catname": str(rep[5]),
                    "subcatid": int(rep[6]),
                    "subcatname": str(rep[7]),
                    "is_controlled_sale": 1 if rep[8] else 0,
                    "is_kg": 1 if rep[9] else 0,
                    "imghash": str(rep[10]) if rep[10] else "",
                    "offer_family": [int(r[0]) for r in rows],
                    "is_direct_offer": int(rep[11]),
                    "is_connect": int(rep[12]),
                    "is_offer_club": offer_club_value,
                    "is_offer_unlimited": unlimited_value,
                    "qty_offer_connect": (
                        0.0
                        if unlimited_value == 1
                        else float(rep[15]) if rep[15] else 0.0
                    ),
                    "price": float(rep[16]) if rep[16] else 0.0,
                    "offer_price": float(rep[17]) if rep[17] else 0.0,
                    "offer_connect": float(rep[18]) if rep[18] else 0.0,
                    "cashback": float(rep[19]) if rep[19] else 0.0,
                    "name": main_name,
                    "offer_start_date": str(rep[21])[:10] if rep[21] else "",
                    "offer_finish_date": str(rep[22])[:10] if rep[22] else "",
                    "obs": str(rep[23]) if rep[23] else "",
                    "is_priority": 1 if rep[24] else 0,
                    "priority": int(rep[25]) if rep[25] is not None else 3,
                }

                if offer["offer_connect"] == 0:
                    offer["is_offer_club"] = 0

                if offer["is_connect"] == 1:
                    sku = offer["main_sku"]
                    barcode = offer["barcode"]

                    new_imghash = get_image_hash(sku, barcode, token, cnpj)

                    if new_imghash:
                        offer["imghash"] = new_imghash
                    else:
                        offer["is_connect"] = 0

                if offer["offer_start_date"]:
                    d = datetime.strptime(offer["offer_start_date"], "%Y-%m-%d").date()
                    if d < date.today():
                        offer["offer_start_date"] = date.today().strftime("%Y-%m-%d")

                single_offer_list = [offer]

                logger.info(
                    f"Enviando 1 oferta para CNPJ {cnpj}: SKU={offer['main_sku']}"
                )
                result, response_data = send_offers_to_api(
                    single_offer_list, token, cnpj
                )

                if not result:
                    cod = response_data.get("cod")
                    msg = response_data.get("msg", "")

                    if cod == 402 and "it was not possible to insert" in msg:
                        logger.warning(
                            "Não adicionando à fila de retry, pois há oferta registrada nesse período."
                        )
                    else:
                        logger.error(f"Falha ao enviar ofertas para CNPJ {cnpj}.")
                        add_to_retry_queue(self.monitor_name, offer, cnpj=cnpj, token=token)
                else:
                    logger.info("Ofertas enviadas com sucesso!")

            update_last_run(self.monitor_name)

        except Exception as e:
            logger.critical(
                f"Erro crítico no processamento de ofertas: {e}", exc_info=True
            )

    def get_store_token(self, cnpj):
        """
        Busca o token para uma loja específica com base no CNPJ.

        - Executa uma query que faz joins entre as tabelas de configuração, loja e fornecedor
        - Retorna o token se encontrado; caso contrário, retorna None.

        Parâmetros:
            cnpj (str): CNPJ da loja, com 14 dígitos (preenchido com zeros se necessário).

        Retorno:
            token (str) se encontrado; caso contrário, None.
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
                return result[0] if result else None
        except Exception as e:
            logger.error(f"Erro ao buscar token para CNPJ {cnpj}: {e}", exc_info=True)
            return None
        finally:
            release_connection(conn)
