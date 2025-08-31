import json
import requests
from requests.exceptions import ReadTimeout, RequestException
from config.app_config import API_ENDPOINT, API_ENDPOINT_LOCAL, logger

# ----------------------------------------------------------------------------
# Rotina de Ativação do Modulo de Pontos

def post_setup_points_to_store_api(token:str, cnpj: str):
    """
        Habilita o Programa de Pontos para a loja na API
    """
    SETUP_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/setup"
    cnpj = str(cnpj).zfill(14)

    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.post(
            SETUP_POINTS_ENDPOINT,
            json={},
            headers=headers,
            timeout=20,
        )
        
        response_data = response.json()
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 402:
            logger.error(f"[POST] Erro ao habilitar modulo de Pontos: {msg}")
            return "PONTOS_SETUP_ERROR_1"

        if response.status_code == 200 and response_data.get("cod") == 200:
            return True

        if response_data.get("cod") == 201 and response_data.get("error"):
            errors = response_data["error"].get("description", [])
            logger.error(f"[POST] Erro ao habilitar modulo de Pontos: {errors}")
            return "PONTOS_SETUP_ERROR_2"

        logger.error(f"[POST] Falha ao habilitar modulo de Pontos: {msg}")
        return False

    except Exception as e:
        logger.error(f"[POST] Erro de conexão realizar a ativacao do modulo de Pontos: {e}")
        return False

def delete_setup_points_to_store_api(token:str, cnpj: str):
    """
        Habilita o Programa de Pontos para a loja na API
    """
    SETUP_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/setup"
    cnpj = str(cnpj).zfill(14)

    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.delete(
            SETUP_POINTS_ENDPOINT,
            json={},
            headers=headers,
            timeout=20,
        )
        
        response_data = response.json()
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 403:
            logger.error(f"[DELETE] Erro ao desabilitar modulo de Pontos: {msg}")
            return "PONTOS_SETUP_ERROR_1"

        if response.status_code == 200 and response_data.get("cod") == 300:
            return True

        logger.error(f"[DELETE] Falha ao desabilitar modulo de Pontos: {msg}")
        return False

    except Exception as e:
        logger.error(f"[DELETE] Erro de conexão realizar a inativacao do modulo de Pontos: {e}")
        return False

# ----------------------------------------------------------------------------
# Rotina de Produtos Pontos

def post_product_points_to_api(product_data, token, cnpj):
    """
        Realiza o Cadastro de um Produto para troca na API

        Parâmetros:
            product_data (dict): Dados do produto.
            token (str): Token de autenticação.
            cnpj (str/int): CNPJ associado à requisição.

        Retornos:
            True  - Se o cadastro for bem-sucedido.
            False - Em caso de falhas ou erros na atualização.
    """

    PRODUCTS_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/product"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.post(
            PRODUCTS_POINTS_ENDPOINT,
            json=product_data,
            headers=headers,
            timeout=20,
        )
        
        response_data = response.json()
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 402:
            logger.error(f"[POST] Erro para SKU {sku}: {msg}")
            return "PRODDUCT_POINT_POST_ERROR"

        if response.status_code == 200 and response_data.get("cod") == 200:
            return True

        if response_data.get("cod") == 201 and response_data.get("error"):
            errors = response_data["error"].get("description", [])
            logger.error(f"[POST] Erro para SKU {sku}: {errors}")
            return "PRODDUCT_POINT_POST_ERROR"

        logger.error(f"[POST] Falha ao cadastrar SKU {sku}: {msg}")
        return False

    except Exception as e:
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        logger.error(f"[POST] Erro de conexão ao cadastrar SKU {sku}: {e}")
        return False

def post_individual_product_points_to_api(product_data, token, cnpj):
    """
        Realiza o Cadastro de um Produto para troca na API

        Parâmetros:
            product_data (dict): Dados do produto.
            token (str): Token de autenticação.
            cnpj (str/int): CNPJ associado à requisição.

        Retornos:
            True  - Se o cadastro for bem-sucedido.
            False - Em caso de falhas ou erros na atualização.
    """

    PRODUCTS_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/product"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.post(
            PRODUCTS_POINTS_ENDPOINT,
            json={
                **product_data,
                "stores": [cnpj]
            },
            headers=headers,
            timeout=20,
        )

        response_data = response.json()
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 402:
            logger.error(f"[POST] Erro para SKU {sku}: {msg}")
            return False

        if response.status_code == 200 and response_data.get("cod") == 200:
            return True

        if response_data.get("cod") == 201 and response_data.get("error"):
            errors = response_data["error"].get("description", [])
            logger.error(f"[POST] Erro para SKU {sku}: {errors}")
            return False

        logger.error(f"[POST] Falha ao cadastrar SKU {sku}: {msg}")
        return False

    except Exception as e:
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        logger.error(f"[POST] Erro de conexão ao cadastrar SKU {sku}: {e}")
        return False

