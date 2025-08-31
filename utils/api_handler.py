import json
import requests
from requests.exceptions import ReadTimeout, RequestException
from config.app_config import API_ENDPOINT, API_ENDPOINT_LOCAL, logger


def send_price_to_api(data: dict, token: str, cnpj: str | int) -> bool | str:
    """
    Envia os dados de preço para a API e verifica se a resposta indica sucesso.

    Parâmetros:spo
        data (dict): Dados do produto a serem enviados (ex: SKU, price, etc.).
        token (str): Token de autenticação para acesso à API.
        cnpj (str/int): CNPJ associado à requisição.

    Retornos:
        "UNCONTRACTED_MODULE" - Se a API retornar o código 402, indicando que o módulo não foi contratado.
        True - Se o envio for bem-sucedido (status 200 e código 200 na resposta).
        "PRODUCT_NOT_FOUND" - Se o SKU do produto não for encontrado na API.
        False - Se ocorrer qualquer outro erro ou exceção na conexão.
    """

    PRICE_ENDPOINT = f"{API_ENDPOINT}/management/v1.03/products"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "origem": "simsync",
        "cnpj": str(cnpj),
    }

    try:
        response = requests.patch(
            PRICE_ENDPOINT,
            json=[data],
            headers=headers,
            timeout=(30, 60),
        )
        response_data = response.json() if response.text else {}
        cod = response_data.get("cod")
        msg = response_data.get("msg", "Mensagem não disponível")
        sku = data.get("sku", "SKU_NÃO_INFORMADO")

        if cod == 402:
            logger.error(f"[PATCH] UNCONTRACTED_MODULE SKU {sku}: {msg}")
            return "UNCONTRACTED_MODULE"

        if response.status_code == 200 and cod == 200:
            logger.info(f"[PATCH] Sucesso SKU {sku}: {msg}")
            return True

        if cod == 201 and response_data.get("error"):
            error_descriptions = response_data["error"].get("description", [])
            sku_not_found_messages = [
                desc for desc in error_descriptions if "not found" in desc.lower()
            ]

            if sku_not_found_messages:
                logger.warning(f"[PATCH] PRODUCT_NOT_FOUND SKU {sku}")
                return "PRODUCT_NOT_FOUND"

    except (ReadTimeout, RequestException) as e:
        logger.error(f"[PATCH] Erro de conexão SKU {sku}: {e}", exc_info=True)
        return False
    except ValueError:
        text = getattr(response, "text", "")
        logger.error(f"[PATCH] JSON inválido SKU {sku}: {text!r}", exc_info=True)
        return False


def send_offers_to_api(
    offers_list: list, token: str, cnpj: str | int, retries: int = 3
) -> tuple[bool, dict]:
    """
    Envia uma lista (batelada) de ofertas para a API e verifica se a resposta indica sucesso.

    Parâmetros:
        offers_list (list): Lista de ofertas a serem enviadas.
        token (str): Token de autenticação.
        cnpj (str/int): CNPJ associado à requisição.
        retries (int): Número de tentativas em caso de erros de conexão.

    Retornos:
        (True, response_data) - Se o envio for bem-sucedido.
        (False, response_data) - Se houver erro ou se exceder as tentativas.
    """

    OFFERS_ENDPOINT = f"{API_ENDPOINT}/management/v1.04/offers"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "origem": "simsync",
        "cnpj": str(cnpj),
    }

    payload_json = json.dumps(offers_list, indent=4, ensure_ascii=False)
    logger.info(f"[OFFERS] Payload enviado:\n{payload_json}")

    attempt = 0
    response_data = {}
    while attempt < retries:
        try:
            response = requests.post(
                OFFERS_ENDPOINT,
                json=offers_list,
                headers=headers,
                timeout=(30, 60),
            )
            data = response.json() if response.text else {}
            cod = data.get("cod")
            msg = data.get("msg", "Mensagem não disponível")
            msg = response_data.get("msg", "Mensagem não disponível")
            if response.status_code == 200 and cod == 200:
                logger.info(
                    f"[OFFERS] Sucesso: {len(offers_list)} ofertas enviadas. Mensagem: {msg}"
                )
                return True, response_data

            logger.error(
                f"[OFFERS] Falha status {response.status_code} (cod {cod}): {msg} | Response: {response.text}"
            )
            return False, data

        except (ReadTimeout, RequestException) as e:
            attempt += 1
            logger.error(
                f"[OFFERS] Erro de conexão (tentativa {attempt}): {e}", exc_info=True
            )
            if attempt >= retries:
                logger.error(
                    f"[OFFERS] Número máximo de tentativas ({retries}) atingido."
                )
                break

    return False, {}


