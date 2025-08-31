import time
import schedule
import argparse
from config.persistence import init_persistence
from monitors.points_products_monitor.processor_ondemand import PointsProductsMonitorOnDemand
from monitors.price_monitor.processor import PriceMonitor
from monitors.points_products_monitor.processor import PointsProductsMonitor
from monitors.points_monitor.processor_ondemand import PointsMonitorOnDemand
from monitors.points_monitor.processor import PointsMonitor
from monitors.offers_monitor.processor import OffersMonitor
from monitors.products_monitor.processor import ProductsMonitor
from monitors.products_monitor.processor_ondemand import ProductsMonitorOnDemand
from monitors.products_monitor.processor import ProductsMonitor
from config.app_config import MONITOR_INTERVAL, MONITOR_POINTS_INTERVAL, RETRY_INTERVAL, logger
from utils.retry_processor import RetryProcessor
from config.db_config import create_indexes, create_triggers


def main():
    parser = argparse.ArgumentParser(description="Sistema de Monitoramento")

    parser.add_argument(
        "--offers", action="store_true", help="Executa o OffersMonitor on-demand"
    )
    parser.add_argument(
        "--products", action="store_true", help="Executa o ProductsMonitor on-demand"
    )
    parser.add_argument(
        "--store-id",
        default="1",
        type=lambda s: [int(x) for x in s.split(",") if x.strip().isdigit()],
        help="lista de IDs de loja, ex: 1,2,3",
    )

    parser.add_argument("--crmproducts", action="store_true", help="Executa o PointsProductsMonitor manualmente")
    parser.add_argument("--crmpoints", action="store_true", help="Executa o PointsMonitor manualmente")
    parser.add_argument('--workers', type=int, default=30, help='Número de workers')
    parser.add_argument('--limit', type=int, default=100, help='Limite de registros para processar')
    

    args = parser.parse_args()

    # Inicialização de persistência, índices e triggers
    init_persistence()
    logger.info("Persistência inicializada.")
    create_indexes()
    create_triggers()

    # Modo on-demand: se passou --offers ou --products
    if args.offers or args.products or args.crmproducts or args.crmpoints:
        if args.offers:
            logger.info("Executando OffersMonitor on-demand...")
            OffersMonitor().process()

        if args.products:
            if not args.store_id:
                parser.error(
                    "Para --products, você deve informar --store-id=ID1,ID2,..."
                )
            for loja in args.store_id:
                logger.info("Executando ProductsMonitor on-demand para loja: %s", loja)
                ProductsMonitorOnDemand().process(loja)

        if args.crmproducts:
            logger.info("Executando ProductsPointsMonitor on-demand...")
            PointsProductsMonitorOnDemand().process()

        if args.crmpoints:
            if args.limit > 500 or args.limit == 0:
                logger.critical("O número de --limit não pode exceder 500 ou ser igual a 0.")
                raise Exception("O número de --limit não pode exceder 500 ou ser igual a 0.")
            
            if args.workers == 0:
                logger.critical("O número de --workers não pode ser igual a 0.")
                raise Exception("O número de --workers não pode ser igual a 0.")
            
            logger.info("Executando PointsMonitor on-demand...")
            PointsMonitorOnDemand(workers=args.workers, limit=args.limit).process()
        
        logger.info("Execução on-demand concluída. Encerrando.")
        return

    # ---------------------------------------------------------------------
    # Modo agendado (daemon): roda periodicamente cada monitor

    price_monitor = PriceMonitor()
    logger.info("Monitor de preços inicializado.")

    # Monitor de Pontos (Produtos)
    points_products_monitor = PointsProductsMonitor()
    logger.info("Monitor de Pontos Produtos inicializado.")

    product_monitor = ProductsMonitor()
    logger.info("Monitor de produto (agendado) inicializado.")

    points_monitor = PointsMonitor()
    logger.info("Monitor de Pontos inicializado.")

    retry_processor = RetryProcessor()
    logger.info("Reprocessamento de retries inicializado.")

    schedule.every(MONITOR_INTERVAL).seconds.do(price_monitor.process)
    schedule.every(MONITOR_INTERVAL).seconds.do(product_monitor.process)
    schedule.every(MONITOR_INTERVAL).seconds.do(points_products_monitor.process)
    schedule.every(MONITOR_POINTS_INTERVAL).seconds.do(points_monitor.process)
    schedule.every(RETRY_INTERVAL).seconds.do(retry_processor.process_retries)

    logger.info(
        "Sistema de monitoramento inicializado. Aguardando execução das rotinas..."
    )

    try:
        while True:
            schedule.run_pending()
            time.sleep(1)
    except KeyboardInterrupt:
        logger.warning("Encerrando sistema de monitoramento manualmente...")
    except Exception as e:
        logger.critical(f"Erro crítico no loop principal: {e}", exc_info=True)


if __name__ == "__main__":
    main()
