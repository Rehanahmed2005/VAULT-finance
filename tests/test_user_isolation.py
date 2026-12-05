"""Run with VAULT_TEST_DATABASE_URL set to a disposable PostgreSQL database."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import psycopg2
from psycopg2 import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import Database
import bot


@unittest.skipUnless(os.getenv("VAULT_TEST_DATABASE_URL"), "requires VAULT_TEST_DATABASE_URL")
class UserIsolationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        dsn = os.environ["VAULT_TEST_DATABASE_URL"]
        schema = "vault_test_" + uuid4().hex
        admin = psycopg2.connect(dsn)
        self.addCleanup(admin.close)
        admin.autocommit = True

        def schema_query(statement):
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL(statement).format(sql.Identifier(schema)))

        schema_query("CREATE SCHEMA {}")
        self.addCleanup(schema_query, "DROP SCHEMA {} CASCADE")
        connections = patch.object(Database, "get_connection", side_effect=lambda: psycopg2.connect(
            dsn, options=f"-c search_path={schema}"
        ))
        connections.start()
        self.addCleanup(connections.stop)
        Database.init_db()

    def test_legacy_migration_requires_an_empty_ledger(self):
        connection = Database.get_connection()
        self.addCleanup(connection.close)
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE transactions, user_identities, users")
            cursor.execute("""
                CREATE TABLE transactions (
                    id SERIAL PRIMARY KEY, trans_type VARCHAR(20), amount DECIMAL,
                    category VARCHAR(100), note TEXT, date DATE
                )
            """)
            cursor.execute("INSERT INTO transactions (note) VALUES ('fixture')")
            with self.assertRaisesRegex(ValueError, "contains records"):
                Database.init_db(migrate_empty_legacy=True)
            cursor.execute("SELECT note, to_regclass('users') FROM transactions")
            self.assertEqual(cursor.fetchall(), [("fixture", None)])
            cursor.execute("DELETE FROM transactions WHERE note = 'fixture'")

        Database.init_db(migrate_empty_legacy=True)
        user = Database.resolve_user_identity("telegram", 1001)
        self.assertEqual(Database.load_transactions(user), [])
        Database.record_transaction(user, "income", 20, "gift", "after migration")
        Database.init_db(migrate_empty_legacy=True)
        self.assertEqual([t.note for t in Database.load_transactions(user)], ["after migration"])

    def test_identity_and_transaction_ownership(self):
        alice = Database.resolve_user_identity("telegram", 1001)
        bob = Database.resolve_user_identity("telegram", 1002)
        self.assertEqual(alice, Database.resolve_user_identity("telegram", "1001"))
        self.assertNotEqual(alice, bob)
        self.assertNotEqual(alice, Database.resolve_user_identity("other", 1001))
        Database.record_transaction(bob, "income", 90, "salary", "Bob's pay")
        self.assertEqual(Database.load_transactions(alice), [])
        Database.record_transaction(alice, "expense", 15, "Food", "Alice's lunch")
        Database.record_transaction(alice, "income", 20, "gift", "Alice's gift")
        for user, notes in [(alice, ["Alice's lunch", "Alice's gift"]), (bob, ["Bob's pay"])]:
            self.assertEqual([t.note for t in Database.load_transactions(user)], notes)

    async def test_telegram_flows_use_the_sender(self):
        alice = Database.resolve_user_identity("telegram", 1001)
        bob = Database.resolve_user_identity("telegram", 1002)
        Database.record_transaction(bob, "expense", 200, "Private category", "Private note")
        Database.record_transaction(bob, "income", 500, "salary", "Private pay")

        update = SimpleNamespace(effective_user=SimpleNamespace(id=1001),
                                 effective_chat=SimpleNamespace(id=-999),
                                 message=AsyncMock(), callback_query=AsyncMock())
        context = SimpleNamespace(user_data={}, bot=AsyncMock())

        def buttons():
            markup = update.message.reply_text.call_args.kwargs["reply_markup"]
            return [button.callback_data for row in markup.inline_keyboard for button in row]

        await bot.start(update, context)
        self.assertEqual(context.user_data["quick_suggestions"], [])
        update.callback_query.data = "expense"
        await bot.button_handler(update, context)
        update.message.text = "10 pottery"
        await bot.typing_handler(update, context)
        self.assertNotIn("Private category", buttons())
        update.callback_query.data = "new_category"
        self.assertEqual(await bot.category_handler(update, context), bot.TYPING_CATEGORY)
        update.message.text = "Crafts"
        await bot.custom_category_handler(update, context)

        update.message.text = "15 clay"
        await bot.typing_handler(update, context)
        self.assertIn("Crafts", buttons())
        update.callback_query.data = "Crafts"
        await bot.category_handler(update, context)

        update.callback_query.data = "income"
        await bot.button_handler(update, context)
        update.message.text = "30 from salary"
        self.assertEqual(await bot.typing_handler(update, context), bot.CHOOSING_CATEGORY)
        self.assertEqual(buttons(), ["new_source"])
        update.callback_query.data = "new_source"
        await bot.category_handler(update, context)
        self.assertEqual(await bot.typing_handler(update, context), bot.CHOOSING)

        await bot.start(update, context)
        self.assertEqual(context.user_data["quick_suggestions"][0], ("salary", 30, "from salary"))
        update.callback_query.data = "quick_0"
        await bot.button_handler(update, context)
        self.assertEqual([t.trans_type for t in Database.load_transactions(alice)],
                         ["expense", "expense", "income", "income", "expense"])
        self.assertEqual(len(Database.load_transactions(bob)), 2)

        for selection, count in [("both_history", 5), ("expense_history", 3), ("income_history", 2)]:
            update.callback_query.data = selection
            await bot.button_handler(update, context)
            history = update.callback_query.edit_message_text.call_args.args[0]
            self.assertNotIn("Private", history)
            self.assertEqual(history.count("₹"), count)

        update.message.reply_text.reset_mock()
        await bot.stats(update, context)
        replies = [call.args[0] for call in update.message.reply_text.call_args_list]
        self.assertEqual(replies, ["Your current balance is: ₹5.00",
                                  "Incoming = ₹60.00\nExpenses = ₹55.00",
                                  "Category Summary:\nCrafts: ₹25.00\nsalary: ₹30.00\n"])
