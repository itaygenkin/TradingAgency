from dataclasses import astuple
from typing import Iterable

import psycopg2
from psycopg2.extras import RealDictCursor, execute_batch

from src.trading_agency.config import DB_CONFIG
from src.trading_agency.domain.models import Prediction
from src.trading_agency.utils.logger import get_logger

logger = get_logger(__name__)


class MarketRepository:
    def __init__(self):
        self._table_name: str = "market_performance"
        self._create_table()

    def _get_connection(self):
        return psycopg2.connect(**DB_CONFIG)

    def _table_exists(self) -> bool:
        check_table_query = f"SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = '{self._table_name}');"
        with self._get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(check_table_query)
                return cursor.fetchone()[0]

    def _create_table(self):
        try:
            if self._table_exists():
                logger.info(f"Database table '{self._table_name}' already exists")
                return

            query = f"""
            CREATE TABLE {self._table_name} (
                id                  SERIAL      PRIMARY KEY,
                ticker              VARCHAR(10) NOT NULL,
                trade_date          DATE    DEFAULT CURRENT_DATE,
                prev_close_price    DECIMAL(10, 2),
                pre_market_price    DECIMAL(10, 2),
                predicted_move      VARCHAR(20) DEFAULT 'Neutral', -- Bullish/Bearish/Neutral
                actual_open_price   DECIMAL(10, 2),
                actual_move_pct     DECIMAL(10, 2),
                is_correct          BOOLEAN,
                confidence_score    INTEGER,
                status              VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                created_at          TIMESTAMP(0) NOT NULL DEFAULT date_trunc('minute', CURRENT_TIMESTAMP),
                updated_at          TIMESTAMP(0) NOT NULL DEFAULT date_trunc('minute', CURRENT_TIMESTAMP),
                llm_model           VARCHAR(32)
            );
            """
            with self._get_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query)
                    conn.commit()
            logger.info(f"Database table '{self._table_name}' created")
        except psycopg2.Error as e:
            logger.error(f"Failed to ensure table '{self._table_name}' exists or was created: {e}")

    def _bulk_insert_morning_predictions(self, prediction_list: list) -> None:
        query = f"""
            INSERT INTO {self._table_name} (
            ticker, prev_close_price, pre_market_price, predicted_move, status, llm_model)
            VALUES (%s, %s, %s, %s, %s, %s);
        """
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    cur.executemany(query, prediction_list)
                    conn.commit()
            logger.info(f"bulk insert morning predictions for {cur.rowcount} tickers out of {len(prediction_list)} audit records")
        except psycopg2.Error as e:
            logger.error(f"failed to bulk insert morning predictions. {e}")

    def bulk_insert_morning_predictions(self, predictions: Iterable[Prediction]) -> None:
        predictions_list: list[tuple] = [astuple(snapshot) for snapshot in predictions]
        self._bulk_insert_morning_predictions(predictions_list)

    def bulk_update_evening_validation(self, update_data_list: list) -> None:
        query = f"""
            UPDATE {self._table_name}
            SET actual_open_price = %s,
                actual_move_pct = %s,
                is_correct = %s,
                confidence_score = %s,
                status = 'COMPLETED',
                updated_at = date_trunc('minute', CURRENT_TIMESTAMP)
            WHERE ticker = %s AND trade_date = %s;
        """
        valid_updates = [row for row in update_data_list if len(row) == 6]
        skipped_count = len(update_data_list) - len(valid_updates)
        if skipped_count:
            logger.warning(f"skipping {skipped_count} audit updates without enough data; "
                           f"processing {len(valid_updates)} valid updates")
        if not valid_updates:
            return

        try:
            with self._get_connection() as conn:
                with conn.cursor() as cur:
                    execute_batch(cur, query, valid_updates)
                    total_updated = cur.rowcount
                    conn.commit()

                    logger.info(f"successfully updated {total_updated} audit records out of {len(valid_updates)}")
        except psycopg2.Error as e:
            logger.error(f"failed to update {len(valid_updates)} audit records. {e}")
            raise

    def get_pending_predictions(self) -> dict[str, Prediction]:
        query = f"""
            SELECT ticker, pre_market_price, prev_close_price, predicted_move
            FROM {self._table_name}
            WHERE trade_date = CURRENT_DATE AND status = 'PENDING';
        """
        try:
            with self._get_connection() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as rd_cur:
                    rd_cur.execute(query)
                    results = rd_cur.fetchall()

                    # convert RealDictRow objects to standard dictionaries for cleaner precessing
                    predictions = {str(row.get("ticker")): Prediction(**row) for row in results if row.get("ticker")}

                    logger.info(f"retrieved {len(predictions)} pending predictions for audit")
                    return predictions
        except psycopg2.Error as e:
            logger.error(f"failed to get pending predictions. {e}")
            return {}

    def has_run_today(self) -> bool:
        query = f"""
            SELECT EXISTS (
                SELECT 1 FROM {self._table_name}
                WHERE trade_date = CURRENT_DATE
            );
        """
        try:
            with self._get_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query)
                    return cursor.fetchone()[0]
        except psycopg2.Error as e:
            logger.error(f"failed to check if pipeline has run today. {e}")
            return False

    def delete_prediction_by_ticker(self, ticker: str) -> None:
        """removes a specific ticker record (used mainly for test cleanup"""
        query = f"DELETE FROM {self._table_name} WHERE ticker = %s;"
        with self._get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, (ticker,))
                conn.commit()
