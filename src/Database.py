import os
import psycopg2
import time

from dotenv import load_dotenv
from models import Transaction
from datetime import datetime

DEBUG_DB = False

load_dotenv()
DATABASE_URL = os.getenv('DATABASE_URL')


def get_connection():
    return psycopg2.connect(DATABASE_URL, sslmode='disable')

def init_db(*, migrate_empty_legacy=False):
    connection = get_connection()
    cursor = connection.cursor()

    try:
        if migrate_empty_legacy:
            cursor.execute("SELECT to_regclass('transactions')")
            if cursor.fetchone()[0] is not None:
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                cursor.execute("LOCK TABLE transactions IN ACCESS EXCLUSIVE MODE")
                cursor.execute('''
                    SELECT attname FROM pg_attribute
                    WHERE attrelid = 'transactions'::regclass
                      AND attnum > 0 AND NOT attisdropped
                ''')
                columns = {row[0] for row in cursor}
                if columns == {"id", "trans_type", "amount", "category", "note", "date"}:
                    cursor.execute("SELECT EXISTS (SELECT 1 FROM transactions)")
                    if cursor.fetchone()[0]:
                        raise ValueError("Legacy ledger contains records. Migration stopped.")
                    cursor.execute("DROP TABLE transactions RESTRICT")
                elif columns != {"id", "user_id", "trans_type", "amount", "category",
                                 "note", "transaction_date"}:
                    raise ValueError("Unrecognized transactions schema. Migration stopped.")

        # users table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

        #user_identities table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_identities (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL,
                provider VARCHAR(30) NOT NULL,
                provider_user_id VARCHAR(255) NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE,

                UNIQUE (provider, provider_user_id)
            )
        """)

        #Create index for user identity lookups
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_identities_user_id
            ON user_identities(user_id)
        """)

        # 4. Create transactions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL,
                trans_type VARCHAR(20) NOT NULL,
                amount NUMERIC(15, 2) NOT NULL,
                category VARCHAR(100) NOT NULL,
                note TEXT,
                transaction_date DATE NOT NULL DEFAULT CURRENT_DATE,

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        #composite index for transaction queries
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_transactions_user_date
            ON transactions(user_id, transaction_date DESC)
        """)

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        cursor.close()
        connection.close()


def resolve_user_identity(provider, provider_user_id):
    connection = get_connection()
    cursor = connection.cursor()

    try:
        provider_user_id = str(provider_user_id)

        # Check whether this platform identity already exists
        cursor.execute("""
            SELECT user_id
            FROM user_identities
            WHERE provider = %s AND provider_user_id = %s
        """, (provider, provider_user_id))

        result = cursor.fetchone()

        if result:
            connection.commit()
            return result[0]

        # Create a new VAULT user
        cursor.execute("""
            INSERT INTO users DEFAULT VALUES
            RETURNING id
        """)

        new_user_id = cursor.fetchone()[0]

        # Link the platform identity to the VAULT user
        cursor.execute("""
            INSERT INTO user_identities
                (user_id, provider, provider_user_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (provider, provider_user_id)
            DO NOTHING
            RETURNING user_id
        """, (new_user_id, provider, provider_user_id))

        result = cursor.fetchone()

        if result:
            user_id = result[0]
        else:
            # Another request created this identity simultaneously
            cursor.execute("""
                SELECT user_id
                FROM user_identities
                WHERE provider = %s AND provider_user_id = %s
            """, (provider, provider_user_id))

            user_id = cursor.fetchone()[0]

            # Remove the unused user we just created
            cursor.execute("""
                DELETE FROM users WHERE id = %s
            """, (new_user_id,))

        connection.commit()
        return user_id

    except Exception:
        connection.rollback()
        raise

    finally:
        cursor.close()
        connection.close()


def load_transactions(user_id):
    start = time.time()

    connection = get_connection()
    cursor = connection.cursor()

    try:
        if DEBUG_DB:
            print(f"Connection took {time.time() - start:.3f}s")

        query_start = time.time()

        cursor.execute("""
            SELECT trans_type, amount, category, note, transaction_date
            FROM transactions
            WHERE user_id = %s
            ORDER BY transaction_date ASC, id ASC
        """, (user_id,))

        rows = cursor.fetchall()

        if DEBUG_DB:
            print(f"Query took {time.time() - query_start:.3f}s")

        transactions = []

        for row in rows:
            transaction = Transaction(
                trans_type=row[0],
                amount=row[1],
                category=row[2],
                note=row[3],
                date=str(row[4])
            )
            transactions.append(transaction)

        return transactions

    finally:
        cursor.close()
        connection.close()


def record_transaction(user_id, trans_type, amount, category, note):

    connection = get_connection()
    cursor = connection.cursor()

    try:
        cursor.execute("""
            INSERT INTO transactions
                (user_id, trans_type, amount, category, note)
            VALUES (%s, %s, %s, %s, %s)
        """, (user_id, trans_type, amount, category, note))

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        cursor.close()
        connection.close()
