# database.py
import aiomysql
import json
from typing import List, Optional
from datetime import datetime, date
from models import Lot, LotStatus, PaymentStatus, ClientData, LotConfig


class DatabaseManager:
    def __init__(self, database_config: dict):
        self.database_config = database_config
        self.pool = None

    async def init_pool(self):

        self.pool = await aiomysql.create_pool(
            host=self.database_config['host'],
            port=self.database_config['port'],
            user=self.database_config['user'],
            password=self.database_config['password'],
            db=self.database_config['database'],
            charset='utf8mb4',
            minsize=5,
            maxsize=20,
            autocommit=True
        )
        await self.create_tables()

    async def create_tables(self):

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cursor:

                await cursor.execute("""
                    CREATE TABLE IF NOT EXISTS lots (
                        id VARCHAR(255) PRIMARY KEY,
                        client_data JSON NOT NULL,
                        config JSON NOT NULL,
                        status VARCHAR(50) NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        started_at TIMESTAMP NULL,
                        completed_at TIMESTAMP NULL,
                        cita_date TIMESTAMP NULL,
                        cita_code VARCHAR(255) NULL,
                        payment_status VARCHAR(50) DEFAULT 'not_paid',
                        error_message TEXT NULL,
                        proxy_id VARCHAR(255) NULL,
                        attempts INT DEFAULT 0,
                        INDEX idx_lots_status (status),
                        INDEX idx_lots_created (created_at)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """)

                await cursor.execute("""
                    CREATE TABLE IF NOT EXISTS banned_resources (
                        resource_type VARCHAR(50) NOT NULL,
                        resource_value VARCHAR(255) NOT NULL,
                        banned_until TIMESTAMP NOT NULL,
                        reason VARCHAR(255) NULL,
                        PRIMARY KEY (resource_type, resource_value),
                        INDEX idx_banned_until (banned_until)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """)


                await cursor.execute("""
                    CREATE TABLE IF NOT EXISTS hunt_logs (
                        id INT AUTO_INCREMENT PRIMARY KEY,
                        lot_id VARCHAR(255) NOT NULL,
                        attempt_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        result VARCHAR(100) NOT NULL,
                        details TEXT NULL,
                        proxy_id VARCHAR(255) NULL,
                        INDEX idx_hunt_logs_lot (lot_id),
                        INDEX idx_hunt_logs_time (attempt_time)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """)

    async def create_lot(self, lot: Lot) -> bool:
        """Create new lot in database"""
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    # Convert date objects to strings for JSON serialization
                    client_data_dict = lot.client_data.__dict__.copy()
                    if client_data_dict.get('tie_expiry'):
                        client_data_dict['tie_expiry'] = client_data_dict['tie_expiry'].isoformat()

                    config_dict = lot.config.__dict__.copy()
                    config_dict['date_range_start'] = config_dict['date_range_start'].isoformat()
                    config_dict['date_range_end'] = config_dict['date_range_end'].isoformat()

                    await cursor.execute("""
                        INSERT INTO lots (id, client_data, config, status, created_at, 
                                        payment_status, attempts)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        lot.id,
                        json.dumps(client_data_dict),
                        json.dumps(config_dict),
                        lot.status.value,
                        lot.created_at,
                        lot.payment_status.value,
                        lot.attempts
                    ))
                    return True
        except Exception as e:
            print(f"Error creating lot: {e}")
            return False

    async def get_lot(self, lot_id: str) -> Optional[Lot]:

        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("SELECT * FROM lots WHERE id = %s", (lot_id,))
                    row = await cursor.fetchone()
                    if row:
                        return self._row_to_lot(row)
                    return None
        except Exception as e:
            print(f"Error getting lot: {e}")
            return None

    async def update_lot_status(self, lot_id: str, status: LotStatus,
                                error_message: Optional[str] = None) -> bool:

        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute("""
                        UPDATE lots 
                        SET status = %s, error_message = %s, 
                            completed_at = CASE WHEN %s IN ('caught', 'expired', 'error') 
                                               THEN NOW() ELSE completed_at END
                        WHERE id = %s
                    """, (status.value, error_message, status.value, lot_id))
                    return True
        except Exception as e:
            print(f"Error updating lot status: {e}")
            return False

    async def get_active_lots(self) -> List[Lot]:
        """Get all active lots"""
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT * FROM lots 
                        WHERE status IN ('queued', 'active') 
                        ORDER BY created_at ASC
                    """)
                    rows = await cursor.fetchall()
                    return [self._row_to_lot(row) for row in rows]
        except Exception as e:
            print(f"Error getting active lots: {e}")
            return []

    async def mark_cita_caught(self, lot_id: str, cita_date: datetime,
                               cita_code: str, proxy_id: str) -> bool:

        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute("""
                        UPDATE lots 
                        SET status = %s, cita_date = %s, cita_code = %s, 
                            proxy_id = %s, completed_at = NOW()
                        WHERE id = %s
                    """, (LotStatus.CAUGHT.value, cita_date, cita_code, proxy_id, lot_id))
                    return True
        except Exception as e:
            print(f"Error marking CITA caught: {e}")
            return False

    async def ban_resource(self, resource_type: str, resource_value: str,
                           banned_until: datetime, reason: str = ""):

        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cursor:
                    await cursor.execute("""
                        INSERT INTO banned_resources (resource_type, resource_value, banned_until, reason)
                        VALUES (%s, %s, %s, %s)
                        ON DUPLICATE KEY UPDATE banned_until = VALUES(banned_until), reason = VALUES(reason)
                    """, (resource_type, resource_value, banned_until, reason))
        except Exception as e:
            print(f"Error banning resource: {e}")

    async def is_resource_banned(self, resource_type: str, resource_value: str) -> bool:
        """Check if resource is banned"""
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cursor:
                    await cursor.execute("""
                        SELECT banned_until FROM banned_resources 
                        WHERE resource_type = %s AND resource_value = %s 
                        AND banned_until > NOW()
                    """, (resource_type, resource_value))
                    row = await cursor.fetchone()
                    return row is not None
        except Exception as e:
            print(f"Error checking ban status: {e}")
            return False

    def _row_to_lot(self, row) -> Lot:

        client_data_dict = json.loads(row['client_data'])
        config_dict = json.loads(row['config'])

        # Convert date strings back to date objects
        if config_dict.get('date_range_start'):
            config_dict['date_range_start'] = datetime.fromisoformat(config_dict['date_range_start']).date()
        if config_dict.get('date_range_end'):
            config_dict['date_range_end'] = datetime.fromisoformat(config_dict['date_range_end']).date()

        if client_data_dict.get('tie_expiry'):
            client_data_dict['tie_expiry'] = datetime.fromisoformat(client_data_dict['tie_expiry']).date()

        return Lot(
            id=row['id'],
            client_data=ClientData(**client_data_dict),
            config=LotConfig(**config_dict),
            status=LotStatus(row['status']),
            created_at=row['created_at'],
            started_at=row['started_at'],
            completed_at=row['completed_at'],
            cita_date=row['cita_date'],
            cita_code=row['cita_code'],
            payment_status=PaymentStatus(row['payment_status']),
            error_message=row['error_message'],
            proxy_id=row['proxy_id'],
            attempts=row['attempts']
        )

    async def close(self):

        if self.pool:
            self.pool.close()
            await self.pool.wait_closed()