def put_individual_product_points_to_api(product_data, token, cnpj):
    """
        Atualiza o Cadastro de um Produto para troca na API

        Parâmetros:
            product_data (dict): Dados do produto.
            token (str): Token de autenticação.
            cnpj (str/int): CNPJ associado à requisição.

        Retornos:
            True  - Se o cadastro for bem-sucedido.
            False - Em caso de falhas ou erros na atualização.
    """

    PRODUCTS_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/product"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.put(
            PRODUCTS_POINTS_ENDPOINT,
            json=product_data,
            headers=headers,
            timeout=20,
        )
        
        response_data = response.json()
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 402:
            logger.error(f"[PUT] Erro para SKU {sku}: {msg}")
            return "PRODDUCT_PUT_ERROR_1"

        if response.status_code == 200 and response_data.get("cod") == 200:
            return True

        if response_data.get("cod") == 201 and response_data.get("error"):
            errors = response_data["error"].get("description", [])
            logger.error(f"[PUT] Erro para SKU {sku}: {errors}")
            return "PRODDUCT_PUT_ERROR_2"

        logger.error(f"[PUT] Falha ao atualizar SKU {sku}: {msg}")
        return False

    except Exception as e:
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        logger.error(f"[PUT] Erro de conexão ao atualizar SKU {sku}: {e}")
        return False

def delete_individual_product_points_to_api(product_data, token, cnpj):
    """
        Deleta o Cadastro de um Produto para troca na API

        Parâmetros:
            product_data (dict): Dados do produto.
            token (str): Token de autenticação.
            cnpj (str/int): CNPJ associado à requisição.

        Retornos:
            True  - Se o cadastro for bem-sucedido.
            False - Em caso de falhas ou erros na atualização.
    """

    PRODUCTS_POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/vr/product"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.delete(
            PRODUCTS_POINTS_ENDPOINT,
            json={
                "product_skus": [product_data["sku"]]
            },
            headers=headers,
            timeout=20,
        )
        
        response_data = response.json()
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        msg = response_data.get("msg", "Mensagem não disponível")

        if response_data.get("cod") == 403:
            logger.error(f"[DELETE] Erro para SKU {sku}: PRODDUCT_DELETE_ERROR_1 - {msg}")
            return False

        if response.status_code == 200 and response_data.get("cod") == 300:
            return True

        if response_data.get("cod") == 403 and response_data.get("error"):
            errors = response_data["error"].get("description", [])
            logger.error(f"[DELETE] Erro para SKU {sku}: PRODDUCT_DELETE_ERROR_2 - {msg}")
            return False

        logger.error(f"[DELETE] Falha ao deletar SKU {sku}: {msg}")
        return False

    except Exception as e:
        sku = product_data.get("sku",  "SKU_NÃO_INFORMADO")
        logger.error(f"[DELETE] Erro de conexão ao deletar SKU {sku}: {e}")
        return False

# ----------------------------------------------------------------------------
# Rotina de Pontos

def post_points_to_queue(points_list, token, cnpj, iterr):
    """
        Envia um Lote de Pontos para o Cadastro na OCI
    """

    POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/crmpoints/queue/stored/points"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync",
        "cnpj":          str(cnpj),
    }

    try:
        response = requests.post(
            POINTS_ENDPOINT,
            json=points_list,
            headers=headers,
            timeout=300,
        )

        response_data = response.json()

        if response_data.get("cod") == 402:
            logger.error(f"[POST] Erro envio do Lote {iterr}. #1")
            return False

        if response.status_code == 200 and response_data.get("cod") == 200:
            return True

        if response_data.get("cod") == 201 and response_data.get("error"):
            # errors = response_data["error"].get("description", [])
            logger.error(f"[POST] Erro envio do Lote {iterr}. #2")
            return False

        logger.error(f"[POST] Erro envio do Lote {iterr}. #3")
        return False

    except Exception as e:
        logger.error(f"[POST] Erro envio do Lote {iterr}, motivo: {str(e)}. #4")


def delete_all_oci_points(token):
    """
        Deleta Todos os Pontos do Grupo na OCI
    """

    POINTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.00/removeAllPoints"
    headers = {
        "Content-Type":  "application/json",
        "Authorization": f"Bearer {token}",
        "origem":        "simsync"
    }

    try:
        response = requests.delete(
            POINTS_ENDPOINT,
            json={},
            headers=headers,
            timeout=300,
        )

        response_data = response.json()

        if response_data.get("cod") == 403:
            logger.error(f"[DELETE] Erro ao deletar todos os pontos: {response_data.get('msg', 'Mensagem não disponível')}")
            return False

        if response.status_code == 200 and response_data.get("cod") == 300:
            return True

        if response_data.get("cod") == 301 and response_data.get("error"):
            # errors = response_data["error"].get("description", [])
            logger.error(f"[DELETE] Erro ao deletar todos os pontos: {response_data.get('msg', 'Mensagem não disponível')}")
            return False

        logger.error(f"[DELETE] Erro ao deletar todos os pontos: {response_data.get('msg', 'Mensagem não disponível')}")
        return False

    except Exception as e:
        logger.error(f"[DELETE] Erro ao deletar todos os pontos: {str(e)}")
        return False

