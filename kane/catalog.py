"""Seller-facing message catalog (spec §18).

Kreyòl is what sellers see. The English line next to each key is the source of meaning.
STATUS: the Kreyòl text is a first draft and MUST be checked by a native speaker before
December 24, 2026 (see the setup guide, "Before the pilot starts"). Change wording here only;
code never builds seller-facing sentences anywhere else.

Copy rules (§18): short sentences, numbers as digits, one question per message, at most 3 options.
"""
from __future__ import annotations

from contextvars import ContextVar

from .catalog_fr import (FREQ_NAMES_FR, FRENCH, LOAN_FR, MONTHS_FR, REPORT_FR, TOMORROW_FR, UNIT_NAMES_FR,
                         WEEKDAY_SHORT_FR)

# Telegram's menu: command -> (what the seller would have typed, (button text in Kreyòl, English, French))
TELEGRAM_MENU: dict[str, tuple[str, tuple[str, str, str]]] = {
    "total": ("konbyen m fè jodi a?", ("Total jodi a", "Today's total", "Total du jour")),
    "semen": ("konbyen m fè semèn sa a?", ("Total semèn nan", "This week's total", "Total de la semaine")),
    "kredi": ("kiyès ki dwe m?", ("Kiyès ki dwe m", "Who owes me", "Qui me doit")),
    "top": ("sa k pi vann semèn sa a", ("Sa k pi vann", "Best sellers", "Meilleures ventes")),
    "rapo": ("rapò", ("Rapò", "Report", "Rapport")),
    "to": ("taux du jour", ("To dola a jodi a", "Dollar rate today", "Taux du jour")),
    "lang": ("chanje lang", ("Lang / Language", "Language / Lang", "Langue / Lang")),
    "ed": ("ede m", ("Èd", "Help", "Aide")),
    "done": ("VOYE DONE M", ("Voye tout done m", "Send all my data", "Envoyer mes données")),
    "anile": ("anile dènye a", ("Anile dènye vant lan", "Cancel the last sale", "Annuler la dernière vente")),
}
# Always under the message box. /anile is left out: one wrong tap would cancel a sale.
TELEGRAM_BUTTONS = [["total", "semen"], ["kredi", "top"], ["rapo", "to"], ["lang", "ed"]]