def get_image_hash(sku: str, barcode: str, token: str, cnpj: str | int) -> str | None:
    """
    Chama o endpoint da API para obter o imghash do produto.

    Parâmetros:
        sku (str): SKU do produto.
        barcode (str): Código de barras do produto.
        token (str): Token de autenticação.
        cnpj (str/int): CNPJ associado à requisição.

    Retornos:
        O imghash se obtido com sucesso; caso contrário, retorna None.
    """

    IMAGE_ENDPOINT = (
        f"{API_ENDPOINT}/management/v1.00/image/offer/product/{sku}/{barcode}"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "cnpj": str(cnpj),
    }
    try:
        response = requests.get(IMAGE_ENDPOINT, headers=headers, timeout=(30, 60))
        response_data = response.json() if response.text else {}
        cod = response_data.get("cod")
        if cod == 100:
            imghash = response_data.get("return", {}).get("imghash")
            logger.info(f"[GET IMAGE] Sucesso SKU {sku}: imghash={imghash}")
            return imghash
        msg = response_data.get("msg", "Mensagem não disponível")
        logger.error(f"[GET IMAGE] Falha SKU {sku}: cod {cod}, msg: {msg}")
        return None

    except (ReadTimeout, RequestException) as e:
        logger.error(f"[GET IMAGE] Erro de conexão SKU {sku}: {e}", exc_info=True)
        return None

    except ValueError:
        text = getattr(response, "text", "")
        logger.error(f"[GET IMAGE] JSON inválido SKU {sku}: {text!r}", exc_info=True)
        return None


def send_product_to_api(
    products_list: list[dict], token: str, cnpj: str | int
) -> tuple[bool, dict]:
    """
    Tenta atualizar um produto na API (PATCH). Se não existir, retorna "PRODUCT_NOT_FOUND",
    ou "UNCONTRACTED_MODULE" se módulo não contratado. Retorna True em sucesso e False em erro.
    """
    PRODUCTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.03/products"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "origem": "simsync",
        "cnpj": str(cnpj),
    }

    try:
        resp = requests.patch(
            PRODUCTS_ENDPOINT, json=products_list, headers=headers, timeout=(30, 60)
        )
        data = resp.json() if resp.text else {}
        cod = data.get("cod")
        msg = data.get("msg", "Mensagem não disponível")

        if cod == 402:
            logger.error(f"[PATCH] UNCONTRACTED_MODULE SKU: {msg}")
            return "UNCONTRACTED_MODULE"

        if resp.status_code == 200 and cod == 200:
            logger.info(f"[PATCH] Sucesso SKU")
            return True

        # verificação de SKU não encontrado
        if cod == 201 and data.get("error"):
            descs = data["error"].get("description", [])
            if any("not found" in d.lower() for d in descs):
                logger.warning(f"[PATCH] PRODUCT_NOT_FOUND SKU")
                return "PRODUCT_NOT_FOUND"

        logger.error(f"[PATCH] Falha SKU: {msg}")
        return False

    except (RequestException, ReadTimeout) as e:
        logger.error(f"[PATCH] Erro de conexão SKU: {e}", exc_info=True)
        return False
    except ValueError:
        logger.error(f"[PATCH] JSON inválido SKU: {resp.text!r}")
        return False


def create_product_in_api(
    products_list: list[dict], token: str, cnpj: str | int
) -> tuple[bool, dict]:
    """
    Tenta criar um produto na API (POST). Retorna True se criado,
    "PRICE_ZERO_IGNORED" se preço zero, e False em outros erros.
    """
    PRODUCTS_ENDPOINT = f"{API_ENDPOINT}/management/v1.03/products"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "origem": "simsync",
        "cnpj": str(cnpj),
    }

    data: dict = {}
    try:
        resp = requests.post(
            PRODUCTS_ENDPOINT, json=products_list, headers=headers, timeout=(30, 60)
        )
        data = resp.json() if resp.text else {}
        cod = data.get("cod")
        msg = data.get("msg", "")

        if resp.status_code == 200 and cod == 200:
            logger.info(f"[POST] Produtos inseridos")
            return True, data

        logger.error(f"[POST] Falha ao inserir produtos: {msg or resp.text}")
        return False, data

    except (RequestException, ReadTimeout) as e:
        logger.error(f"[POST] Erro de conexão: {e}", exc_info=True)
        return False, data
    except ValueError:
        logger.error(f"[POST] JSON inválido: {resp.text!r}")
        return False, {}
