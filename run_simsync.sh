#!/bin/bash

CONTAINER_NAME="simsync"
COMPOSE_FILE="docker-compose.yml"

echo "[INFO] Verificando se o Docker está instalado..."
if ! command -v docker &> /dev/null; then
    echo "[ERROR] Docker não está instalado! Instale o Docker para continuar."
    exit 1
fi

echo "[INFO] Verificando se o Docker está rodando..."
if (! docker stats --no-stream &> /dev/null); then
    echo "[ERROR] O serviço do Docker não está rodando. Inicie o Docker e tente novamente."
    exit 1
fi

echo "[INFO] Tentando iniciar o container com 'docker compose'..."
if docker compose up -d --build; then
    echo "[INFO] Container iniciado com 'docker compose'."
else
    echo "[WARN] 'docker compose' falhou. Tentando com 'docker-compose'..."

    # Verifica se a primeira linha do docker-compose.yml contém 'version:'
    FIRST_LINE=$(head -n 1 "$COMPOSE_FILE" 2>/dev/null)
    if [[ "$FIRST_LINE" != version:* ]]; then
        echo "[INFO] Adicionando 'version: \"3.8\"' ao arquivo $COMPOSE_FILE..."
        sed -i '1s/^/version: "3.8"\n/' "$COMPOSE_FILE"
    fi

    if docker-compose up -d --build; then
        echo "[INFO] Container iniciado com 'docker-compose'."
    else
        echo "[ERROR] Falha ao iniciar o container com 'docker compose' ou 'docker-compose'."
        exit 1
    fi
fi

# Aguarda um pouco para o container subir corretamente
echo "[INFO] Aguardando inicialização do container..."
sleep 5

# Verifica se o container está rodando corretamente
if [ "$(docker ps -q -f name=${CONTAINER_NAME})" ]; then
    echo "[INFO] O container '${CONTAINER_NAME}' está rodando corretamente!"
    echo "[INFO] Logs do container (pressione CTRL+C para sair):"
    docker logs -f ${CONTAINER_NAME}
else
    echo "[ERROR] O container '${CONTAINER_NAME}' falhou ao iniciar. Verifique os logs para mais informações."
    docker logs ${CONTAINER_NAME}
    exit 1
fi