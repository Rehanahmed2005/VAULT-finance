import logging
import os

from dotenv import load_dotenv
from logic import get_balance, get_category_summary, get_income_sources, get_quick_suggestion
from Database import load_transactions, record_transaction, init_db, resolve_user_identity

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CallbackQueryHandler, ContextTypes, CommandHandler, ConversationHandler, MessageHandler, filters

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")


logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)

CHOOSING, TYPING, CHOOSING_CATEGORY, TYPING_CATEGORY = range(4)

def vault_user_id(update: Update):
    return resolve_user_identity("telegram", update.effective_user.id)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    #Quick log for most reoccuring transactions 
    transactions = load_transactions(vault_user_id(update))[-30:]
    suggestions = get_quick_suggestion(transactions)

    context.user_data["quick_suggestions"] = suggestions

    suggestionsKeyboard = []

    for i, suggestion in enumerate(suggestions):
        buttonText = f"{suggestion[0]} - ₹{suggestion[1]} {suggestion[2]}"

        suggestionsKeyboard.append(
            [
                InlineKeyboardButton(text=buttonText, callback_data=f"quick_{i}")
            ]
        )

    #Main Menu for recording new transaction
    keyboard = [[InlineKeyboardButton(text="💸 Expense", callback_data="expense"),
                InlineKeyboardButton(text="💰 Income", callback_data="income")]]
    
    reply_markup = InlineKeyboardMarkup(keyboard)

    menu_msg = await context.bot.send_message(
        chat_id=update.effective_chat.id, 
        text="V.A.U.L.T. initialized. Your financial system is now active, Mr. Ahmed.",
        reply_markup = reply_markup
    )

    context.user_data["menu_msg_id"] = menu_msg.message_id

    #msg for Quick Log
    if suggestions:
        quick_reply_markup = InlineKeyboardMarkup(suggestionsKeyboard)

        quick_log_msg = await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⚡️Quick Log:",
            reply_markup= quick_reply_markup
        )
    
        context.user_data["quick_log_msg_id"] = quick_log_msg.message_id

    return CHOOSING

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    # Main_menu Button: Handle conversation termination
    if query.data == "done":
        await query.edit_message_text("Ledger secured. Until next time, sir.")
        return ConversationHandler.END
    
    #history buttons: Handle history viewing options 
    if query.data in ["expense_history", "income_history", "both_history"]:

        transactions = load_transactions(vault_user_id(update))

        if query.data == "expense_history":
            transactions = [
                t for t in transactions
                if t.trans_type == "expense"
            ]

        elif query.data == "income_history":
            transactions = [
                t for t in transactions
                if t.trans_type == "income"
            ]

        last_five = transactions[-5:][::-1]

        if not last_five:
            await query.message.reply_text(
                "No matching transactions found, sir."
            )
            return CHOOSING

        history_text = "🗂 Last Transactions:\n\n"

        for t in last_five:
            emoji = "💸" if t.trans_type == "expense" else "💰"

            history_text += (
                f"{emoji} {t.trans_type.capitalize()}: "
                f"₹{t.amount} | {t.category} | "
                f"{t.note} | {t.date}\n"
            )

        await query.edit_message_text(history_text)

        return CHOOSING

    #Handle the working of quick Log buttons
    if query.data.startswith("quick_"):
        suggestions = context.user_data["quick_suggestions"]

        index = int(query.data.split("_")[1]) #splitting the list as ["quick", "i"] into "i" and typecasting to int
        suggestion = suggestions[index]

        record_transaction(vault_user_id(update), "expense", suggestion[1], suggestion[0], suggestion[2])

        await context.bot.delete_message(
            chat_id=update.effective_chat.id,
            message_id=context.user_data["menu_msg_id"]
        )

        await query.edit_message_text(text=f"✅Logged ₹{suggestion[1]} {suggestion[2]} to {suggestion[0]}")

        return CHOOSING

    # Handle transaction type selection (Expense/Income)
    context.user_data["trans_type"] = query.data

    #async helper to implement the msg deletion logic
    async def delete_quick_log(update, context):
        if "quick_log_msg_id" in context.user_data:
            await context.bot.delete_message(
                chat_id=update.effective_chat.id,
                message_id=context.user_data["quick_log_msg_id"]
            )

    #Hadling the menu button selection
    if query.data == 'expense':
        await query.edit_message_text(text="Where are we Burning the money, sir")
        await delete_quick_log(update, context)

    elif query.data == 'income':
        await query.edit_message_text(text="Money Laundering, sir?")
        await delete_quick_log(update, context)

    return TYPING

