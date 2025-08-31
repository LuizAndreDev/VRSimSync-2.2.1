import json
import requests
from requests.exceptions import ReadTimeout, RequestException
from config.app_config import API_ENDPOINT, API_ENDPOINT_LOCAL, logger

def send_metric_to_api(tokens: list, monitor_name: str):
    """
        Envia a métrica do monitor para a API
    """
    METRIC_ENDPOINT = f"{API_ENDPOINT}/metrics/v1.00/simsync/monitors"
    
    token_already_sent = []
    for token in tokens:
        headers = {
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {token}",
            "origem":        "simsync"
        }

        try:
            if token not in token_already_sent:
                with requests.post(
                    METRIC_ENDPOINT, 
                    json={
                        "monitor_name": monitor_name
                    },
                    headers=headers,
                    timeout=20,
                ) as response:
                    token_already_sent.append(token)

        except Exception as e:
            logger.info(f"[POST] Erro ao tentar atualizar ultimo envio do monitor {monitor_name} na OCI, token: {token}. {str(e)}")
            return False