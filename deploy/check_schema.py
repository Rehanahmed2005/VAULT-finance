"""Check the live schema before switching the systemd worker to a new release."""

import sys

import psycopg2
from dotenv import dotenv_values


def main():
    config = dotenv_values(sys.argv[1])
    try:
        connection = psycopg2.connect(config["DATABASE_URL"], sslmode="disable", connect_timeout=5)
        try:
            connection.set_session(readonly=True)
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM users LIMIT 0")
                cursor.execute("SELECT user_id, provider, provider_user_id FROM user_identities LIMIT 0")
                cursor.execute("SELECT id, user_id, trans_type, amount, category, note, "
                               "transaction_date FROM transactions LIMIT 0")
        finally:
            connection.close()
    except (KeyError, psycopg2.Error):
        sys.exit("Release blocked. Check database connectivity and the multi-user schema.")


if __name__ == "__main__":
    main()
