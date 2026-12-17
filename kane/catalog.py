"""Seller-facing message catalog (spec §18).

Kreyòl is what sellers see. The English line next to each key is the source of meaning.
STATUS: the Kreyòl text is a first draft and MUST be checked by a native speaker before
December 24, 2026 (see the setup guide, "Before the pilot starts"). Change wording here only;
code never builds seller-facing sentences anywhere else.

Copy rules (§18): short sentences, numbers as digits, one question per message, at most 3 options.
"""
from __future__ import annotations

from contextvars import ContextVar

from .catalog_fr import FRENCH

# Telegram's menu: command -> (what the seller would have typed, (button text in Kreyòl, English, French))
TELEGRAM_MENU: dict[str, tuple[str, tuple[str, str, str]]] = {
    "total": ("konbyen m fè jodi a?", ("Total jodi a", "Today's total", "Total du jour")),
    "semen": ("konbyen m fè semèn sa a?", ("Total semèn nan", "This week's total", "Total de la semaine")),
    "kredi": ("kiyès ki dwe m?", ("Kiyès ki dwe m", "Who owes me", "Qui me doit")),
    "top": ("sa k pi vann semèn sa a", ("Sa k pi vann", "Best sellers", "Meilleures ventes")),
    "to": ("taux du jour", ("To dola a jodi a", "Dollar rate today", "Taux du jour")),
    "lang": ("chanje lang", ("Lang / Language", "Language / Lang", "Langue / Lang")),
    "ed": ("ede m", ("Èd", "Help", "Aide")),
    "done": ("VOYE DONE M", ("Voye tout done m", "Send all my data", "Envoyer mes données")),
    "anile": ("anile dènye a", ("Anile dènye vant lan", "Cancel the last sale", "Annuler la dernière vente")),
}
# Always under the message box. /anile is left out: one wrong tap would cancel a sale.
TELEGRAM_BUTTONS = [["total", "semen"], ["kredi", "top"], ["to", "ed"], ["lang"]]

# Open question -> the answers offered as buttons (Kreyòl, English, French). Each must work when typed too.
_YES_NO = (["Wi", "Non"], ["Yes", "No"], ["Oui", "Non"])
ANSWERS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "clarify": _YES_NO, "customer_match": _YES_NO, "dola_check": _YES_NO, "voice_confirm": _YES_NO, "signup_consent": _YES_NO,
    "signup_profile": (["Kreyòl", "Français", "English"],) * 3,
    "signup_currency": (["Goud", "Dola ayisyen"], ["Gourdes", "Haitian dollars"], ["Gourdes", "Dollars haïtiens"]),
    "signup_time": (["6è", "7è", "8è"], ["6pm", "7pm", "8pm"], ["18h", "19h", "20h"]),
    "amount_only": (["Pase"], ["Skip"], ["Passer"]),
    "language": (["Kreyòl", "Français", "English"],) * 3,
    "delete_1": (["EFASE", "Non"], ["DELETE", "No"], ["EFFACER", "Non"]),
    "delete_2": (["WI EFASE", "Non"], ["YES DELETE", "No"], ["OUI EFFACER", "Non"]),
}