async def typing_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    
    text: str = update.message.text.strip()

    try:
        amount_str, note = text.split(maxsplit=1)
        amount = float(amount_str)
    except ValueError:
        await update.message.reply_text(
            "Format: <amount> <note> (e.g., 500 food). Try again, Sir."
        )
        return TYPING

    context.user_data["amount"] = amount 
    context.user_data["note"] = note

    user_id = vault_user_id(update)

    #Custom Categorization
    if context.user_data["trans_type"] == 'expense':
        
        transactions = load_transactions(user_id)
        custom_categories = set()
        
        for transaction in transactions:
            if transaction.trans_type == "expense":
                custom_categories.add(transaction.category)

        default_categories = {
            "Food",
            "Transport",
            "Entertainment",
            "Groceries"
        }

        custom_categories -= default_categories
        custom_categories = list(custom_categories) #convert the set to a list 

        category_keyboard = [
            [InlineKeyboardButton("🛒 Groceries", callback_data="Groceries"),
            InlineKeyboardButton("🚗 Transport", callback_data="Transport")],
            [InlineKeyboardButton("🎬 Entertainment", callback_data="Entertainment"),
            InlineKeyboardButton("🍔 Food", callback_data="Food")],
        ]

        for category_index in range(0, len(custom_categories), 2):
            if category_index + 1 < len(custom_categories):
                category_keyboard.append(
                    [
                        InlineKeyboardButton( custom_categories[category_index] , callback_data=custom_categories[category_index]),
                        InlineKeyboardButton( custom_categories[category_index+1], callback_data=custom_categories[category_index+1])
                    ]
                )
            else:
                category_keyboard.append(
                    [InlineKeyboardButton(custom_categories[category_index], callback_data=custom_categories[category_index])]
                )

        category_keyboard.append(
            [
                InlineKeyboardButton("➕ New Category", callback_data="new_category")
            ]
        )

        reply_markup = InlineKeyboardMarkup(category_keyboard)

        msg = await update.message.reply_text(
            "Select a category for this transaction, sir.",
            reply_markup=reply_markup
        )

        context.user_data["category_msg_id"] = msg.message_id

        return CHOOSING_CATEGORY
    
    elif context.user_data["trans_type"] == 'income':
        income_keywords = ["from", "received", "got", "credited", "on", "for"]

        candidate = note.lower()

        for keyword in income_keywords:
            if keyword in candidate:
                candidate = candidate.replace(keyword, " ").strip()
        
        transactions = load_transactions(user_id)
        sources = get_income_sources(transactions)

        if candidate in sources:
            category = candidate

            record_transaction(user_id, "income", amount, category, note)
        
            await update.message.reply_text(
                f"Transaction recorded under \"{category}\". Your ledger has been updated."
                )

            await show_main_menu(update, context)

            return CHOOSING
    
        else:
            context.user_data["candidate"] = candidate

            source_keyboard = []
            if sources == []:
                source_keyboard = [[InlineKeyboardButton("➕ New Source", callback_data="new_source")]]
            else:
                source_keyboard = [
                    [InlineKeyboardButton(source, callback_data=source) for source in sources],
                    [InlineKeyboardButton("➕ New Source", callback_data="new_source")]]
                
            reply_markup = InlineKeyboardMarkup(source_keyboard)
                
            await update.message.reply_text(
                f"New Income source \"{candidate}\" detected, what would you like to do?",
                reply_markup=reply_markup
            )
        
            return CHOOSING_CATEGORY

