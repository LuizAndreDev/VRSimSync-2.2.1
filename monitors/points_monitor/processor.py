from config.app_config import logger
from config.db_config import get_connection, pooled_connection
from config.persistence import (
    check_running_monitor,
    update_last_run,
    custom_add_to_retry_queue,
    custom_check_retry_points_queue
)
from utils.api_points_handler import post_points_to_queue
from utils.api_metrics_handler import send_metric_to_api


class PointsMonitor:
    def __init__(self):
        self.monitor_name = "points_monitor"
        # Lojas com Pontos Ativos
        self.stores_with_points    = self.get_stores_with_points_enabled()
        # Converte as Lojas para Dicionario por CNPJ
        self.stores_tokens_by_cnpj = self.__convert_stores_to_dict()
        # Controla o Status de Envio (True, False) para evitar duplicidade (Singleton)
        self.routine_in_use = False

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
            "remocao_gasto":   7   # Master removeu alguma informação dos Gastos do usuário 
        }

        try:
            return point_type_dict[point_type]
        
        except Exception:
            return 3  # Padrao Cancelado para não ter impacto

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

    def delete_point_after_send(self, point_id: int):
        """
            Remove registros após envio da tabela 'connect.simsyncpontos'
        """

        query = """
            DELETE FROM 
                connect.simsyncpontos
            WHERE
                id = %s;
        """

        try:
            with pooled_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query, (point_id,))  
                conn.commit()  

        except Exception as e:
            logger.error(f"Erro ao deletar ponto do banco: {e}")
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

    def get_points(self):
        """
            Consulta no Database da VR obtendo o histórico dos Pontos.
        """

        query = """
            SELECT
                id,
                id_retaguarda,
                id_transacao,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao,
                id_troca_retaguarda
            FROM
                connect.simsyncpontos
            LIMIT
                400;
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

    def checking_retry_before_send(self, point_data: dict):
        return custom_check_retry_points_queue(monitor_name=self.monitor_name, cnpj=point_data[4], keys_validator={
            "management_id": point_data[1]
            },
            is_payload_list=True
        )

    def send_point(self, point_data):
        """
            Função para preparar os envios para a API
        """

        # Verifica se existe algum registro para ser enviado antes na fila de Retry (para evitar erros)
        if self.checking_retry_before_send(point_data=point_data):
            return False

        point_type = self.__get_point_type(point_type=point_data[5])
        client_identifier = str(point_data[0])

        if len(client_identifier) <= 11:
            client_identifier = client_identifier.zfill(3)
        else:
            client_identifier = client_identifier.zfill(3)

        point_payload = [{
            "transaction_id":        point_data[2],
            "management_id":         point_data[1],
            "management_trade_id":   point_data[12],
            "is_migration":          0,
            "cpf":                   point_data[3],
            "point_type":            point_type,
            "ncf_sale":              point_data[6] if point_data[6] else 0,
            "points":                point_data[7],
            "conversion_rate":       float(round(point_data[8], 4)),
            "obs":                   point_data[9] if point_data[9] else "",
            "date_point":            str(point_data[10]),
            "point_expiration_date": str(point_data[11])
        }]

        try:
            if point_data[4] in self.stores_tokens_by_cnpj:
                result = post_points_to_queue(
                    points_list=point_payload, 
                    token=self.stores_tokens_by_cnpj[point_data[4]], 
                    cnpj=point_data[4], 
                    iterr="no iterr."
                )

                if result is True:
                    return True

                elif result is False:
                    custom_add_to_retry_queue(self.monitor_name, point_payload, point_data[4], self.stores_tokens_by_cnpj[point_data[4]])
                    logger.warning(f"Erro ao enviar pontos. #1")
                    return True

                else:
                    custom_add_to_retry_queue(self.monitor_name, point_payload, point_data[4], self.stores_tokens_by_cnpj[point_data[4]])
                    logger.warning(f"Erro ao enviar pontos. #2")
                    return True
            
            else:
                logger.warning(f"Token da Loja {point_data[4]} não encontrada no processo de envio de Pontos [IGNORADA].")
                return True

        except Exception:
            custom_add_to_retry_queue(self.monitor_name, point_payload, point_data[4], self.stores_tokens_by_cnpj[point_data[4]])
            logger.warning(f"Erro ao enviar o pontos. #3")   
            return True

    def process(self):
        """
            Processa os Produtos cadastrados para Troca para envio à API.
        """
        try:
            if not self.routine_in_use:
                try:
                    if check_running_monitor("points_monitor_ondemand"):
                        logger.info(f"A carga de Pontos está em execução, aguardando finalização...")
                        return

                    if not self.stores_with_points:
                        logger.info("Nenhuma loja configurada com Pontos.")
                        return

                    users_points = self.get_points()

                    logger.info(f"{len(users_points)} registros (Pontos) encontrados.")
                
                    if len(users_points) > 0:
                        print(f"> Iniciando os Envios dos Pontos.")

                        for user_point in users_points:
                            if check_running_monitor("points_monitor_ondemand"):
                                logger.info(f"A carga de Pontos está em execução, encerrando o fluxo...")
                                return
                            
                            can_delete = False

                            try:
                                can_delete = self.send_point(point_data=user_point)
                            
                            except Exception as e:
                                logger.critical(f"Houve um erro ao enviar os pontos id: {user_point[1]}, motivo: {str(e)}")
                            
                            finally:
                                if can_delete:
                                    self.delete_point_after_send(point_id=user_point[0])

                        print("\n> Envios de Pontos finalizado.\n")
                    
                    update_last_run(self.monitor_name)

                    # Registrando o ultimo envio do Monitor para a OCI
                    try:
                        token_list = [str(self.stores_tokens_by_cnpj[store]) for store in self.stores_tokens_by_cnpj]
                        send_metric_to_api(tokens=token_list, monitor_name=self.monitor_name)
                        
                    except Exception:
                        pass
                
                except Exception as e:
                    logger.critical(f"Houve algum problema ao enviar os pontos, {str(e)}")
                
                finally:
                    self.routine_in_use = False

            else:
                logger.info("A rotina ainda está enviando dados anteriores, aguardando..")

        except Exception as e:
            logger.critical(f"Erro crítico no cadastro de pontos: {e}", exc_info=True)