# key: (kreyol, english)
CATALOG: dict[str, tuple[str, str]] = {
    # Signup (§4.1). PIN is left out of the first version (§23.1).
    "welcome": (
        "Byenveni nan Kanè! Mwen se kaye lavant ou sou WhatsApp. Ki jan ou rele, e kisa ou vann?",
        "Welcome to Kanè! I'm your sales notebook on WhatsApp. What is your name, and what do you sell?",
    ),
    "welcome_other": (          # Telegram, SMS and the test page
        "Byenveni nan Kanè! Mwen se kaye lavant ou. Ki jan ou rele, e kisa ou vann?",
        "Welcome to Kanè! I'm your sales notebook. What is your name, and what do you sell?",
    ),
    "not_enrolled": (
        "Bonjou! Kanè poko louvri pou tout moun. N ap kontakte w lè l pare. Mèsi!",
        "Hello! Kanè isn't open to everyone yet. We'll contact you when it is. Thank you!",
    ),
    "ask_currency": (
        "Mèsi {name}! Ou konte an goud oswa an dola ayisyen?",
        "Thanks {name}! Do you count in gourdes or Haitian dollars?",
    ),
    "ask_summary_time": (
        "A ki lè pou m voye rezime jounen an ba ou chak swa? (egzanp: 7è)",
        "What time should I send your daily summary each evening? (example: 7pm)",
    ),
    "summary_time_bad": (
        "Mwen ka voye rezime a ant 6è30 maten ak 9è30 diswa. Mwen mete l a {time}. Ou ka chanje l pita.",
        "I can send the summary between 6:30am and 9:30pm. I set it to {time}. You can change it later.",
    ),
    "ask_consent": (
        "Dènye kesyon: èske Kanè ka itilize mesaj ou yo, san non w ni nimewo w, pou l aprann Kreyòl pi byen? Reponn WI oswa NON. Ou ka chanje sa nenpòt lè.",
        "Last question: can Kanè use your messages, without your name or number, to get better at Kreyòl? Reply YES or NO. You can change this anytime.",
    ),
    "ready": (
        "Tout bagay pare! Voye m chak vant lè l fèt, pa tèks, oswa pa mesaj vokal an anglè. Egzanp: \"2 diri 1 lwil 100\". Mwen ap voye rezime a chak swa a {time}. Reponn STOP nenpòt lè pou m sispann voye mesaj.",
        "All set! Send me each sale as it happens, by text, or by voice note in English. Example: \"2 rice 1 oil 100\". I'll send your summary each evening at {time}. Reply STOP anytime to stop my messages.",
    ),
    "privacy_line": (
        "Done w se pou ou sèlman. Ou ka mande yon kopi (VOYE DONE M) oswa efase tout (EFASE TOUT) nenpòt lè.",
        "Your data is yours. You can ask for a copy (SEND MY DATA) or delete everything (DELETE EVERYTHING) anytime.",
    ),

    # Logging (§4.2)
    "ack": ("Anrejistre ✓ {readback}", "Got it ✓ {readback}"),
    "ack_return": ("Retou anrejistre ✓ {readback}", "Return recorded ✓ {readback}"),
    "flag_conflict": (
        "Anrejistre ✓ {readback}. {product} te {price} goud, kidonk mwen make vant sa a pou ou tcheke l.",
        "Got it ✓ {readback}. {product} was {price} gourdes, so I flagged this one for you to check.",
    ),
    "clarify_readback": (
        "Mwen konprann: {readback}. Se sa? Reponn WI oswa NON.",
        "I understood: {readback}. Is that right? Reply YES or NO.",
    ),
    "clarify_removed": (
        "Dakò, mwen retire l. Voye vant lan ankò yon lòt jan, egzanp: \"2 diri 60\".",
        "OK, I removed it. Please send the sale again another way, for example: \"2 rice 60\".",
    ),
    "clarify_ok": ("Mèsi ✓", "Thanks ✓"),
    "rephrase": (
        "Mwen pa fin konprann. Ou ka ekri l tankou: \"2 diri 1 lwil 100\"?",
        "I didn't quite understand. Can you write it like: \"2 rice 1 oil 100\"?",
    ),
    "amount_only": (
        "Anrejistre ✓ {total} goud. Kisa ou te vann pou sa? (ou ka reponn PASE)",
        "Got it ✓ {total} gourdes. What did you sell for it? (you can reply SKIP)",
    ),
    "rephrase_answer": (
        "Mwen pa fin konprann. Reponn WI si sa m te ekri a bon, oswa NON pou m retire l.",
        "I didn't quite understand. Reply YES if what I wrote is right, or NO to remove it.",
    ),
    "dola_check": (
        "Lè w di dola, se dola ayisyen (5 goud) ou vle di? Reponn WI oswa NON.",
        "When you say dola, do you mean Haitian dollars (5 gourdes)? Reply YES or NO.",
    ),
    "dola_htd": ("Dakò, dola = 5 goud.", "OK, dola = 5 gourdes."),
    "dola_usd": ("Dakò, dola = dola ameriken. Mwen korije vant yo.", "OK, dola = US dollars. I fixed those sales."),
    "price_saved": ("Pri anrejistre ✓ {items}", "Price saved ✓ {items}"),
    "voice_off": (
        "Mwen poko ka koute mesaj vokal. Tanpri ekri vant lan, egzanp: \"2 diri 60\".",
        "I can't listen to voice notes yet. Please type the sale, for example: \"2 rice 60\".",
    ),
    "voice_readback": (
        "Mwen tande: \"{transcript}\". Se sa? Reponn WI oswa NON.",
        "I heard: \"{transcript}\". Is that right? Reply YES or NO.",
    ),
    "photo": (
        "Mwen poko ka li foto. Tanpri ekri vant lan.",
        "I can't read photos yet. Please type the sale.",
    ),
    "processing_later": (
        "Mwen resevwa l. M ap anrejistre l talè.",
        "Got it, I'll process it shortly.",
    ),
    "signup_reask": ("Anrejistre ✓ {readback}. Annou fini enskripsyon an:", "Got it ✓ {readback}. Let's finish signing up:"),
    "voice_retype": ("Dakò. Tanpri ekri vant lan, egzanp: \"2 diri 60\".", "OK. Please type the sale, for example: \"2 rice 60\"."),
    "voice_english": (
        "Pou mesaj vokal, mwen konprann anglè sèlman pou kounye a. Tanpri pale anglè, egzanp: \"I sold two rice for sixty\". Oswa ekri vant lan an kreyòl.",
        "For voice notes, I only understand English for now. Please speak English, for example: \"I sold two rice for sixty\". Or type the sale.",
    ),
    "voice_signup": ("Pou enskripsyon an, tanpri ekri repons lan.", "To sign up, please type your answer."),
    "rate_limited": (
        "Ou voye anpil mesaj kounye a. Tann yon ti moman epi eseye ankò.",
        "You're sending a lot of messages right now. Wait a moment and try again.",
    ),

    # Corrections (§4.4)
    "voided": ("Anile ✓ {readback}", "Cancelled ✓ {readback}"),
    "corrected": ("Korije ✓ Kounye a: {readback}", "Fixed ✓ Now: {readback}"),
    "nothing_to_fix": ("Mwen pa jwenn vant pou korije.", "I couldn't find a sale to fix."),

    # Credit (§4.8)
    "credit_logged": ("Anrejistre ✓ {customer} dwe {balance} kounye a.", "Got it ✓ {customer} owes {balance} now."),
    "credit_logged_nobal": ("Anrejistre ✓ a kredi pou {customer}. Ki kantite kòb?", "Got it ✓ on credit for {customer}. How much is it?"),
    "credit_balance": ("{customer} dwe {balance} kounye a.", "{customer} owes {balance} now."),
    "credit_who": ("Anrejistre ✓ Ki moun ki pran l a kredi?", "Got it ✓ Who took it on credit?"),
    "customer_same": ("Èske {new} se menm moun ak {old}? Reponn WI oswa NON.", "Is {new} the same person as {old}? Reply YES or NO."),
    "customer_merged": ("Dakò, {old} ✓ {old} dwe {balance} kounye a.", "OK, {old} ✓ {old} owes {balance} now."),
    "customer_kept": ("Dakò, se 2 moun diferan.", "OK, they are 2 different people."),
    "payment_logged": ("{customer} peye {amount}. {customer} dwe {balance} toujou.", "{customer} paid {amount}. {customer} still owes {balance}."),
    "payment_done": ("{customer} peye {amount}. {customer} pa dwe w anyen ankò ✓", "{customer} paid {amount}. {customer} owes you nothing now ✓"),
    "payment_over": ("{customer} peye {amount}. {customer} gen {credit} davans.", "{customer} paid {amount}. {customer} has {credit} paid in advance."),
    "debt_cleared": ("Dakò, {customer} pa dwe w anyen ankò ✓", "OK, {customer} owes you nothing now ✓"),
    "who_owes": ("{n} moun dwe w {total}:\n{list}", "{n} customers owe you {total}:\n{list}"),
    "who_owes_more": ("e {more} lòt.", "and {more} more."),
    "nobody_owes": ("Pèsonn pa dwe w anyen kounye a ✓", "Nobody owes you anything right now ✓"),
    "customer_balance": ("{customer} dwe w {balance}.", "{customer} owes you {balance}."),
    "customer_unknown": ("Mwen pa gen {customer} nan lis kredi a.", "I don't have {customer} in your credit list."),
    "reminder_draft": ("Men yon mesaj ou ka voye bay {customer}:", "Here is a message you can forward to {customer}:"),
    "reminder_text": ("Bonjou {customer}, se {seller}. Ou dwe m {balance}{items}. Mèsi anpil!", "Hello {customer}, it's {seller}. You owe me {balance}{items}. Thank you!"),
    "reminder_none": ("{customer} pa dwe w anyen, kidonk pa gen rapèl pou voye.", "{customer} doesn't owe you anything, so there is no reminder to send."),

    # Daily summary (§4.5, §11). First version: no price inference.
    "summary": ("Bonswa {name}! Jodi a: {n} vant, {total}.", "Good evening {name}! Today: {n} sales, {total}."),
    "summary_split": ("{cash} resevwa, {credit} a kredi.", "{cash} received, {credit} on credit."),
    "summary_top": ("Sa k pi vann: {top}.", "Most sold: {top}."),
    "summary_trend_up": ("{pct}% plis pase yè.", "Up {pct}% from yesterday."),
    "summary_trend_down": ("{pct}% mwens pase yè.", "Down {pct}% from yesterday."),
    "summary_flags": ("{n} vant make pou tcheke. Reponn MAK pou wè yo.", "Flagged for you to check: {n}. Reply FLAGS to see them."),
    "summary_unpriced": ("{n} vant pa gen pri.", "{n} sales have no price."),
    "summary_debts": ("{n} moun dwe w {total}. Reponn KREDI pou wè yo.", "{n} customers owe you {total}. Reply KREDI to see them."),

    # Questions (§12)
    "answer_total": ("{range}: {total} nan {n} vant.", "{range}: {total} from {n} sales."),
    "answer_total_none": ("{range}: pa gen vant.", "{range}: no sales."),
    "answer_split": ("{cash} resevwa, {credit} a kredi.", "{cash} received, {credit} on credit."),
    "answer_gap": ("{n} vant pa gen pri, kidonk vre total la ka pi wo.", "{n} sales have no price, so the real total may be higher."),
    "answer_count": ("{range}: {n} vant.", "{range}: {n} sales."),
    "answer_top": ("{range}, sa k pi vann: {list}.", "{range}, best sellers: {list}."),
    "answer_product": ("{range}: {qty} {product}, {total}.", "{range}: {qty} {product}, {total}."),
    "answer_product_none": ("{range}: ou pa vann {product}.", "{range}: you didn't sell {product}."),
    "answer_recent": ("Dènye vant ou yo:\n{list}", "Your last sales:\n{list}"),
    "answer_best_day": ("{range}, pi bon jou a se te {day}: {total}.", "{range}, your best day was {day}: {total}."),
    "answer_compare_up": ("{range_a}: {a}. {range_b}: {b}. Sa se {pct}% plis.", "{range_a}: {a}. {range_b}: {b}. That's {pct}% more."),
    "answer_compare_down": ("{range_a}: {a}. {range_b}: {b}. Sa se {pct}% mwens.", "{range_a}: {a}. {range_b}: {b}. That's {pct}% less."),
    "answer_compare_same": ("{range_a}: {a}. {range_b}: {b}.", "{range_a}: {a}. {range_b}: {b}."),
    "answer_price": ("Pri {product}: {price} goud.", "{product} price: {price} gourdes."),
    "answer_price_none": ("Mwen pa gen pri pou {product}. Voye l ban m, egzanp: \"{product} 35 goud\".", "I don't have a price for {product}. Send it to me, for example: \"{product} 35 gourdes\"."),
    "answer_credit_total": ("{range}: {total} vann a kredi.", "{range}: {total} sold on credit."),
    "answer_flags": ("Vant ki make yo:\n{list}", "Flagged sales:\n{list}"),
    "answer_flags_none": ("Pa gen vant ki make.", "No flagged sales."),
    "rate_brh": ("To BRH ({day}): 1 dola ameriken = {rate} goud.", "Central bank (BRH) rate, {day}: 1 US dollar = {rate} gourdes."),
    "rate_backup": (
        "M pa jwenn to BRH la. Dapre {source}, {day}: 1 dola ameriken = {rate} goud.",
        "I couldn't get the central bank (BRH) rate. From {source}, {day}: 1 US dollar = {rate} gourdes.",
    ),
    "rate_none": (
        "M poko jwenn to jodi a. Mwen konte 1 dola ameriken = {rate} goud.",
        "I don't have today's rate yet. I count 1 US dollar = {rate} gourdes.",
    ),
    "rate_bank": ("Labank: achte {buy}, vann {sell}.", "Banks: buy at {buy}, sell at {sell}."),
    "rate_street": ("Nan lari: achte {buy}, vann {sell}.", "Street market: buy at {buy}, sell at {sell}."),
    "rate_old": ("Atansyon: to sa a gen plizyè jou.", "Careful: this rate is several days old."),
    "explain_sale": ("{readback}. Sa soti nan mesaj ou a: \"{said}\".", "{readback}. It comes from your message: \"{said}\"."),
    "explain_rate": (
        "Mwen konte {rate} goud pou 1 ({currency}).",
        "I count {rate} gourdes for 1 ({currency}).",
    ),
    "explain_prices": ("Ou pa t di yon total, kidonk mwen sèvi ak pri ou te ban mwen yo.", "You didn't say a total, so I used the prices you gave me."),
    "question_unknown": (
        "Mwen ka di w total yo, sa k pi vann, vant yon pwodwi, oswa konpare jou ak semèn. Kisa ou vle konnen?",
        "I can tell you totals, best sellers, a product's sales, or compare days or weeks. What would you like to know?",
    ),

    # Settings, export, delete (§4.7)
    "settings_time": ("Dakò ✓ Rezime a ap vini a {time}.", "OK ✓ The summary will come at {time}."),
    "settings_currency": ("Dakò ✓ Ou konte an {currency}.", "OK ✓ You count in {currency}."),
    "language_ask": ("Mwen pale kreyòl, franse ak angle. Ki lang ou vle?", "I speak Kreyòl, French and English. Which one would you like?"),
    "language_set": ("Dakò ✓ M ap reponn ou an kreyòl kounye a.", "OK ✓ I'll answer in English now."),
    "export_link": (
        "Men lyen pou wè ak telechaje tout done w (li bon pou {hours}è): {url}",
        "Here is a link to see and download all your data (valid {hours} hours): {url}",
    ),
    "delete_confirm_1": (
        "Ou vle efase tout vant ou, lis kredi a ak tout mesaj ou? Sa pa ka defèt. Reponn EFASE pou kontinye, oswa NON.",
        "Do you want to delete all your sales, credit list and messages? This can't be undone. Reply DELETE to continue, or NO.",
    ),
    "delete_confirm_2": (
        "Dènye fwa: m ap efase tout bagay kounye a. Reponn WI EFASE pou fini.",
        "Last check: I'll delete everything now. Reply YES DELETE to finish.",
    ),
    "delete_done": (
        "Tout done w efase. Mèsi paske w te itilize Kanè. Si w ekri m ankò, n ap kòmanse ak yon kaye vid.",
        "All your data is deleted. Thank you for using Kanè. If you write again, we'll start with an empty notebook.",
    ),
    "delete_cancelled": ("Dakò, mwen pa efase anyen.", "OK, I didn't delete anything."),

    # Reply policy (§4.2). The offer is off for the pilot (everyone stays in confirm mode).
    "quiet_offer": ("Ou vle m rete trankil sòf si yon bagay pa bon? Reponn TRANKIL oswa KENBE.", "Want me to stay quiet unless something looks wrong? Reply QUIET or KEEP."),
    "quiet_on": ("Dakò, m ap rete trankil. M ap ekri w sèlman si gen yon bagay.", "OK, I'll stay quiet and only write when something needs you."),
    "quiet_off": ("Dakò, m ap konfime chak vant.", "OK, I'll confirm every sale."),

    # Help, other, STOP (§5.1.1, §18)
    "help": (
        "Ou ka: voye yon vant (\"2 diri 100\"), mande \"konbyen m fè jodi a?\", di \"anile dènye a\", \"Jan pran 2 diri a kredi\", \"kiyès ki dwe m?\", \"taux du jour\", VOYE DONE M, EFASE TOUT, LANG, STOP.",
        "You can: send a sale (\"2 rice 100\"), ask \"how much today?\", say \"cancel the last one\", \"Jan took 2 rice on credit\", \"who owes me?\", \"exchange rate\", SEND MY DATA, DELETE EVERYTHING, LANGUAGE, STOP.",
    ),
    "other_reply": (
        "Mwen se Kanè, kaye lavant ou. Voye m yon vant tankou \"2 diri 100\", oswa mande \"konbyen m fè jodi a?\"",
        "I'm Kanè, your sales notebook. Send me a sale like \"2 rice 100\", or ask \"how much today?\"",
    ),
    "off_topic": (
        "Sa a, mwen pa ka ede w ladan l: se sèlman kaye lavant ou mwen kenbe. Si w gen yon vant pou ekri, mwen la.",
        "I can't help with that: I only keep your sales notebook. If you have a sale to write down, I'm here.",
    ),
    "privacy_reply": (
        "Mesaj ou yo ak vant ou yo estoke sou sèvè Kanè a. Yon sèvis AI li mesaj yo pou l konprann vant yo, epi ekip Kanè a ka wè yo pou l ede w. Nou pa vann done w. Tout detay yo: {url}",
        "Your messages and sales are stored on Kanè's server. An AI service reads the messages to understand the sales, and the Kanè team can see them to help you. We don't sell your data. All the details: {url}",
    ),
    "distress": (
        "Mwen regrèt sa anpil. Mwen se yon asistan otomatik, mwen pa ka ede w ak sa, men ou pa dwe rete pou kont ou: pale ak yon moun ou fè konfyans kounye a, oswa ale nan sant sante ki pi pre w la.",
        "I'm very sorry. I'm an automatic assistant and can't help with this, but please don't stay alone with it: talk to someone you trust now, or go to the nearest health centre.",
    ),
    "too_long": (
        "Mesaj la twò long pou mwen. Voye vant yo an plizyè ti mesaj, tanpri.",
        "That message is too long for me. Please send the sales in a few shorter messages.",
    ),
    "ask_name": ("Ki jan ou rele, e kisa ou vann? Egzanp: \"Mari, m vann diri\".", "What is your name, and what do you sell? Example: \"Mari, I sell rice\"."),
    "stop_ack": (
        "Dakò, mwen p ap voye w mesaj ankò. Ou ka toujou anrejistre vant. Reponn START pou m rekòmanse.",
        "OK, I won't send you messages. You can still log sales. Reply START to turn them back on.",
    ),
    "start_ack": ("Dakò ✓ M ap voye rezime a ankò chak swa.", "OK ✓ I'll send your summary again each evening."),
    "consent_yes": ("Mèsi ✓ Ou ka di STOP TRENING nenpòt lè.", "Thanks ✓ You can say STOP TRAINING anytime."),
    "consent_no": ("Dakò ✓ Mesaj ou yo p ap itilize pou fòmasyon.", "OK ✓ Your messages won't be used for training."),
}

