def pontos_migrations_query():
    return [
        # Tabela de Registros de Alterações Produtos Pontos
        """
        CREATE TABLE IF NOT EXISTS connect.produtopontosconnect (
            id SERIAL PRIMARY KEY,
            id_produto INTEGER NOT NULL,
            pontos INTEGER NOT NULL,
            situacao INTEGER NOT NULL,
            observacao VARCHAR(200) NOT NULL,
            transaction_type VARCHAR(15) NOT NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now()
        );
        """,

        # Função de insert
        """
        CREATE OR REPLACE FUNCTION ftrg_produtopontosconnect_after_insert()
        RETURNS TRIGGER AS $$
        BEGIN

            INSERT INTO 
                connect.produtopontosconnect
            (
                id_produto,
                pontos,
                situacao,
                observacao,
                transaction_type
            )
            VALUES 
            (
                NEW.id_produto, 
                NEW.pontos, 
                NEW.id_situacaocadastro, 
                NEW.observacao, 
                'insert'
            );
            RETURN NEW;

        END;
        $$ LANGUAGE plpgsql;
        """,

        # Trigger de insert
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'produtopontosconnect_after_insert'
            ) THEN
                CREATE TRIGGER 
                    produtopontosconnect_after_insert
                AFTER INSERT ON 
                    pdv.produtopontuacao
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_produtopontosconnect_after_insert();
            END IF;
        END;
        $$;
        """,

        # Função de update
        """
        CREATE OR REPLACE FUNCTION ftrg_produtopontoconnect_after_update()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO 
                connect.produtopontosconnect
            (
                id_produto,
                pontos,
                situacao,
                observacao,
                transaction_type
            )
            VALUES 
            (
                NEW.id_produto, 
                NEW.pontos, 
                NEW.id_situacaocadastro, 
                NEW.observacao, 
                'update'
            );
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,

        # Trigger de update
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'produtopontoconnect_after_update'
            ) THEN
                CREATE TRIGGER 
                    produtopontoconnect_after_update
                AFTER UPDATE ON 
                    pdv.produtopontuacao
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_produtopontoconnect_after_update();
            END IF;
        END;
        $$;
        """,


        """
        CREATE TABLE IF NOT EXISTS connect.simsyncpontos (
            id SERIAL PRIMARY KEY,
            id_retaguarda INTEGER,
            id_troca_retaguarda INTEGER,
            id_transacao INTEGER,
            identificador_usuario VARCHAR(20),
            cnpj_loja VARCHAR(20),
            tipo_ponto VARCHAR(20),
            num_cupom INTEGER,
            pontos INTEGER,
            tx_conversao NUMERIC,
            observacao TEXT,
            dt_ponto DATE,
            dt_expiracao DATE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now()
        );
        """,
        # Funções para as Triggers de Programa de Pontos (Vendas / Atualizacao)
        # Função de insert
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocao_after_insert()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO connect.simsyncpontos (
                id_retaguarda,
                id_transacao,
                id_troca_retaguarda,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao
            )
            SELECT
                vpp.id,
                COALESCE(vpp.id_venda, 0) AS venda_id,
                0,
                vpp.cnpj AS identificador_cliente,
                LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                'entrada' AS tipo_movimento,
                vpp.numerocupom,
                vpp.pontos,
                vpp.valor AS tx_conversao,
                NULL AS observacao,
                vpp.datacompra,
                vpp.dataexpiracao
            FROM 
                pdv.vendapromocaopontuacao vpp
            INNER JOIN 
                public.loja loja ON vpp.id_loja = loja.id
            INNER JOIN 
                public.fornecedor fornecedor ON loja.id_fornecedor = fornecedor.id
            WHERE 
                vpp.cnpj > 0
                AND vpp.numerocupom > 0
                AND vpp.pontos > 0
                AND vpp.id = NEW.id;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        # Função de Update 
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocao_after_update()
        RETURNS TRIGGER AS $$
        BEGIN
            -- Validando Individualmente se foram feitas mudancas nos campos antes de salvar
            -- Pq a base sempre 'Salva' ao apertar o botao e gera gatilho
            IF ROW(NEW.pontos, NEW.cnpj, NEW.datacompra, NEW.dataexpiracao, NEW.numerocupom, NEW.id_situacaopromocaopontuacao)
               IS DISTINCT FROM
               ROW(OLD.pontos, OLD.cnpj, OLD.datacompra, OLD.dataexpiracao, OLD.numerocupom, OLD.id_situacaopromocaopontuacao) 
            THEN

                INSERT INTO connect.simsyncpontos (
                    id_retaguarda,
                    id_transacao,
                    id_troca_retaguarda,
                    identificador_usuario,
                    cnpj_loja,
                    tipo_ponto,
                    num_cupom,
                    pontos,
                    tx_conversao,
                    observacao,
                    dt_ponto,
                    dt_expiracao
                )
                SELECT
                    vpp.id,
                    COALESCE(vpp.id_venda, 0) AS venda_id,
                    0,
                    vpp.cnpj AS identificador_cliente,
                    LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                    CASE 
                        WHEN NEW.id_situacaopromocaopontuacao = 0 THEN 'expirado'
                        WHEN NEW.id_situacaopromocaopontuacao = 2 THEN 'cancelado'
                        WHEN NEW.id_situacaopromocaopontuacao = 3 THEN 'baixado'
                        ELSE 'alteracao'
                    END AS tipo_ponto,
                    vpp.numerocupom,
                    vpp.pontos,
                    vpp.valor AS tx_conversao,
                    NULL AS observacao,
                    vpp.datacompra,
                    vpp.dataexpiracao
                FROM 
                    pdv.vendapromocaopontuacao vpp
                INNER JOIN 
                    public.loja loja ON vpp.id_loja = loja.id
                INNER JOIN 
                    public.fornecedor fornecedor ON loja.id_fornecedor = fornecedor.id
                WHERE 
                    vpp.cnpj > 0
                    AND vpp.numerocupom > 0
                    AND vpp.pontos > 0
                    AND vpp.id = NEW.id;

            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        # Função de Delete
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocao_after_delete()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO connect.simsyncpontos (
                id_retaguarda,
                id_transacao,
                id_troca_retaguarda,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao
            )
            SELECT
                OLD.id,
                COALESCE(OLD.id_venda, 0) AS venda_id,
                0,
                OLD.cnpj AS identificador_cliente,
                LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                'remocao' AS tipo_ponto,
                OLD.numerocupom,
                OLD.pontos,
                OLD.valor AS tx_conversao,
                NULL AS observacao,
                OLD.datacompra,
                OLD.dataexpiracao
            FROM 
                public.loja loja
            INNER JOIN 
                public.fornecedor fornecedor 
            ON 
                loja.id_fornecedor = fornecedor.id
            WHERE 
                loja.id = OLD.id_loja;

            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """,        
        # Funções para as Triggers de Programa de Pontos (Trocas / Gastos)
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocaoitem_after_insert()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO connect.simsyncpontos (
                id_retaguarda,
                id_troca_retaguarda,
                id_transacao,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao
            )
            SELECT
                vpp.id,
                NEW.id,
                COALESCE(vpp.id_venda, 0) AS venda_id,
                vpp.cnpj AS identificador_cliente,
                LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                'saida' AS tipo_movimento,
                NULL AS numerocupom,
                vpi.pontos AS pontos,
                vpp.valor AS tx_conversao,
                vpi.observacao,
                vpi.databaixa AS datacompra,
                NULL AS dataexpiracao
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
            WHERE
                vpi.id = NEW.id;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocaoitem_after_update()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO connect.simsyncpontos (
                id_retaguarda,
                id_troca_retaguarda,
                id_transacao,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao
            )
            SELECT
                vpp.id,
                NEW.id,
                COALESCE(vpp.id_venda, 0) AS venda_id,
                vpp.cnpj AS identificador_cliente,
                LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                'alteracao_gasto' AS tipo_movimento,
                NULL AS numerocupom,
                vpi.pontos AS pontos,
                vpp.valor AS tx_conversao,
                vpi.observacao,
                vpi.databaixa AS datacompra,
                NULL AS dataexpiracao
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
            WHERE
                vpi.id = NEW.id;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        """
        CREATE OR REPLACE FUNCTION ftrg_simsync_vendapromocaoitem_after_delete()
        RETURNS TRIGGER AS $$
        BEGIN
            INSERT INTO connect.simsyncpontos (
                id_retaguarda,
                id_troca_retaguarda,
                id_transacao,
                identificador_usuario,
                cnpj_loja,
                tipo_ponto,
                num_cupom,
                pontos,
                tx_conversao,
                observacao,
                dt_ponto,
                dt_expiracao
            )
            SELECT
                vpp.id,
                OLD.id,
                COALESCE(vpp.id_venda, 0) AS venda_id,
                vpp.cnpj AS identificador_cliente,
                LPAD(CAST(fornecedor.cnpj AS TEXT), 14, '0') as cnpj,
                'remocao_gasto' AS tipo_movimento,
                NULL AS numerocupom,
                OLD.pontos AS pontos,
                vpp.valor AS tx_conversao,
                OLD.observacao,
                OLD.databaixa AS datacompra,
                NULL AS dataexpiracao
            FROM 
                pdv.vendapromocaopontuacao vpp 
            INNER JOIN 
                public.loja loja 
            ON
                vpp.id_loja = loja.id
            INNER JOIN 
                public.fornecedor 
            ON
                loja.id_fornecedor = fornecedor.id
            WHERE
                vpp.id = OLD.id_vendapromocaopontuacao;

            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """,
        # Triggers para alimentar a tabela 'connect.simsyncpontos' após Insert
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacao_after_insert'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacao_after_insert
                AFTER INSERT ON 
                    pdv.vendapromocaopontuacao
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocao_after_insert();
            END IF;
        END;
        $$;
        """,
        # Triggers para alimentar a tabela 'connect.simsyncpontos' após Update
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacao_after_update'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacao_after_update
                AFTER UPDATE ON 
                    pdv.vendapromocaopontuacao
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocao_after_update();
            END IF;
        END;
        $$;
        """,
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacao_after_delete'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacao_after_delete
                AFTER DELETE ON 
                    pdv.vendapromocaopontuacao
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocao_after_delete();
            END IF;
        END;
        $$;
        """,
        # Triggers para alimentar a tabela 'connect.simsyncpontos' após Insert de um Gasto
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacaoitem_after_insert'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacaoitem_after_insert
                AFTER INSERT ON 
                    pdv.vendapromocaopontuacaoitem
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocaoitem_after_insert();
            END IF;
        END;
        $$;
        """,
        # Triggers para alimentar a tabela 'connect.simsyncpontos' após Update
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacaoitem_after_update'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacaoitem_after_update
                AFTER UPDATE ON 
                    pdv.vendapromocaopontuacaoitem
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocaoitem_after_update();
            END IF;
        END;
        $$;
        """,
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_trigger WHERE tgname = 'simsyncpontosvendapontuacaoitem_after_delete'
            ) THEN
                CREATE TRIGGER 
                    simsyncpontosvendapontuacaoitem_after_delete
                AFTER DELETE ON 
                    pdv.vendapromocaopontuacaoitem
                FOR EACH ROW
                    EXECUTE FUNCTION ftrg_simsync_vendapromocaoitem_after_delete();
            END IF;
        END;
        $$;
        """
    ]
