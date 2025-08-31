import math
import time
from tqdm import tqdm
from datetime import datetime
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor, as_completed
from config.db_config import get_connection, pooled_connection
from config.app_config import logger
from config.persistence import (
    delete_retry_by_monitor,
    delete_running_monitor,
    insert_running_monitor,
    update_last_run,
    custom_add_to_retry_queue,
)
from utils.api_points_handler import delete_all_oci_points, post_points_to_queue
from classes.PointsPoolConnection import PointsPoolConnection
from threading import Semaphore



class PointsMonitorOnDemand:
    def __init__(self, workers: int, limit: int):
        self.monitor_name = "points_monitor_ondemand"
        # Quantidade Limite de Envios por Request
        self.limit = limit
        # Lojas com Pontos Ativos
        self.stores_with_points    = self.get_stores_with_points_enabled()
        # Converte as Lojas para Dicionario por CNPJ
        self.stores_tokens_by_cnpj = self.__convert_stores_to_dict()
        # Quantidade de Workers
        self.workers = workers
        # Criando o pool de conexoes
        self.db_pool = PointsPoolConnection(max_conn=10)
        # Controlador de Concorrencia das conexoes
        self.semaphore_controller = Semaphore(10)

    def __inativate_points_to_store(self, store_id: int):
        """
            Inativar os Pontos para a Loja informada.
        """
        query = """
            UPDATE 
                connect.lojaconfiguracao
            SET 
                utilizapontuacao = FALSE
            WHERE 
                id_loja = %s;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, (store_id,))
                conn.commit()  

        except Exception as e:
            logger.error(f"Erro ao inativar pontos do banco: {e}")
            return False

    def __activate_points_to_store(self, store_id: int):
        """
            Ativar os Pontos para a Loja informada.
        """
        query = """
            UPDATE 
                connect.lojaconfiguracao
            SET 
                utilizapontuacao = TRUE
            WHERE 
                id_loja = %s;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, (store_id,))
                conn.commit()  

        except Exception as e:
            logger.error(f"Erro ao ativar pontos do banco: {e}")
            return False

    def __delete_points_to_send_to_connect(self):
        """
            Remove Todos os registros da tabela 'connect.simsyncpontos'
        """

        query = """
            DELETE FROM 
                connect.simsyncpontos;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, ())  
                conn.commit()  

        except Exception as e:
            logger.error(f"Erro ao deletar pontos do banco: {e}")
            return False

    def __convert_stores_to_dict(self):
        stores_by_cnpj = {}
        
        for stores in self.stores_with_points:
            try:
                cnpj_with_zeros = str(stores[1]).zfill(14)
                if cnpj_with_zeros not in stores_by_cnpj:
                    stores_by_cnpj[cnpj_with_zeros] = ""

                stores_by_cnpj[cnpj_with_zeros] = stores[2]
            
            except Exception:
                continue
        
        return stores_by_cnpj

    def __get_point_type(self, point_type: str) -> int:
        """ 
            Retorna o Tipo do Ponto para o cadastro na Fila
        """
        point_type_dict = {
            "saida":           0,
            "entrada":         1,
            "expirado":        2,
            "cancelado":       3,
            "baixado":         4,  # Master alterou que foi gasto todos os pontos (Praticamente irrelevante para nós)
            "alteracao":       4,  # Master alterou alguma informação dos Pontos do usuário
            "alteracao_gasto": 5,  # Master alterou alguma informação dos Gastos do usuário (Geralmente observacao)
            "remocao":         6,  # Master removeu alguma informação dos Pontos do usuário 
            "remocao_gasto":   7,  # Master removeu alguma informação dos Gastos do usuário 
        }
        
        try:
            return point_type_dict[point_type]
        
        except Exception:
            return 3  # Padrao Cancelado para não ter impacto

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
            logger.error(f"Erro ao buscar dados de lojas no banco: {e}")
            return []

    def get_stores_with_points_by_ids(self, stores_ids: str):
        """
            Obter as Lojas por ID's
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
                vr_loja.id = %s;
        """

        try:
            stores = stores_ids.split(",")
            results = []

            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    for store_id in stores:
                        cursor.execute(query, (store_id,))
                        row = cursor.fetchone()
                        if row:
                            results.append(row)

        except Exception as e:
            logger.error(f"Erro ao buscar dados de lojas no banco: {e}")
            return []
        
    def get_qtd_points(self):
        """
            Consulta no Database da VR obtendo o histórico de TODOS os Pontos.
        """

        query = """
            SELECT 
                COUNT(*) AS qtd
            FROM 
            (
                SELECT
                    vpp.id AS id_retaguarda,
                    vpp.cnpj AS identificador_cliente,
                    LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                    vpp.numerocupom,
                    vpp.id AS transaction_id,
                    vpp.ecf,
                    vpp.datacompra,
                    vpp.dataexpiracao,
                    vpp.pontos,
                    NULL AS vlr_pontos_reais, -- INATIVADO (NAO EXISTE)
                    vpp.valor AS tx_conversao,
                    NULL AS observacao,
                    CASE vpp.id_situacaopromocaopontuacao
                        WHEN 0 THEN 'expirado'
                        WHEN 1 THEN 'entrada'
                        WHEN 2 THEN 'cancelado'
                        WHEN 3 THEN 'entrada'
                    END AS tipo_movimento,
                    0 AS id_troca_retaguarda
                FROM 
                    pdv.vendapromocaopontuacao vpp
                INNER JOIN 
                    public.loja loja ON vpp.id_loja = loja.id
                INNER JOIN 
                    public.fornecedor ON loja.id_fornecedor = fornecedor.id
                WHERE 
                    vpp.cnpj > 0
                    AND vpp.numerocupom > 0
                    AND vpp.pontos > 0

                UNION ALL

                SELECT
                    vpp.id AS id_retaguarda,
                    vpp.cnpj AS identificador_cliente,
                    LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                    NULL AS numerocupom,
                    vpp.id AS transaction_id,
                    NULL AS ecf,
                    vpi.databaixa AS datacompra,
                    NULL AS dataexpiracao,
                    vpi.pontos AS pontos,
                    NULL AS vlr_pontos_reais, -- INATIVADO (NAO EXISTE)
                    vpp.valor AS tx_conversao,
                    vpi.observacao,
                    'saida' AS tipo_movimento,
                    vpi.id  AS id_troca_retaguarda
                FROM 
                    pdv.vendapromocaopontuacaoitem vpi
                INNER JOIN 
                    pdv.vendapromocaopontuacao vpp 
                ON
                    vpi.id_vendapromocaopontuacao = vpp.id
                INNER JOIN 
                    public.loja loja 
                ON
                    vpp.id_loja = loja.id
                INNER JOIN 
                    public.fornecedor 
                ON
                    loja.id_fornecedor = fornecedor.id
            ) 
                AS dados_unificados;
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
        
    def get_points(self, offset: int, cursor):
        """
            Consulta no Database da VR obtendo o histórico de TODOS os Pontos.
        """

        query = f"""
            SELECT 
                *
            FROM 
            (
                SELECT
                    vpp.cnpj AS identificador_cliente,
                    LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                    COALESCE(vpp.numerocupom,0) AS numerocupom,
                    COALESCE(vpp.id_venda, 0) AS venda_id,
                    vpp.ecf,
                    vpp.datacompra,
                    vpp.dataexpiracao,
                    vpp.id AS id_retaguarda,
                    vpp.pontos,
                    vpp.valor AS vlr_pontos_reais, -- INATIVADO (NAO EXISTE)
                    vpp.valor AS tx_conversao,
                    NULL AS observacao,
                    CASE vpp.id_situacaopromocaopontuacao
                        WHEN 0 THEN 'expirado'
                        WHEN 1 THEN 'entrada'
                        WHEN 2 THEN 'cancelado'
                        WHEN 3 THEN 'entrada'
                    END AS tipo_movimento,
                    0 AS id_troca_retaguarda
                FROM 
                    pdv.vendapromocaopontuacao vpp
                INNER JOIN 
                    public.loja loja ON vpp.id_loja = loja.id
                INNER JOIN 
                    public.fornecedor ON loja.id_fornecedor = fornecedor.id
                WHERE 
                    vpp.cnpj > 0
                    AND vpp.numerocupom > 0
                    AND vpp.pontos > 0

                UNION ALL

                SELECT
                    vpp.cnpj AS identificador_cliente,
                    LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                    COALESCE(vpp.numerocupom,0) AS numerocupom,
                    COALESCE(vpp.id_venda, 0) AS venda_id,
                    NULL AS ecf,
                    vpi.databaixa AS datacompra,
                    NULL AS dataexpiracao,
                    vpp.id AS id_retaguarda,
                    vpi.pontos AS pontos,
                    NULL AS vlr_pontos_reais, -- INATIVADO (NAO EXISTE)
                    vpp.valor AS tx_conversao,
                    vpi.observacao,
                    'saida' AS tipo_movimento,
                    vpi.id  AS id_troca_retaguarda
                FROM 
                    pdv.vendapromocaopontuacaoitem vpi
                INNER JOIN 
                    pdv.vendapromocaopontuacao vpp 
                ON
                    vpi.id_vendapromocaopontuacao = vpp.id
                INNER JOIN 
                    public.loja loja 
                ON
                    vpp.id_loja = loja.id
                INNER JOIN 
                    public.fornecedor 
                ON
                    loja.id_fornecedor = fornecedor.id
            ) 
                AS dados_unificados
            ORDER BY
                id_retaguarda asc,
                dataexpiracao asc,
                datacompra desc
            LIMIT 
                {self.limit} 
            OFFSET 
                {offset};
        """

        try:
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

    def send_points(self, points_data, stores_tokens, iterr):
        """
            Função para preparar os envios para a API
        """
        points_per_cnpj = {}

        # Separar os blocos por "CNPJ" para o envio, pois os tokens podem ser diferentes
        for point in points_data:
            point_type = self.__get_point_type(point_type=point[12])

            if point[1] not in points_per_cnpj:
                points_per_cnpj[point[1]] = []

            client_identifier = str(point[0])

            if len(client_identifier) <= 11:
                client_identifier = client_identifier.zfill(11)
            else:
                client_identifier = client_identifier.zfill(14)

            points_per_cnpj[point[1]].append({
                "transaction_id":        point[3],
                "management_id":         point[7],
                "management_trade_id":   point[13],
                "is_migration":          1,
                "cpf":                   client_identifier,
                "point_type":            point_type,
                "ncf_sale":              point[2] if point[2] else 0,
                "points":                point[8],
                "conversion_rate":       float(round(point[10], 4)) if point[10] else 0,
                "obs":                   point[11] if point[11] else "",
                "date_point":            str(point[5]),
                "point_expiration_date": str(point[6])
            })

        for cnpj in points_per_cnpj:
            try:
                if cnpj in points_per_cnpj and cnpj in stores_tokens:
                    result = post_points_to_queue(points_list=points_per_cnpj[cnpj], token=stores_tokens[cnpj], cnpj=cnpj, iterr=iterr)

                    if result is True:
                        return

                    elif result is False:
                        custom_add_to_retry_queue(self.monitor_name, points_per_cnpj[cnpj], cnpj, stores_tokens[cnpj])
                        logger.warning(f"Erro ao enviar o Lote {iterr}. #1")

                    else:
                        custom_add_to_retry_queue(self.monitor_name, points_per_cnpj[cnpj], cnpj, stores_tokens[cnpj])
                        logger.warning(f"Erro ao enviar o Lote {iterr}. #2")
                
                else:
                    logger.warning("Loja não foi encontrada no dicionário, registro ignorado.")

            except Exception:
                custom_add_to_retry_queue(self.monitor_name, points_per_cnpj[cnpj], cnpj, stores_tokens[cnpj])
                logger.warning(f"Erro ao enviar o Lote {iterr}. #3")

    def process_batch(self, iterr: int):
        offset = iterr * self.limit

        with self.semaphore_controller:
            conn   = None
            cursor = None

            try:
                # Obtendo conexao para uso
                conn   = self.db_pool.get_conn()
                cursor = conn.cursor()
                # Executa a Query
                users_points = self.get_points(offset=offset, cursor=cursor)
                
                try:
                    self.send_points(points_data=users_points, stores_tokens=self.stores_tokens_by_cnpj, iterr=iterr)

                except Exception as e:
                    logger.error(f"Erro ao cadastrar os Pontos, Lote OFFSET: {offset}. Motivo: {str(e)}.")

            except Exception as e:
                print(f"[Erro ao enviar o Lote, OFFSET: {offset}] ERRO: {e}")

            finally:
                # Fecha o Cursor
                if cursor:
                    cursor.close()
                
                # Retorna a conexão ao pool
                if conn:
                    self.db_pool.put_conn(conn)  

    def process(self):
        """
            Processa os Produtos cadastrados para Troca para envio à API.
        """
        if self.stores_with_points:
            logger.info(f"Foram encontradas {len(self.stores_with_points)} loja(s) com Pontos Ativos.")

            try:
                bearers_sended = []
                for store in self.stores_with_points:
                    try:
                        if store[2] not in bearers_sended:
                            # Removendo todos os pontos da OCI
                            if delete_all_oci_points(store[2]):
                                bearers_sended.append(store[2])
                                logger.info(f"Todos os pontos da OCI foram removidos com sucesso para o grupo {store[2]}.")

                            else:
                                logger.critical(f"Falha ao remover todos os pontos da OCI o grupo {store[2]}! Verifique a base de dados. #1")

                    except Exception as e:
                        logger.critical(f"Falha ao remover todos os pontos da OCI o grupo {store[2]}! Verifique a base de dados. #2 Motivo: {str(e)}")

                # Lockando a rotina para evitar execuções simultâneas do Monitor de Pontos
                insert_running_monitor(self.monitor_name)
                # Limpar o Banquinho SQLite
                delete_retry_by_monitor(self.monitor_name) # Deste Monitor
                delete_retry_by_monitor("points_monitor")  # Do monitor por 'tempo'
                # Limpar o banco de envios de Pontos no PostgreSQL
                self.__delete_points_to_send_to_connect()

                logger.info(f"Monitor {self.monitor_name} adicionado à lista de execução.")
                users_points_qtd = self.get_qtd_points()
                iteractions      = math.ceil(users_points_qtd[0][0] / self.limit)
                logger.info(f"{users_points_qtd[0][0]} registros (Pontos) encontrados.")
            
                if users_points_qtd[0][0] > 0:
                    print(f"Total de registros: {users_points_qtd[0][0]} | Serão enviados em {iteractions} lote(s) contendo {self.limit} registro(s) cada | Total de Threads: {self.workers}.")

                    with ThreadPoolExecutor(max_workers=self.workers) as executor:
                        futures = {executor.submit(self.process_batch, i): i for i in range(iteractions)}

                        for _ in tqdm(as_completed(futures), total=iteractions, desc="Processando lotes"):
                            pass

                    print("\n>>> Processo de Envios de Pontos (Carga Inicial) Finalizado.\n")
                    update_last_run(self.monitor_name)

            except Exception as e:
                logger.critical(f"Erro crítico no cadastro de pontos: {e}", exc_info=True)

            finally:
                delete_running_monitor(self.monitor_name)
                logger.info(f"Monitor {self.monitor_name} removido da lista de execução.")

        else:
            logger.info("Nenhuma loja configurada com Pontos.")
            