# Words used inside composed text.
RANGE_NAMES = {
    "today": ("Jodi a", "Today", "Aujourd'hui"),
    "yesterday": ("Yè", "Yesterday", "Hier"),
    "this_week": ("Semèn sa a", "This week", "Cette semaine"),
    "last_week": ("Semèn pase", "Last week", "La semaine dernière"),
    "this_month": ("Mwa sa a", "This month", "Ce mois-ci"),
    "last_month": ("Mwa pase", "Last month", "Le mois dernier"),
    "last_7_days": ("7 dènye jou yo", "Last 7 days", "Les 7 derniers jours"),
    "all_time": ("Depi w kòmanse", "Since you started", "Depuis le début"),
}
WEEKDAYS = [("lendi", "Monday", "lundi"), ("madi", "Tuesday", "mardi"), ("mèkredi", "Wednesday", "mercredi"), ("jedi", "Thursday", "jeudi"),
            ("vandredi", "Friday", "vendredi"), ("samdi", "Saturday", "samedi"), ("dimanch", "Sunday", "dimanche")]
CURRENCY_NAMES = {"HTG": ("goud", "gourdes", "gourdes"), "HTD": ("dola ayisyen", "Haitian dollars", "dollars haïtiens"), "USD": ("dola ameriken", "US dollars", "dollars américains")}
CREDIT_UNKNOWN_NAME = ("Moun pa konnen", "Unknown customer", "Client inconnu")
AND = (" ak ", " and ", " et ")

LANG = 0  # 0 = Kreyòl (production). Tests may set 1 to read English.
CODES = {"ht": 0, "en": 1, "fr": 2}
_seller_lang: ContextVar[str | None] = ContextVar("seller_lang", default=None)


def use(language: str | None) -> None:
    """Answer in this seller's language from here on. Called each time a seller is loaded."""
    _seller_lang.set(language)


def lang() -> int:
    code = _seller_lang.get()
    return LANG if code is None else CODES[code]


def t(key: str, **kw) -> str:
    n = lang()
    text = FRENCH[key] if n == 2 else CATALOG[key][n]
    return text.format(**kw) if kw else text


def word(options: tuple[str, str, str]) -> str:
    return options[lang()]