# Open question -> the answers offered as buttons (Kreyòl, English, French). Each must work when typed too.
_YES_NO = (["Wi", "Non"], ["Yes", "No"], ["Oui", "Non"])
ANSWERS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "payment_match": _YES_NO, "supplier_match": _YES_NO, "supplier_same": _YES_NO,
    "clarify": _YES_NO, "customer_match": _YES_NO, "purchase_link_debt": _YES_NO, "dola_check": _YES_NO, "voice_confirm": _YES_NO, "signup_consent": _YES_NO,
    "signup_profile": (["Kreyòl", "Français", "English"],) * 3,
    "signup_currency": (["Goud", "Dola ayisyen"], ["Gourdes", "Haitian dollars"], ["Gourdes", "Dollars haïtiens"]),
    "signup_time": (["6è", "7è", "8è"], ["6pm", "7pm", "8pm"], ["18h", "19h", "20h"]),
    "amount_only": (["Pase"], ["Skip"], ["Passer"]),
    "language": (["Kreyòl", "Français", "English"],) * 3,
    # A read-back of entries (review.py): the pending kind is note_review, the button set follows its open question.
    "review_one": _YES_NO, "review_many": _YES_NO,
    "review_each": (["Chak", "Tout"], ["Each", "All"], ["Chaque", "Tout"]),
    "review_amount": (["Pase"], ["Skip"], ["Passer"]), "review_who": (["Pase"], ["Skip"], ["Passer"]),
    "review_unclear": (["Pase"], ["Skip"], ["Passer"]), "review_fix": (["Retire"], ["Remove"], ["Retirer"]),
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
    "need_code": (
        "Bonjou! Pou kounye a, Kanè mache ak kòd envitasyon. Si w gen yon kòd, voye l ban mwen.",
        "Hello! For now, Kanè works with invite codes. If you have a code, send it to me.",
    ),
    "code_not_valid": (
        "Kòd sa a pa mache ankò. Mande moun ki ba ou l la yon lòt kòd.",
        "That code doesn't work anymore. Ask the person who gave it to you for a new one.",
    ),
    "signup_full": (
        "Bonjou! Kanè gen anpil moun k ap enskri jodi a. Tanpri ekri nou ankò demen.",
        "Hello! Many people are signing up for Kanè today. Please write to us again tomorrow.",
    ),
    "paused": (
        "Kanè sispann pou kont ou pou kounye a. Nou kenbe mesaj ou yo. N ap fè w konnen lè l reprann.",
        "Kanè is paused for your account for now. We're keeping your messages. We'll let you know when it's back.",
    ),
    "nudge_first_sale": (
        "Bonjou {name}! Ou poko voye m okenn vant. Eseye kounye a: ekri sa w vann, egzanp \"2 diri 100\".",
        "Hi {name}! You haven't sent me a sale yet. Try now: write what you sold, for example \"2 rice 100\".",
    ),
    "report_tip": (
        "Konsèy: ekri RAPÒ pou w wè lavant ou pou jodi a, RAPÒ SEMÈN pou semèn nan, oswa RAPÒ MWA pou mwa a.",
        "Tip: write REPORT to see your sales for today, REPORT WEEK for the week, or REPORT MONTH for the month.",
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
        "Tout bagay pare! Voye m chak vant lè l fèt, pa tèks, oswa pa mesaj vokal. Egzanp: \"2 diri 1 lwil 100\". Mwen ap voye rezime a chak swa a {time}. Reponn STOP nenpòt lè pou m sispann voye mesaj.",
        "All set! Send me each sale as it happens, by text, or by voice note. Example: \"2 rice 1 oil 100\". I'll send your summary each evening at {time}. Reply STOP anytime to stop my messages.",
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
    "voice_too_long": ("Mesaj vokal sa a twò long. Voye yon ki pi kout, oswa ekri l.",
                       "That voice note is too long. Please send a shorter one, or type it."),
    "voice_retype_answer": ("Dakò. Tanpri ekri repons lan.", "OK. Please type your answer."),
    "voice_type_yes": ("Pou konfime sa m tande a, tanpri ekri WI oswa NON.", "To confirm what I heard, please type YES or NO."),
    "voice_english": (
        "Pou mesaj vokal, mwen konprann anglè sèlman pou kounye a. Tanpri pale anglè, egzanp: \"I sold two rice for sixty\". Oswa ekri vant lan an kreyòl.",
        "For voice notes, I only understand English for now. Please speak English, for example: \"I sold two rice for sixty\". Or type the sale.",
    ),
    "voice_heard": ("Mwen tande: \"{transcript}\"", "I heard: \"{transcript}\""),
    "voice_unclear": ("Mwen pa byen tande mesaj vokal la. Eseye ankò, pale toupre telefòn nan, oswa ekri l.",
                      "I couldn't make out that voice note. Please try again close to the phone, or type it."),
    "voice_split": ("Mwen tande: \"{transcript}\"\nSe twòp bagay nan yon sèl mesaj pou m. Voye chak vant, acha oswa dèt apa, "
                    "pa egzanp: \"m achte 3 mamit diri 450 goud\".",
                    "I heard: \"{transcript}\"\nThat's too many things in one message for me. Send each sale, purchase or debt "
                    "on its own, for example: \"I bought 3 mamit rice 450 gourdes\"."),
    "voice_later": ("Mwen pa ka koute mesaj vokal ankò jodi a. Tanpri ekri l.",
                    "I can't listen to more voice notes today. Please type it."),
    "voice_type_this": ("Pou efase tout done w, tanpri ekri repons lan.", "To delete all your data, please type your answer."),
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
    "answer_split": ("{cash} nan vant kach, {credit} a kredi.", "{cash} from cash sales, {credit} on credit."),
    "answer_in_hand": ("Kliyan remèt {paid} sou kredi. Lajan ki rantre nan men w: {in_hand}.",
                       "Customers paid back {paid} of credit. Money that came into your hands: {in_hand}."),
    "answer_product_gap": ("{n} ladan yo te vann ansanm ak lòt bagay pou yon sèl total, kidonk kòb {product} pou kont li pi wo.",
                           "{n} of these were sold with other items for one total, so the amount for {product} alone is higher."),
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
    "report_link": (
        "Men rapò lavant ou pou {period}: {url}\nNan paj la, ou ka chwazi yon jou, yon semèn oswa yon mwa. Lyen an bon pou {hours}è.",
        "Here is your sales report for {period}: {url}\nOn the page you can pick a day, a week or a month. The link works for {hours} hours.",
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
        "Men sa ou ka voye m:\n"
        "- Yon vant: \"2 diri 100\"\n"
        "- Total jodi a: \"konbyen m fè jodi a?\"\n"
        "- Anile: \"anile dènye a\"\n"
        "- Kredi: \"Jan pran 2 diri a kredi\"\n"
        "- Moun ki dwe w: \"kiyès ki dwe m?\"\n"
        "- To dola a: \"taux du jour\"\n"
        "- Rapò: RAPÒ, RAPÒ SEMÈN, RAPÒ MWA\n"
        "- Done w: VOYE DONE M, EFASE TOUT\n"
        "- Lang: LANG\n"
        "- Sispann mesaj yo: STOP",
        "Here's what you can send me:\n"
        "- A sale: \"2 rice 100\"\n"
        "- Today's total: \"how much today?\"\n"
        "- Cancel: \"cancel the last one\"\n"
        "- Credit: \"Jan took 2 rice on credit\"\n"
        "- Who owes you: \"who owes me?\"\n"
        "- Dollar rate: \"exchange rate\"\n"
        "- Reports: REPORT, REPORT WEEK, REPORT MONTH\n"
        "- Your data: SEND MY DATA, DELETE EVERYTHING\n"
        "- Language: LANGUAGE\n"
        "- Stop messages: STOP",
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
    # Seller tools (v1.2). Kreyòl drafts: check with a native speaker like the rest.
    # 1. Purchases and profit
    "purchase_ack": ("Acha anrejistre ✓ {readback}", "Purchase saved ✓ {readback}"),
    "purchase_ack_from": ("Acha anrejistre ✓ {readback}, nan men {supplier}", "Purchase saved ✓ {readback}, from {supplier}"),
    "purchase_amount_saved": ("Dakò ✓ {readback}", "OK ✓ {readback}"),
    "purchase_owed": ("Ou dwe {supplier} {balance} kounye a.", "You now owe {supplier} {balance}."),
    "purchase_cost_unit": ("Chak {unit} {product} koute w {cost}.", "Each {unit} of {product} costs you {cost}."),
    "purchase_unclear": ("M pa konprann acha sa a. Ekri l konsa: \"m achte 1 sak diri 3500\".",
                         "I didn't understand that purchase. Write it like this: \"bought 1 sack rice 3500\"."),
    "ask_purchase_amount": ("Konbyen ou peye pou li?", "How much did you pay for it?"),
    "ask_earlier_purchase_amount": ("Ou poko di m pri {readback} ou te achte {day} an. Konbyen ou te peye pou li?",
                                    "You haven't told me the price of the {readback} you bought {day}. How much did you pay for it?"),
    "ask_purchase_amount_separate": ("Dakò, se 2 bagay apa. Konbyen ou peye pou acha sa a?",
                                     "OK, those are separate. How much did you pay for this purchase?"),
    "ask_purchase_amount_credit": ("Dakò, a kredi. Konbyen li koute?", "OK, on credit. How much does it cost?"),
    "reask_purchase_amount": ("M pa konprann pri a. Konbyen ou peye pou acha sa a? Ekri yon chif, pa egzanp \"1500\" oswa \"$300 ayisyen\".",
                              "I didn't get the price. How much did you pay for this purchase? Write a number, for example \"1500\" or \"$300 Haitian\"."),
    "ask_purchase_link_debt": ("Èske {amount} ou dwe {supplier} la se pou acha sa a ({readback})? Reponn WI oswa NON.",
                               "Is the {amount} you owe {supplier} for this purchase ({readback})? Reply YES or NO."),
    "purchase_linked": ("Dakò ✓ {readback}, a kredi nan men {supplier}. Total ou dwe l: {balance}.",
                        "OK ✓ {readback}, on credit from {supplier}. Total you owe them: {balance}."),
    "purchase_date_saved": ("Dakò ✓ M mete acha a pou {day}.", "OK ✓ I dated the purchase {day}."),
    "reask_yes_no": ("M pa t konprann. {q}", "I didn't understand. {q}"),
    "reask_generic": ("M pa t konprann repons lan. {q}", "I didn't understand that answer. {q}"),
    "ask_purchase_supplier": ("Nan men ki moun ou achte l a kredi a?", "Who did you buy it from on credit?"),
    "ask_factor": ("Yon {bulk} {product} bay konbyen {sunit}?", "How many {sunit} of {product} are in one {bulk}?"),
    "factor_saved": ("Dakò ✓ 1 {bulk} {product} = {factor} {sunit}. Chak {sunit} koute w {cost}.",
                     "OK ✓ 1 {bulk} of {product} = {factor} {sunit}. Each {sunit} costs you {cost}."),
    "factor_saved_nocost": ("Dakò ✓ 1 {bulk} {product} = {factor} {sunit}.", "OK ✓ 1 {bulk} of {product} = {factor} {sunit}."),
    "purchase_voided": ("Dakò, m anile dènye acha a: {readback}", "OK, I cancelled the last purchase: {readback}"),
    "no_purchase": ("Ou poko anrejistre okenn acha.", "You haven't logged any purchases yet."),
    "profit_answer": ("{range}: ou fè {profit} benefis sou {revenue} lavant ({margin}%).",
                      "{range}: you made {profit} profit on {revenue} of sales ({margin}%)."),
    "profit_loss": ("{range}: ou pèdi {loss} sou {revenue} lavant. Gade pri ou vann yo.",
                    "{range}: you lost {loss} on {revenue} of sales. Check your selling prices."),
    "profit_no_sales": ("{range}: pa gen vant ki gen pri acha pou m kalkile benefis.",
                        "{range}: no sales with a purchase cost, so I can't work out profit."),
    "profit_none": ("Pou m ka di w benefis ou, voye m sa ou achte. Egzanp: \"m achte 1 sak diri 3500\".",
                    "To tell you your profit, send me what you buy. Example: \"bought 1 sack rice 3500\"."),
    "profit_top": ("Sa k bay plis: {list}.", "Most profit: {list}."),
    "profit_uncovered": ("{n} vant ({amount}) pa ladan l paske m pa konn pri acha {products}.",
                         "{n} sales ({amount}) aren't counted because I don't know the cost of {products}."),
    # 4. Price memory
    "price_up": ("{product}: {cost} pou yon {unit}, sa monte {pct}% depi {date} ({prev}).",
                 "{product}: {cost} per {unit}, up {pct}% since {date} ({prev})."),
    "price_down": ("{product}: {cost} pou yon {unit}, sa desann {pct}% depi {date} ({prev}).",
                   "{product}: {cost} per {unit}, down {pct}% since {date} ({prev})."),
    "price_same": ("{product}: {cost} pou yon {unit}, menm pri ak {date}.", "{product}: {cost} per {unit}, same as {date}."),
    "price_suggest": ("Pou w kenbe menm benefis la, vann {unit} {product} la {suggest} (kounye a {price}).",
                      "To keep the same profit, sell the {unit} of {product} at {suggest} (now {price})."),
    "cost_lookup": ("Dènye fwa ou achte {product}: {list}.", "Last times you bought {product}: {list}."),
    "cost_lookup_none": ("M pa jwenn okenn acha {product}.", "I found no purchase of {product}."),
    # 3. Supplier debts
    "supplier_debt": ("Dakò ✓ ou dwe {supplier} {amount}. Total ou dwe l: {balance}.",
                      "OK ✓ you owe {supplier} {amount}. Total you owe them: {balance}."),
    "supplier_paid": ("Ou peye {supplier} {amount} ✓ Ou dwe l {balance} toujou.",
                      "You paid {supplier} {amount} ✓ You still owe {balance}."),
    "supplier_paid_off": ("Ou peye {supplier} {amount} ✓ Ou pa dwe l anyen ankò.",
                          "You paid {supplier} {amount} ✓ You owe them nothing now."),
    "supplier_advance": ("Ou peye {supplier} {amount} ✓ Ou gen {credit} davans avè l.",
                         "You paid {supplier} {amount} ✓ You have {credit} paid ahead with them."),
    "supplier_cleared": ("Dakò, ou pa dwe {supplier} anyen ankò ✓", "OK, you owe {supplier} nothing now ✓"),
    "supplier_unknown": ("M pa jwenn {supplier} nan moun ou dwe yo.", "I can't find {supplier} among the people you owe."),
    "not_supplier_but_customer": ("Ou pa dwe {name} anyen. Se {name} ki dwe w: ekri \"konbyen {name} dwe m?\"",
                                  "You don't owe {name} anything. {name} owes you: ask \"how much does {name} owe me?\""),
    "who_i_owe": ("Ou dwe {n} moun, {total} an tout:\n{list}", "You owe {n} people, {total} in all:\n{list}"),
    "who_i_owe_none": ("Ou pa dwe pèsonn ✓", "You don't owe anyone ✓"),
    "supplier_balance": ("Ou dwe {supplier} {balance}.", "You owe {supplier} {balance}."),
    "supplier_balance_zero": ("Ou pa dwe {supplier} anyen ✓", "You owe {supplier} nothing ✓"),
    "supplier_balance_adv": ("Ou pa dwe {supplier} anyen. Ou gen {credit} davans avè l.",
                             "You owe {supplier} nothing. You have {credit} paid ahead with them."),
    # 2. Sòl
    "sol_ask_share": ("Konbyen ou mete chak fwa nan sòl la?", "How much do you put in the sòl each time?"),
    "sol_ask_freq": ("Ou peye chak jou, chak semèn oswa chak mwa?", "Do you pay every day, every week or every month?"),
    "sol_ask_hands": ("Konbyen moun ki nan sòl la?", "How many people are in the sòl?"),
    "sol_ask_turn": ("Ki nimewo men pa w? (1 rive {hands})", "Which turn is yours? (1 to {hands})"),
    "sol_bad_hands": ("Yon sòl gen ant 2 ak 100 moun. Konbyen moun ki ladan l?", "A sòl has 2 to 100 people. How many are in it?"),
    "sol_started": ("Sòl anrejistre ✓ {share} {freq}, {hands} moun. Men pa w se nimewo {turn}: {date}, ou touche {payout}.",
                    "Sòl saved ✓ {share} {freq}, {hands} people. Your turn is number {turn}: {date}, you collect {payout}."),
    "sol_replaced": ("Ansyen sòl la fèmen.", "The old sòl is closed."),
    "sol_backlog": ("Sòl la gentan fè {n} tou. Ekri \"m peye sol\" pou chak tou ou te peye deja.",
                    "The sòl has already had {n} rounds. Send \"paid sol\" for each round you already paid."),
    "sol_reminders_on": ("M ap raple w jou pou w peye ak jou men pa w.", "I'll remind you on payment days and on your turn."),
    "sol_status": ("Sòl {share} {freq}, {hands} moun: ou peye {paid_n} sou {due_n} tou ki pase.",
                   "Sòl {share} {freq}, {hands} people: you paid {paid_n} of the {due_n} rounds so far."),
    "sol_behind": ("Ou an reta {n} tou ({amount}).", "You're behind by {n} rounds ({amount})."),
    "sol_up_to_date": ("Ou ajou ✓", "You're up to date ✓"),
    "sol_next": ("Pwochen peman: {date}.", "Next payment: {date}."),
    "sol_turn_future": ("Men pa w (nimewo {turn}): {date}, {payout}.", "Your turn (number {turn}): {date}, {payout}."),
    "sol_turn_past": ("Men pa w te {date}. Ekri \"m touche sol\" lè w resevwa l.",
                      "Your turn was {date}. Send \"got the sol\" when you receive it."),
    "sol_turn_done": ("Ou gentan touche {received} ✓", "You already collected {received} ✓"),
    "sol_paid": ("Peman sòl anrejistre ✓ {amount}. Ou peye {paid_n} sou {hands}.",
                 "Sòl payment saved ✓ {amount}. You've paid {paid_n} of {hands}."),
    "sol_received": ("Bravo! Ou touche sòl la: {amount} ✓", "Well done! You collected the sòl: {amount} ✓"),
    "sol_stopped": ("Sòl la fèmen ✓ Ou te peye {paid}, ou te touche {received}.",
                    "The sòl is closed ✓ You paid {paid} and collected {received}."),
    "sol_none": ("Ou pa gen sòl anrejistre. Egzanp: \"m nan yon sol 250 chak jou, 20 moun, men pa m se 5\".",
                 "You have no sòl saved. Example: \"I'm in a sol 250 every day, 20 people, my turn is 5\"."),
    "sol_remind_pay": ("Bonjou! Jodi a se jou sòl: {share}. Ekri \"m peye sol\" lè w peye.",
                       "Good morning! Today is sòl day: {share}. Send \"paid sol\" once you pay."),
    "sol_remind_turn": ("Bonjou! Jodi a se men pa w nan sòl la: {payout}. Ekri \"m touche sol\" lè w resevwa l.",
                        "Good morning! Today is your turn in the sòl: {payout}. Send \"got the sol\" when you receive it."),
    # 6. Market-closed days
    "market_closed": ("Dakò ✓ mache a pa t fèt {day}. Jou sa a p ap konte nan mwayèn ou.",
                      "OK ✓ no market {day}. That day won't count in your averages."),
    "market_closed_why": ("Dakò ✓ mache a pa t fèt {day} ({reason}). Jou sa a p ap konte nan mwayèn ou.",
                          "OK ✓ no market {day} ({reason}). That day won't count in your averages."),
    "market_closed_sales": ("Ou gen {n} vant {day} toujou: yo rete nan total ou.",
                            "You still have {n} sales {day}: they stay in your totals."),
    "market_open": ("Dakò ✓ mache a te fèt {day}.", "OK ✓ the market was open {day}."),
    "market_open_none": ("{day} pa t make fèmen.", "{day} wasn't marked closed."),
    "market_day_unclear": ("Ki jou mache a pa t fèt? Egzanp: \"mache pa t fet ye\".",
                           "Which day was there no market? Example: \"no market yesterday\"."),
    # 5. Loan record page
    "loan_consent": ("M ap fè yon paj ak chif ou yo pou w montre yon mikrokredi oswa yon bank: lavant, acha, benefis, sòl. "
                     "Pa gen non kliyan ni nimewo telefòn ou. Paj la dire {days} jou. Ou dakò? (WI/NON)",
                     "I'll make a page with your figures to show a microlender or a bank: sales, purchases, profit, sòl. "
                     "No customer names and not your phone number. The page lasts {days} days. OK? (YES/NO)"),
    "loan_link": ("Men paj ou a ({days} jou): {url}\nVoye lyen an bay moun ou vle a sèlman. Ekri FÈMEN FÈY PRÈ pou fèmen l.",
                  "Here is your page ({days} days): {url}\nSend the link only to the person you choose. Send CLOSE LOAN PAGE to close it."),
    "loan_declined": ("Dakò, m pa fè paj la.", "OK, I won't make the page."),
    "loan_off": ("Paj la fèmen ✓ Lyen an pa mache ankò.", "The page is closed ✓ The link doesn't work any more."),
    "loan_off_none": ("Ou pa gen paj ki louvri.", "You have no open page."),
    # Evening summary additions
    "summary_profit": ("Benefis jodi a: {profit} ({margin}%).", "Today's profit: {profit} ({margin}%)."),
    "summary_loss": ("Jodi a ou pèdi {loss} sou sa ou vann.", "Today you lost {loss} on what you sold."),
    "summary_owe": ("Ou dwe machann ou yo {total}.", "You owe your suppliers {total}."),
    "summary_sol_tomorrow": ("Demen se jou sòl: {share}.", "Tomorrow is sòl day: {share}."),
    "summary_sol_turn_tomorrow": ("Demen se men pa w nan sòl la: {payout}.", "Tomorrow is your turn in the sòl: {payout}."),
    "summary_closed": ("Mache a pa t fèt jodi a, kidonk m pa konpare l ak yè.",
                       "There was no market today, so I'm not comparing it with yesterday."),
    "help_tools": (
        "Lòt bagay:\n"
        "- Acha: \"m achte 1 sak diri 3500\"\n"
        "- Benefis: \"benefis semèn sa a\"\n"
        "- Sa ou dwe: \"m dwe Madan Jak 3000\", \"ki moun m dwe?\"\n"
        "- Sòl: \"m nan yon sòl 250 chak jou, 20 moun, men pa m se 5\", \"m peye sòl\"\n"
        "- Jou san mache: \"mache pa t fèt jodi a\"\n"
        "- Fèy pou prè: FÈY PRÈ",
        "More:\n"
        "- Purchases: \"bought 1 sack rice 3500\"\n"
        "- Profit: \"profit this week\"\n"
        "- What you owe: \"I owe Madan Jak 3000\", \"who do I owe?\"\n"
        "- Sòl: \"I'm in a sol 250 every day, 20 people, my turn is 5\", \"paid sol\"\n"
        "- No market: \"no market today\"\n"
        "- Loan page: LOAN PAGE",
    ),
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
WEEKDAY_SHORT = [("Le", "Mo"), ("Ma", "Tu"), ("Me", "We"), ("Je", "Th"), ("Va", "Fr"), ("Sa", "Sa"), ("Di", "Su")]
MONTHS = [("janvye", "January"), ("fevriye", "February"), ("mas", "March"), ("avril", "April"), ("me", "May"),
          ("jen", "June"), ("jiyè", "July"), ("out", "August"), ("septanm", "September"), ("oktòb", "October"),
          ("novanm", "November"), ("desanm", "December")]

# Words on the sales report page (kane/report.py). Same rule as above: Kreyòl first, checked by a native speaker.
REPORT = {
    "title": ("Rapò lavant", "Sales report"),
    "period": ("Peryòd", "Period"),
    "tab_day": ("Jou", "Day"),
    "tab_week": ("Semèn", "Week"),
    "tab_month": ("Mwa", "Month"),
    "earlier": ("Anvan", "Earlier"),
    "later": ("Apre", "Later"),
    "in_progress_day": ("Jounen an poko fini: chif yo rive jis {time}.", "The day isn't over: figures up to {time}."),
    "in_progress_week": ("Semèn nan poko fini: chif yo rive jis jodi a {time}.", "The week isn't over: figures up to today {time}."),
    "in_progress_month": ("Mwa a poko fini: chif yo rive jis jodi a {time}.", "The month isn't over: figures up to today {time}."),
    "you_sold": ("Ou vann", "You sold"),
    "vs_day": ("yè", "yesterday"),
    "vs_week": ("semèn anvan an", "the week before"),
    "vs_month": ("mwa anvan an", "the month before"),
    "vs_day_so_far": ("yè menm lè a", "yesterday at this time"),
    "vs_week_so_far": ("menm jou yo semèn anvan an", "the same days last week"),
    "vs_month_so_far": ("menm jou yo mwa anvan an", "the same days last month"),
    "more_than": ("plis pase {ref}", "more than {ref}"),
    "less_than": ("mwens pase {ref}", "less than {ref}"),
    "same_as": ("menm jan ak {ref}", "same as {ref}"),
    "no_compare": ("Pa t gen vant {ref}", "No sales {ref}"),
    "n_sales": ("{n} vant", "{n} sales"),
    "sales_word": ("vant", "sales"),
    "days_open": ("ou vann {n} jou sou {total}", "sales on {n} of {total} days"),
    "money": ("Lajan", "Money"),
    "cash": ("Vann kach", "Cash sales"),
    "credit_given": ("Bay kredi", "Credit given"),
    "credit_note": ("Ou bay {amount} kredi tou: kòb sa a poko nan men w.",
                    "You also gave {amount} on credit: that money isn't in your hands yet."),
    "credit_paid": ("Kredi yo peye w", "Credit paid back"),
    "in_hand": ("Lajan ki rantre nan men w", "Money that came into your hands"),
    "chart_hour": ("Vant pa lè", "Sales by hour"),
    "chart_day": ("Vant chak jou", "Sales each day"),
    "chart_aria": ("Graf vant. Pi bon moman: {best}, {amount}.", "Sales chart. Best: {best}, {amount}."),
    "avg_line": ("Liy pwentiye a se mwayèn nan", "The dotted line is the average"),
    "avg_sale": ("Mwayèn pa vant", "Average sale"),
    "biggest_sale": ("Pi gwo vant", "Biggest sale"),
    "avg_day": ("Mwayèn pa jou", "Average per day"),
    "best_day": ("Pi bon jou", "Best day"),
    "best_hour": ("Lè ou vann plis: {hour}", "Your busiest hour: {hour}"),
    "day_by_day": ("Wè chif chak jou", "See each day's figures"),
    "col_day": ("Jou", "Day"),
    "col_sales": ("Vant", "Sales"),
    "col_amount": ("Kòb", "Amount"),
    "best_sellers": ("Sa k pi vann", "Best sellers"),
    "qty_sold": ("{q} vann", "{q} sold"),
    "others": ("{n} lòt pwodwi", "{n} other products"),
    "product_gap": ("Kèk vant gen plizyè pwodwi ak yon sèl pri: kòb yo konte nan total la, men pa pou chak pwodwi.",
                    "Some sales have several products and one price: their money is in the total, but not split by product."),
    "all_sales": ("Tout vant yo ({n})", "All sales ({n})"),
    "more_sales": ("Ak {n} lòt vant pi bonè.", "And {n} earlier sales."),
    "tag_credit": ("Kredi", "Credit"),
    "tag_return": ("Retou", "Return"),
    "tag_check": ("Pou tcheke", "To check"),
    "owed_now": ("Moun ki dwe w kounye a", "Owed to you now"),
    "debt_people": ("{n} moun", "{n} people"),
    "debt_more": ("Ak {n} lòt moun. Ekri KREDI pou wè tout lis la.", "And {n} more people. Send CREDIT for the full list."),
    "to_check": ("Pou tcheke", "To check"),
    "check_returns": ("{n} retou ({amount}) retire nan total la.", "{n} returns ({amount}) taken off the total."),
    "check_voided": ("{n} vant ou te anile pa konte.", "{n} cancelled sales are not counted."),
    "check_unpriced": ("{n} vant pa gen pri, kidonk total la ka pi piti pase sa ou te vann vre.",
                       "{n} sales have no price, so the total may be lower than what you really sold."),
    "check_flagged": ("{n} vant make pou ou tcheke pri yo.", "{n} sales are flagged for you to check the price."),
    "empty": ("Pa gen vant anrejistre pou {period}.", "No sales recorded for {period}."),
    "not_profit": ("Chif sa yo se lavant, pa benefis: Kanè pa konnen konbyen ou te peye machandiz yo.",
                   "These figures are sales, not profit: Kanè doesn't know what you paid for your goods."),
    "made_at": ("Fèt {time}", "Made {time}"),
    "profit_title": ("Benefis", "Profit"),
    "profit_big": ("Ou fè benefis", "Your profit"),
    "profit_loss_big": ("Ou pèdi", "Your loss"),
    "profit_sales": ("Lavant ki gen pri acha", "Sales with a known cost"),
    "profit_cost": ("Sa machandiz yo te koute w", "What the goods cost you"),
    "profit_margin": ("{pct}% sou chak goud ou vann", "{pct}% of each gourde you sold"),
    "profit_by_product": ("Benefis pa pwodwi", "Profit by product"),
    "profit_gap": ("{n} vant ({amount}) pa ladan l: m pa konn pri acha {products}.",
                   "{n} sales ({amount}) aren't included: I don't know the cost of {products}."),
    "profit_none_period": ("Pa gen vant nan peryòd sa a ki gen pri acha.", "No sales in this period have a known cost."),
    "profit_note": ("Benefis la kalkile ak pri acha ou voye ban mwen yo. Depans tankou transpò pa ladan l.",
                    "Profit uses the purchase prices you sent me. Costs like transport aren't included."),
    "you_owe": ("Ou dwe machann ou yo", "You owe your suppliers"),
    "owe_people": ("{n} machann", "{n} suppliers"),
    "sol_title": ("Sòl ou", "Your sòl"),
    "sol_line": ("{share} {freq} · {hands} moun", "{share} {freq} · {hands} people"),
    "sol_paid_of": ("Ou peye {paid} sou {hands}", "You paid {paid} of {hands}"),
    "sol_behind": ("An reta {n} tou ({amount})", "Behind by {n} rounds ({amount})"),
    "sol_ok": ("Ou ajou", "Up to date"),
    "sol_next": ("Pwochen peman", "Next payment"),
    "sol_turn": ("Men pa w", "Your turn"),
    "sol_turn_val": ("{date} · {payout}", "{date} · {payout}"),
    "sol_collected": ("Ou touche {amount}", "You collected {amount}"),
    "sol_legend": ("● peye  ○ poko peye  ★ men pa w", "● paid  ○ not paid  ★ your turn"),
    "closed_tag": ("Pa t gen mache", "No market"),
    "closed_day_banner": ("Mache a pa t fèt jou sa a{reason}.", "There was no market that day{reason}."),
    "closed_note": ("{n} jou san mache pa konte nan mwayèn nan.", "{n} days without a market aren't counted in the average."),
    "all_data": ("Wè tout done w", "See all your data"),
}
UNIT_NAMES = {"unit": ("pyès", "piece"), "sak": ("sak", "sack"), "mamit": ("mamit", "mamit"), "ti mamit": ("ti mamit", "small mamit"),
              "lb": ("liv", "pound"), "galon": ("galon", "gallon"), "boutey": ("boutèy", "bottle"), "pake": ("pakè", "pack"),
              "gode": ("gode", "cup"), "kes": ("kès", "case"), "bwat": ("bwat", "box"), "bal": ("bal", "bale"),
              "douzen": ("douzèn", "dozen"), "kilo": ("kilo", "kilo")}
FREQ_NAMES = {"day": ("chak jou", "every day"), "week": ("chak semèn", "every week"), "month": ("chak mwa", "every month")}
TOMORROW = ("demen", "tomorrow")
CURRENCY_NAMES = {"HTG": ("goud", "gourdes", "gourdes"), "HTD": ("dola ayisyen", "Haitian dollars", "dollars haïtiens"), "USD": ("dola ameriken", "US dollars", "dollars américains")}
CREDIT_UNKNOWN_NAME = ("Moun pa konnen", "Unknown customer", "Client inconnu")
AND = (" ak ", " and ", " et ")

# Loan record page (tool 5): read by a lender, so it explains itself.
LOAN = {
    "title": ("Fèy lavant pou prè", "Sales record for a loan"),
    "since": ("Kaye a kòmanse {date}.", "Records start {date}."),
    "no_records": ("Poko gen lavant nan kaye a.", "No sales recorded yet."),
    "ref": ("Kòd fèy la:", "Page code:"),
    "short_record": ("Atansyon: se sèlman {n} jou chif. Sa poko ase pou konnen ki jan biznis la mache.",
                     "Note: only {n} days of records. That's too few to judge the business."),
    "avg_month": ("Lavant pa mwa, an mwayèn ({n} mwa ki fini)", "Average sales per full month (over {n})"),
    "avg_days": ("Anviwon {n} jou mache pa mwa", "About {n} market days a month"),
    "by_month": ("Mwa pa mwa", "Month by month"),
    "current_month": ("Dènye kolòn nan: mwa sa a jis {date}.", "Last column: this month up to {date}."),
    "partial_month": ("* Kaye a kòmanse {date}, kidonk mwa sa a pa konplè.", "* Records start {date}, so that month is not complete."),
    "row_sales": ("Lavant", "Sales"),
    "row_n": ("Kantite vant", "Number of sales"),
    "row_days": ("Jou mache", "Market days"),
    "row_avg": ("Mwayèn pa jou mache", "Average per market day"),
    "row_purchases": ("Acha machandiz", "Stock bought"),
    "row_profit": ("Benefis (estimasyon)", "Profit (estimate)"),
    "row_credit": ("Kredi bay kliyan", "Credit given to customers"),
    "row_repaid": ("Kredi kliyan remèt", "Credit paid back"),
    "row_suppliers": ("Peye founisè", "Paid to suppliers"),
    "row_sol": ("Peye nan sòl", "Paid into sòl"),
    "how_title": ("Kijan pou li chif yo", "How to read the figures"),
    "note_avg": ("Yon jou mache se yon jou ki gen omwen yon vant. Jou machann nan di pa t gen mache pa konte.",
                 "A market day is a day with at least one sale. Days the seller marked as no market are not counted."),
    "note_profit": ("Benefis la se lavant mwens sa machandiz yo te koute, sèlman pou vant ki gen yon pri acha. "
                    "Li pa retire depans tankou transpò oswa lwaye.",
                    "Profit is sales minus what the goods cost, only for sales with a known purchase price. "
                    "It doesn't take off costs like transport or rent."),
    "note_closed": ("Gen jou ki te make \"pa gen mache\" nan peryòd sa a.", "Some days in this period were marked \"no market\"."),
    "note_sol": ("Sòl kounye a: {share} {freq}. Li peye {paid} men sou {due} ki te dwe deja.",
                 "Current sòl: {share} {freq}. Paid {paid} of the {due} rounds due so far."),
    "not_audited": ("Chif sa yo se sa machann nan te ekri nan Kanè chak jou. Pèsonn pa verifye yo.",
                    "These figures are what the seller recorded in Kanè day by day. Nobody has audited them."),
    "privacy": ("Fèy la pa montre non kliyan, non founisè, ni nimewo telefòn.",
                "The page shows no customer names, supplier names or phone numbers."),
    "made_at": ("Fèt {time} · lyen an mache jis {until}", "Made {time} · link works until {until}"),
    "gone_title": ("Paj sa a fèmen", "This page is closed"),
    "gone_body": ("Lyen an fin pase dat li oswa machann nan fèmen l. Mande l yon nouvo lyen.",
                  "The link has expired or the seller closed it. Ask the seller for a new link."),
}

# Sentences added with the December 2026 review fixes. Like the rest: first drafts for a native speaker to check.
CATALOG.update({
    # SMS one-time codes. Kept short and in plain SMS letters: each is a paid message.
    "sms_code": (
        "Kanè: kòd ou se {code}. Reponn ak kòd sa a pou konfime nimewo w.",
        "Kanè: your code is {code}. Reply with this code to confirm your number.",
    ),
    "sms_confirmed": ("Nimewo w konfime ✓ Voye mesaj ou a ankò.", "Number confirmed ✓ Please send your message again."),
    "delete_confirm_sms": (
        "Pou efase tout done w nèt, reponn ak kòd sa a: {code}. Nenpòt lòt repons anile.",
        "To delete all your data for good, reply with this code: {code}. Any other reply cancels.",
    ),
    "delete_sms_later": ("Mwen pa ka voye yon lòt kòd kounye a. Eseye ankò pita.", "I can't send another code right now. Please try again later."),
    "sale_pick": (
        "Mwen jwenn {n} vant bò lè sa a:\n{options}\nKilès ladan yo? Reponn ak nimewo li.",
        "I found {n} sales around that time:\n{options}\nWhich one? Reply with its number.",
    ),
    "supplier_same": (
        "Èske {new} se menm founisè ak {old}? Reponn WI oswa NON.",
        "Is {new} the same supplier as {old}? Reply YES or NO.",
    ),
    "supplier_merged": (
        "Dakò, se {old} ✓ Ou dwe {old} {balance} kounye a.",
        "OK, {old} ✓ You owe {old} {balance} now.",
    ),
    "delete_backups": (
        "Kopi sekirite yo ap kenbe done yo jiska {days} jou ankò; apre sa yo disparèt nèt.",
        "The backup copies keep the data for up to {days} more days; after that it is gone for good.",
    ),
    "sale_time_none": (
        "Mwen pa jwenn vant bò {time}. Mwen pa chanje anyen.",
        "I couldn't find a sale around {time}. I changed nothing.",
    ),
    # Reading a note back by its meaning (review.py): one line per entry, one question about what is unclear.
    # Kreyòl drafts: check with a native speaker like the rest.
    "review_sale": ("Vant: {goods}",
                   "Sale: {goods}"),
    "review_credit": ("{customer} pran a kredi: {goods}",
                     "{customer} took on credit: {goods}"),
    "review_credit_nobody": ("Vant a kredi: {goods}",
                            "Credit sale: {goods}"),
    "review_return": ("Retou: {goods}",
                     "Return: {goods}"),
    "review_purchase": ("Acha: {goods}",
                       "Purchase: {goods}"),
    "review_each": (", {price} chak",
                   ", {price} each"),
    "review_from": (", nan men {supplier}",
                   ", from {supplier}"),
    "review_on_credit": (", a kredi",
                        ", on credit"),
    "review_paid_part": (" (ou bay {amount} deja)",
                        " (you paid {amount} already)"),
    "review_due": (", l ap peye {day}",
                  ", will pay {day}"),
    "review_payment": ("{customer} peye w {amount}",
                      "{customer} paid you {amount}"),
    "review_payment_all": ("{customer} peye tout sa l te dwe w",
                          "{customer} paid everything they owed you"),
    "review_forgiven": ("{customer} pa dwe w anyen ankò",
                       "{customer} owes you nothing any more"),
    "review_supplier_debt": ("Ou dwe {supplier} {amount}",
                            "You owe {supplier} {amount}"),
    "review_supplier_paid": ("Ou peye {supplier} {amount}",
                            "You paid {supplier} {amount}"),
    "review_supplier_clear": ("Ou fin peye {supplier}",
                             "You paid {supplier} in full"),
    "review_line_unclear": ("(yon pati mwen pa konprann)",
                           "(a part I did not understand)"),
    "review_so_far": ("Men sa m konprann:\n{lines}",
                     "Here is what I understood:\n{lines}"),
    "review_many": ("Men sa m konprann:\n{lines}\n\nReponn WI pou m anrejistre tout, NON pou m pa anrejistre anyen, oswa nimewo liy ki pa bon an.",
                   "Here is what I understood:\n{lines}\n\nReply YES to save them all, NO to save nothing, or the number of the line that is wrong."),
    "review_about_line": ("Liy {n}: ",
                         "Line {n}: "),
    "review_q_each": ("Èske {amount} se pri chak {unit}, oswa pri tout {goods} yo? Reponn CHAK oswa TOUT.",
                     "Is {amount} the price of each {unit}, or of all of it ({goods})? Reply EACH or ALL."),
    "review_q_amount": ("Konbyen kòb pou {goods}? (ou ka reponn PASE)",
                       "How much for {goods}? (you can reply SKIP)"),
    "review_q_amount_purchase": ("Konbyen ou peye pou {goods}? (ou ka reponn PASE)",
                                "How much did you pay for {goods}? (you can reply SKIP)"),
    "review_q_who_credit": ("Ki moun ki pran {goods} a kredi? (ou ka reponn PASE)",
                           "Who took {goods} on credit? (you can reply SKIP)"),
    "review_q_who_supplier": ("Nan men ki moun ou achte {goods} a kredi? (ou ka reponn PASE)",
                             "Who did you buy {goods} from on credit? (you can reply SKIP)"),
    "review_q_unclear": ("Mwen pa konprann pati sa a: \"{part}\". Ekri l yon lòt jan, oswa reponn PASE pou m kite l.",
                        "I did not understand this part: \"{part}\". Write it another way, or reply SKIP to leave it out."),
    "review_q_fix": ("Dakò. Ekri liy {n} lan jan l dwe ye, oswa reponn RETIRE pou m retire l.",
                    "OK. Write line {n} as it should be, or reply REMOVE to take it out."),
    "review_cancelled": ("Dakò, mwen pa anrejistre anyen.",
                        "OK, I saved nothing."),
    "review_removed": ("Dakò, mwen retire liy {n}.",
                      "OK, I removed line {n}."),
    "review_changed": ("Dakò, mwen chanje liy {n}.",
                       "OK, I changed line {n}."),
    "review_added": ("Dakò, mwen ajoute liy {n}.",
                     "OK, I added line {n}."),
    "review_still_open": ("Nòt ou a poko anrejistre.",
                          "Your note is not saved yet."),
    "sale_pick_note": (
        "Nòt sa a gen {n} vant:\n{options}\nKilès ladan yo? Reponn ak nimewo li.",
        "That note has {n} sales:\n{options}\nWhich one? Reply with its number.",
    ),
    "review_empty": ("Pa gen anyen ki rete pou anrejistre.",
                    "There is nothing left to save."),
    "review_not_understood": ("Mwen poko konprann li. Ekri l tankou: \"m achte 1 sak diri 3500\" oswa \"Jan pran 2 diri a kredi 60\". Oswa reponn PASE.",
                             "I still did not understand it. Write it like: \"bought 1 sack rice 3500\" or \"Jan took 2 rice on credit 60\". Or reply SKIP."),
    "credit_due": ("{customer} di l ap peye {day}.",
                  "{customer} said they will pay {day}."),
})

# Third entry (French) for the two-language tables above; the French lives in catalog_fr.py.
WEEKDAY_SHORT = [(*v, fr) for v, fr in zip(WEEKDAY_SHORT, WEEKDAY_SHORT_FR, strict=True)]
MONTHS = [(*v, fr) for v, fr in zip(MONTHS, MONTHS_FR, strict=True)]
REPORT = {k: (*v, REPORT_FR[k]) for k, v in REPORT.items()}
LOAN = {k: (*v, LOAN_FR[k]) for k, v in LOAN.items()}
UNIT_NAMES = {k: (*v, UNIT_NAMES_FR[k]) for k, v in UNIT_NAMES.items()}
FREQ_NAMES = {k: (*v, FREQ_NAMES_FR[k]) for k, v in FREQ_NAMES.items()}
TOMORROW = (*TOMORROW, TOMORROW_FR)

LANG = 0  # 0 = Kreyòl (production). Tests may set 1 to read English.
CODES = {"ht": 0, "en": 1, "fr": 2}
_seller_lang: ContextVar[str | None] = ContextVar("seller_lang", default=None)


def use(language: str | None) -> None:
    """Answer in this seller's language from here on. Called each time a seller is loaded."""
    _seller_lang.set(language)


def lang() -> int:
    code = _seller_lang.get()
    return LANG if code is None else CODES[code]


def code() -> str:
    """The current language as an HTML lang code: ht, en or fr."""
    return {v: k for k, v in CODES.items()}[lang()]


def t(key: str, **kw) -> str:
    n = lang()
    text = FRENCH[key] if n == 2 else CATALOG[key][n]
    return text.format(**kw) if kw else text


def word(options: tuple[str, str, str]) -> str:
    return options[lang()]