async def category_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    category = query.data
    amount = context.user_data["amount"]
    note = context.user_data["note"]
    trans_type = context.user_data["trans_type"]

    if query.data == "new_category":
        await query.edit_message_text(
            "Please type the name of the new category, sir."
        )
        return TYPING_CATEGORY
    
    if trans_type == "expense":
        category = query.data

    elif trans_type == "income":

        if query.data == "new_source":
            category = context.user_data["candidate"]
        else:
            category = query.data

    record_transaction(vault_user_id(update), trans_type, amount, category, note)

    if trans_type == "expense":
        await context.bot.edit_message_text(
        chat_id=update.effective_chat.id,
        message_id=context.user_data["category_msg_id"],
        text="Transaction recorded. Your ledger has been updated."
    )
    
    elif trans_type == "income":
        await query.edit_message_text(
            text=f"Income of {amount} recorded under \"{category}\". Ledger updated."
        )

    await show_main_menu(update, context)
    return CHOOSING

async def custom_category_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    category = update.message.text.strip()

    record_transaction(
        vault_user_id(update), context.user_data["trans_type"],
        context.user_data["amount"], category, context.user_data["note"],
    )
    
    await update.message.reply_text(
        f"Transaction recorded under \"{category}\". Your ledger has been updated."
    )

    await show_main_menu(update, context)
    return CHOOSING

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    transactions = load_transactions(vault_user_id(update))
    balance = get_balance(transactions)
    await update.message.reply_text(
        f"Your current balance is: ₹{balance}"
    )

    income = sum(t.amount for t in transactions if t.trans_type == "income")
    expenses = sum(t.amount for t in transactions if t.trans_type == "expense")

    await update.message.reply_text(
        f"Incoming = ₹{income}\nExpenses = ₹{expenses}"
    )

    summary = get_category_summary(transactions)
    category_text = ""

    for category, amount in summary.items():
        category_text += f"{category}: ₹{amount}\n"

    await update.message.reply_text(
        f"Category Summary:\n{category_text}"
    )

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("💸 Expense", callback_data="expense"),
        InlineKeyboardButton("💰 Income", callback_data="income")],
        [InlineKeyboardButton("✅ That's all", callback_data="done")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)

    if update.message:
        await update.message.reply_text(
            "Alright sir, More transactions to record?",
            reply_markup=reply_markup
        )
    else:
        query = update.callback_query
        await query.message.reply_text(
            "Alright sir, More transactions to record?",
            reply_markup=reply_markup
        )

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "Transaction cancelled! Ledger secured. Until next time, sir."
    )
    
    await show_main_menu(update, context)

    return CHOOSING

async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):

    history_keyboard = [
        [InlineKeyboardButton("💸 Expense", callback_data="expense_history"),
         InlineKeyboardButton("💰 Income", callback_data="income_history")],
        [InlineKeyboardButton("📋 Both", callback_data="both_history")]
    ]

    reply_markup = InlineKeyboardMarkup(history_keyboard)

    await update.message.reply_text(
        "Which transactions would you like to view, sir?",
        reply_markup=reply_markup
    )

    return CHOOSING

if __name__ == '__main__':
    application = ApplicationBuilder().token(TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start),
                      CommandHandler('history', history)],
        states={
            CHOOSING: [CallbackQueryHandler(button_handler), 
                       CommandHandler('history', history)],
            TYPING: [MessageHandler(filters.TEXT & ~filters.COMMAND, typing_handler)],
            CHOOSING_CATEGORY: [CallbackQueryHandler(category_handler)],
            TYPING_CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, custom_category_handler)]
        },
        fallbacks=[CommandHandler('start', start),
                   CommandHandler('cancel', cancel)]
    )

    application.add_handler(conv_handler)
    application.add_handler(CommandHandler("stats", stats))

    init_db()
    
    application.run_polling()