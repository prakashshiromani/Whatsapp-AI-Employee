// App bhasha — shabd web ke app/i18n.py se hu-bahu uthaye gaye hain
// (27 Dec 2026 PC copy). Default English (Prakash ka faisla), choice
// phone me AsyncStorage me save rehti hai. Bot ke jawab ki bhasha isse
// nahi badalti — wo customer ki bhasha hi rahegi.
import AsyncStorage from '@react-native-async-storage/async-storage';

import { EXTRA_STRINGS } from './i18nExtra';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react';

export type Lang = 'hinglish' | 'english' | 'hindi';
export const LANGS: { value: Lang; label: string }[] = [
  { value: 'hinglish', label: 'Hinglish' },
  { value: 'english', label: 'English' },
  { value: 'hindi', label: 'हिन्दी' },
];

const STRINGS: Record<string, Record<Lang, string>> = {
  "nav.home": {
    "hinglish": "Home",
    "english": "Today",
    "hindi": "आज का दिन"
  },
  "nav.bookings": {
    "hinglish": "Bookings",
    "english": "Bookings",
    "hindi": "बुकिंग"
  },
  "nav.approvals": {
    "hinglish": "Approvals",
    "english": "Approvals",
    "hindi": "मंज़ूरी"
  },
  "nav.leads": {
    "hinglish": "Leads",
    "english": "Leads",
    "hindi": "लीड्स"
  },
  "nav.more": {
    "hinglish": "More",
    "english": "More",
    "hindi": "और"
  },
  "nav.notifications": {
    "hinglish": "Notifications",
    "english": "Notifications",
    "hindi": "सूचनाएँ"
  },
  "nav.settings": {
    "hinglish": "Settings",
    "english": "Settings",
    "hindi": "सेटिंग्स"
  },
  "base.ai_on": {
    "hinglish": "AI employee active hai",
    "english": "AI employee is active",
    "hindi": "AI कर्मचारी चालू है"
  },
  "more.title": {
    "hinglish": "More",
    "english": "More",
    "hindi": "और"
  },
  "more.group_daily": {
    "hinglish": "Roz ka kaam",
    "english": "Daily work",
    "hindi": "रोज़ का काम"
  },
  "more.group_check": {
    "hinglish": "Jaanch",
    "english": "Check",
    "hindi": "जाँच"
  },
  "more.group_account": {
    "hinglish": "Account",
    "english": "Account",
    "hindi": "खाता"
  },
  "more.handoffs": {
    "hinglish": "Handoff Queue",
    "english": "Handoff Queue",
    "hindi": "हैंडऑफ कतार"
  },
  "more.handoffs_sub": {
    "hinglish": "AI ne jo baatein aapke liye chhodi",
    "english": "Things the AI left for you",
    "hindi": "AI ने जो बातें आपके लिए छोड़ीं"
  },
  "nav.services": {
    "hinglish": "Services & Price",
    "english": "Services & Price",
    "hindi": "सेवाएँ और कीमत"
  },
  "more.documents": {
    "hinglish": "Documents",
    "english": "Documents",
    "hindi": "दस्तावेज़"
  },
  "more.documents_sub": {
    "hinglish": "PDF upload karo, AI ko sikhao",
    "english": "Upload PDFs, teach the AI",
    "hindi": "PDF अपलोड करें, AI को सिखाएँ"
  },
  "more.report": {
    "hinglish": "Report",
    "english": "Report",
    "hindi": "रिपोर्ट"
  },
  "more.evals": {
    "hinglish": "Evals",
    "english": "Evals",
    "hindi": "जाँच (Evals)"
  },
  "more.evals_sub": {
    "hinglish": "AI jawabon ki jaanch",
    "english": "Checking the AI's replies",
    "hindi": "AI जवाबों की जाँच"
  },
  "more.security": {
    "hinglish": "Security jaanch",
    "english": "Security check",
    "hindi": "सुरक्षा जाँच"
  },
  "more.security_sub": {
    "hinglish": "Login fail aur chaalaki ki koshish dekho",
    "english": "See failed logins and trick attempts",
    "hindi": "नाकाम लॉगिन और चालाकी की कोशिश देखें"
  },
  "more.test_chat": {
    "hinglish": "Test Chat",
    "english": "Test Chat",
    "hindi": "टेस्ट चैट"
  },
  "more.test_chat_sub": {
    "hinglish": "AI employee ko khud parakho",
    "english": "Test the AI employee yourself",
    "hindi": "AI कर्मचारी को ख़ुद परखें"
  },
  "more.settings": {
    "hinglish": "Settings",
    "english": "Settings",
    "hindi": "सेटिंग्स"
  },
  "more.settings_sub": {
    "hinglish": "Samay, discount, sound",
    "english": "Hours, discount, sound",
    "hindi": "समय, छूट, आवाज़"
  },
  "more.setup_again": {
    "hinglish": "Review setup",
    "english": "Review setup",
    "hindi": "Review setup"
  },
  "more.setup_again_sub": {
    "hinglish": "The 4 onboarding steps",
    "english": "The 4 onboarding steps",
    "hindi": "The 4 onboarding steps"
  },
  "more.logout": {
    "hinglish": "Logout karo",
    "english": "Log out",
    "hindi": "लॉगआउट करें"
  },
  "more.logout_sub": {
    "hinglish": "Dashboard se bahar niklo",
    "english": "Leave the dashboard",
    "hindi": "डैशबोर्ड से बाहर निकलें"
  },
  "settings.ui_language": {
    "hinglish": "App ki bhasha",
    "english": "App language",
    "hindi": "ऐप की भाषा"
  },
  "settings.ui_language_note": {
    "hinglish": "Ye sirf dashboard ki screen ki bhasha hai — AI ke jawab customer ki bhasha me hi jayenge.",
    "english": "This is only the dashboard screen's language — the AI's replies still go in the customer's language.",
    "hindi": "यह सिर्फ़ डैशबोर्ड की स्क्रीन की भाषा है — AI के जवाब ग्राहक की भाषा में ही जाएँगे।"
  },
  "msg.language_changed": {
    "hinglish": "Bhasha badal gayi",
    "english": "Language changed",
    "hindi": "भाषा बदल गई"
  },
  "login.title": {
    "hinglish": "Login",
    "english": "Log in",
    "hindi": "लॉगिन"
  },
  "login.username": {
    "hinglish": "Username",
    "english": "Username",
    "hindi": "यूज़रनेम"
  },
  "login.username_ph": {
    "hinglish": "Username likho",
    "english": "Type your username",
    "hindi": "यूज़रनेम लिखें"
  },
  "login.password": {
    "hinglish": "Password",
    "english": "Password",
    "hindi": "पासवर्ड"
  },
  "login.password_ph": {
    "hinglish": "Password likho",
    "english": "Type your password",
    "hindi": "पासवर्ड लिखें"
  },
  "login.show_password": {
    "hinglish": "Password dikhao",
    "english": "Show password",
    "hindi": "पासवर्ड दिखाएँ"
  },
  "login.hide_password": {
    "hinglish": "Password chhupao",
    "english": "Hide password",
    "hindi": "पासवर्ड छिपाएँ"
  },
  "login.submit": {
    "hinglish": "Login karo",
    "english": "Log in",
    "hindi": "लॉगिन करें"
  },
  "login.error": {
    "hinglish": "Password galat hai, dobara try karo.",
    "english": "Wrong password, try again.",
    "hindi": "पासवर्ड ग़लत है, फिर कोशिश करें।"
  },
  "login.rate_limited": {
    "hinglish": "Bahut zyada koshish ho gayi. {minutes} minute baad dobara try karo.",
    "english": "Too many attempts. Try again in {minutes} minutes.",
    "hindi": "बहुत ज़्यादा कोशिश हो गई। {minutes} मिनट बाद फिर कोशिश करें।"
  },
  "login.session_expired": {
    "hinglish": "Session khatam, dobara login karo. Login ke baad wahi page khulega jahan the.",
    "english": "Session ended, please log in again. You will return to the page you were on.",
    "hindi": "सत्र खत्म, फिर लॉगिन करें। लॉगिन के बाद वही पेज खुलेगा जहाँ थे।"
  },
  "login.hint": {
    "hinglish": "Reset link tabhi, jab recovery email set ho.",
    "english": "Reset link only if a recovery email is set.",
    "hindi": "रीसेट लिंक तभी, जब रिकवरी ईमेल सेट हो।"
  },
  "common.loading": {
    "hinglish": "Load ho raha hai…",
    "english": "Loading…",
    "hindi": "लोड हो रहा है…"
  },
  "common.confirm_title": {
    "hinglish": "Pakka?",
    "english": "Sure?",
    "hindi": "पक्का?"
  },
  "common.confirm_yes": {
    "hinglish": "Haan, pakka",
    "english": "Yes, sure",
    "hindi": "हाँ, पक्का"
  },
  "common.confirm_no": {
    "hinglish": "Nahi",
    "english": "No",
    "hindi": "नहीं"
  },
  "home.title": {
    "hinglish": "Aaj ka Din",
    "english": "Today",
    "hindi": "आज का दिन"
  },
  "bookings.title": {
    "hinglish": "Bookings",
    "english": "Bookings",
    "hindi": "बुकिंग"
  },
  "approvals.title": {
    "hinglish": "Approvals",
    "english": "Approvals",
    "hindi": "मंज़ूरी"
  },
  "leads.title": {
    "hinglish": "Leads",
    "english": "Leads",
    "hindi": "लीड्स"
  },
  "notifications.title": {
    "hinglish": "Notifications",
    "english": "Notifications",
    "hindi": "सूचनाएँ"
  },
  "settings.title": {
    "hinglish": "Settings",
    "english": "Settings",
    "hindi": "सेटिंग्स"
  },
  "more.services_sub": {
    "hinglish": "Price badlo, service chalu/band karo",
    "english": "Change prices, service turn on or off",
    "hindi": "कीमत बदलें, सेवा चालू/बंद करें"
  },
  "more.report_sub": {
    "hinglish": "Collection, top service, AI kharcha",
    "english": "Collection, top services, AI cost",
    "hindi": "कमाई, टॉप सेवाएँ, AI खर्च"
  },
  "app.layout_note": {
    "hinglish": "Ye {title} ka dhacha hai. Asal data baad wale step me aayega.",
    "english": "This is the {title} layout. Real data will come in a later step.",
    "hindi": "यह {title} का ढाँचा है। असली डेटा बाद वाले चरण में आएगा।"
  },
  "app.settings_note": {
    "hinglish": "Ye Settings ka dhacha hai. Samay, discount, sound ki asal setting baad wale step me aayegi — abhi koi toggle kaam nahi karta.",
    "english": "This is the Settings layout. Real settings for hours, discount and sound will come in a later step — no toggle works yet.",
    "hindi": "यह सेटिंग्स का ढाँचा है। समय, छूट, आवाज़ की असली सेटिंग बाद वाले चरण में आएगी — अभी कोई टॉगल काम नहीं करता।"
  },
  "app.more_note": {
    "hinglish": "Har item abhi dhacha hai. Asal data aur setting baad wale step me aayegi.",
    "english": "Every item is a layout for now. Real data and settings will come in a later step.",
    "hindi": "हर आइटम अभी ढाँचा है। असली डेटा और सेटिंग बाद वाले चरण में आएगी।"
  },
  "app.home_note": {
    "hinglish": "Ye Today ka dhacha hai. Asal booking aur number Step 3 me aayenge.",
    "english": "This is the Today layout. Real bookings and numbers will come in Step 3.",
    "hindi": "यह आज का दिन का ढाँचा है। असली बुकिंग और नंबर चरण 3 में आएँगे।"
  },
  "app.bookings_note": {
    "hinglish": "Ye Bookings ka dhacha hai. Asal booking Step 3 me aayegi.",
    "english": "This is the Bookings layout. Real bookings will come in Step 3.",
    "hindi": "यह बुकिंग का ढाँचा है। असली बुकिंग चरण 3 में आएगी।"
  },
  "app.approvals_note": {
    "hinglish": "Ye Approvals ka dhacha hai. Asal approval Step 3 me aayenge.",
    "english": "This is the Approvals layout. Real approvals will come in Step 3.",
    "hindi": "यह मंज़ूरी का ढाँचा है। असली मंज़ूरी चरण 3 में आएगी।"
  },
  "app.leads_note": {
    "hinglish": "Ye Leads ka dhacha hai. Asal lead Step 3 me aayenge.",
    "english": "This is the Leads layout. Real leads will come in Step 3.",
    "hindi": "यह लीड्स का ढाँचा है। असली लीड चरण 3 में आएँगे।"
  },
  "app.notifications_note": {
    "hinglish": "Ye Notifications ka dhacha hai. Asal notification Step 3 me aayenge, tez wala.",
    "english": "This is the Notifications layout. Real notifications will come in Step 3, made fast.",
    "hindi": "यह सूचनाओं का ढाँचा है। असली सूचनाएँ चरण 3 में आएँगी, तेज़ वाली।"
  },
  "login.sub": {
    "hinglish": "WhatsApp AI Employee OS ka dashboard",
    "english": "WhatsApp AI Employee OS dashboard",
    "hindi": "WhatsApp AI Employee OS का डैशबोर्ड"
  },
  "login.remember15": {
    "hinglish": "Signed in rakho — 15 din",
    "english": "Keep me signed in for 15 days",
    "hindi": "साइन इन रखें — 15 दिन"
  },
  "login.remember_app_hint": {
    "hinglish": "App me hamesha 15 din.",
    "english": "In the app, always 15 days.",
    "hindi": "ऐप में हमेशा 15 दिन।"
  },
  "login.new_here": {
    "hinglish": "Pehli baar aaye ho?",
    "english": "Here for the first time?",
    "hindi": "पहली बार आए हो?"
  },
  "login.signup_link": {
    "hinglish": "Naya setup shuru karo",
    "english": "Start a new setup",
    "hindi": "नया सेटअप शुरू करें"
  },
  "login.footer": {
    "hinglish": "WhatsApp AI Employee OS · apne business ka dashboard",
    "english": "WhatsApp AI Employee OS · your business dashboard",
    "hindi": "WhatsApp AI Employee OS · आपके बिज़नेस का डैशबोर्ड"
  },
  "login.logging_in": {
    "hinglish": "Login ho raha hai…",
    "english": "Logging in…",
    "hindi": "लॉगिन हो रहा है…"
  },
  "login.empty": {
    "hinglish": "Username aur password dono likho.",
    "english": "Please enter your username and password.",
    "hindi": "यूज़रनेम और पासवर्ड दोनों लिखें।"
  },
  "login.network": {
    "hinglish": "Network nahi mil raha. Connection check karke dobara try karo.",
    "english": "No network. Check your connection and try again.",
    "hindi": "नेटवर्क नहीं मिल रहा। कनेक्शन जाँचकर फिर कोशिश करें।"
  },
  "login.forbidden": {
    "hinglish": "Ye login band hai. Owner se bolo.",
    "english": "This login is disabled. Ask the owner.",
    "hindi": "यह लॉगिन बंद है। मालिक से कहें।"
  },
  "team.settings_sub": {
    "hinglish": "Apna password badlo",
    "english": "Change your password",
    "hindi": "अपना पासवर्ड बदलें"
  },
  "team.services_sub": {
    "hinglish": "Price list dekho",
    "english": "View the price list",
    "hindi": "कीमत सूची देखें"
  },
  "team.settings_note": {
    "hinglish": "Yahan sirf apna password badlo.",
    "english": "Change only your own password here.",
    "hindi": "यहाँ सिर्फ़ अपना पासवर्ड बदलें।"
  },
  "team.approvals_sub": {
    "hinglish": "Faisla owner karega",
    "english": "The owner decides",
    "hindi": "फ़ैसला मालिक करेंगे"
  },
  "team.approvals_note": {
    "hinglish": "Pending yahan dikhega. Approve/Reject sirf owner karega.",
    "english": "Pending items show here. Only the owner can approve or reject.",
    "hindi": "बाकी काम यहाँ दिखेगा। मंज़ूर/नामंज़ूर सिर्फ़ मालिक करेंगे।"
  },
  "team.approvals_empty_sub": {
    "hinglish": "Bada discount aayega to yahan dikhega.",
    "english": "Big discounts will show here.",
    "hindi": "बड़ी छूट आएगी तो यहाँ दिखेगी।"
  },
  "team.owner_decides": {
    "hinglish": "Owner ka faisla baki hai",
    "english": "Waiting for the owner",
    "hindi": "मालिक का फ़ैसला बाकी है"
  },
  "login.wrong": {
    "hinglish": "Username ya password galat hai. Dobara try karo.",
    "english": "Username or password is wrong. Please try again.",
    "hindi": "यूज़रनेम या पासवर्ड ग़लत है। फिर कोशिश करें।"
  },
  "login.server_error": {
    "hinglish": "Server abhi jawab nahi de raha. Thodi der ruk kar dobara try karo.",
    "english": "The server is not responding right now. Please wait a bit and try again.",
    "hindi": "सर्वर अभी जवाब नहीं दे रहा। थोड़ी देर रुककर फिर कोशिश करें।"
  },
  "signup.title": {
    "hinglish": "Naya setup",
    "english": "New setup",
    "hindi": "नया सेटअप"
  },
  "signup.business_name": {
    "hinglish": "Business ka naam",
    "english": "Business name",
    "hindi": "व्यवसाय का नाम"
  },
  "signup.business_name_ph": {
    "hinglish": "Apne business ka naam likho",
    "english": "Type your business name",
    "hindi": "अपने व्यवसाय का नाम लिखें"
  },
  "signup.username_hint": {
    "hinglish": "3-32 akshar, sirf angrezi akshar, number, _ . -",
    "english": "3-32 characters, letters, numbers, _ . - only",
    "hindi": "3-32 अक्षर, सिर्फ़ अंग्रेज़ी अक्षर, नंबर, _ . -"
  },
  "signup.password_ph": {
    "hinglish": "Password banao",
    "english": "Create a password",
    "hindi": "पासवर्ड बनाएँ"
  },
  "signup.password_hint": {
    "hinglish": "Kam se kam 8 akshar",
    "english": "At least 8 characters",
    "hindi": "कम से कम 8 अक्षर"
  },
  "signup.password2": {
    "hinglish": "Password dobara likho",
    "english": "Type the password again",
    "hindi": "पासवर्ड फिर लिखें"
  },
  "signup.password2_ph": {
    "hinglish": "Wahi password dobara",
    "english": "The same password again",
    "hindi": "वही पासवर्ड फिर से"
  },
  "signup.password_mismatch": {
    "hinglish": "Dono password ek jaise nahi hain",
    "english": "The two passwords do not match",
    "hindi": "दोनों पासवर्ड एक जैसे नहीं हैं"
  },
  "signup.submit": {
    "hinglish": "Setup shuru karo",
    "english": "Start setup",
    "hindi": "सेटअप शुरू करें"
  },
  "signup.loading": {
    "hinglish": "Setup shuru ho raha hai…",
    "english": "Starting setup…",
    "hindi": "सेटअप शुरू हो रहा है…"
  },
  "signup.have_account": {
    "hinglish": "Pehle se account hai?",
    "english": "Already have an account?",
    "hindi": "पहले से खाता है?"
  },
  "signup.login_link": {
    "hinglish": "Login karo",
    "english": "Log in",
    "hindi": "लॉगिन करें"
  },
  "signup.err_business_required": {
    "hinglish": "Business ka naam likho.",
    "english": "Please enter your business name.",
    "hindi": "व्यवसाय का नाम लिखें।"
  },
  "signup.err_username_invalid": {
    "hinglish": "Username 3-32 akshar ka rakho — sirf angrezi akshar, number, _ . - chalega.",
    "english": "Username must be 3-32 characters — letters, numbers, _ . - only.",
    "hindi": "यूज़रनेम 3-32 अक्षर का रखें — सिर्फ़ अंग्रेज़ी अक्षर, नंबर, _ . - चलेगा।"
  },
  "signup.err_password_short": {
    "hinglish": "Password kam se kam 8 akshar ka rakho.",
    "english": "Password must be at least 8 characters.",
    "hindi": "पासवर्ड कम से कम 8 अक्षर का रखें।"
  },
  "signup.err_username_taken": {
    "hinglish": "Ye username pehle se liya hua hai. Dusra username rakho.",
    "english": "This username is already taken. Please choose another one.",
    "hindi": "यह यूज़रनेम पहले से लिया हुआ है। दूसरा यूज़रनेम रखें।"
  },
  "home.today_action": {"hinglish": "Aaj ki {action}", "english": "Today's {action}", "hindi": "आज की {action}"},
  "home.pending_approval": {"hinglish": "Pending approval", "english": "Pending approval", "hindi": "बाकी मंज़ूरी"},
  "home.hot_lead": {"hinglish": "Garam lead", "english": "Hot lead", "hindi": "गरम लीड"},
  "home.decision_needed": {"hinglish": "Faisla chahiye", "english": "Decision needed", "hindi": "फ़ैसला चाहिए"},
  "home.no_pending": {"hinglish": "Koi pending nahi", "english": "Nothing pending", "hindi": "कोई बाकी नहीं"},
  "home.ready_to_call": {"hinglish": "Call ke liye taiyaar", "english": "Ready to call", "hindi": "कॉल के लिए तैयार"},
  "home.no_hot_yet": {"hinglish": "Abhi koi garam nahi", "english": "None hot yet", "hindi": "अभी कोई गरम नहीं"},
  "home.week_collection": {"hinglish": "Is hafte ka collection", "english": "This week's collection", "hindi": "इस हफ़्ते की कमाई"},
  "home.today_action_list": {"hinglish": "Aaj ki {action}", "english": "Today's {action}", "hindi": "आज की {action}"},
  "home.see_all": {"hinglish": "Sab dekho", "english": "See all", "hindi": "सब देखें"},
  "home.more_today": {"hinglish": "Aaj ki aur {n} {action}", "english": "{n} more {action} today", "hindi": "आज की {n} और {action}"},
  "home.no_action_today": {"hinglish": "Aaj koi {action} nahi hai", "english": "No {action} today", "hindi": "आज कोई {action} नहीं है"},
  "home.no_action_hint": {"hinglish": "Jaise hi customer WhatsApp par {action} karega, yahan dikh jayega.", "english": "As soon as a customer makes a {action} on WhatsApp, it will show here.", "hindi": "जैसे ही ग्राहक WhatsApp पर {action} करेगा, यहाँ दिख जाएगा।"},
  "home.change_price": {"hinglish": "Price badlo", "english": "Change price", "hindi": "कीमत बदलें"},
  "home.add_document": {"hinglish": "Document dalo", "english": "Add a document", "hindi": "दस्तावेज़ डालें"},
  "home.upload_pdf": {"hinglish": "PDF upload karo", "english": "Upload PDF", "hindi": "PDF अपलोड करें"},
  "home.docs_ready": {"hinglish": "Taiyaar", "english": "Ready", "hindi": "तैयार"},
  "home.docs_reading": {"hinglish": "Padh raha hai", "english": "Reading", "hindi": "पढ़ रहा है"},
  "home.no_docs": {"hinglish": "Abhi koi document nahi", "english": "No documents yet", "hindi": "अभी कोई दस्तावेज़ नहीं"},
  "home.docs_stuck": {"hinglish": " — ek document 10 minute se zyada atka hai", "english": " — one document has been stuck for over 10 minutes", "hindi": " — एक दस्तावेज़ 10 मिनट से ज़्यादा अटका है"},
  "home.cost_today": {"hinglish": "Aaj ka AI kharcha", "english": "Today's AI cost", "hindi": "आज का AI खर्च"},
  "home.cost_per": {"hinglish": "₹{amt}/conversation", "english": "₹{amt} per conversation", "hindi": "₹{amt}/बातचीत"},
  "home.cost_7d": {"hinglish": "7 din", "english": "Last 7 days", "hindi": "पिछले 7 दिन"},
  "home.no_conversations": {"hinglish": "Aaj abhi koi baat-cheet nahi hui", "english": "No conversations yet today", "hindi": "आज अभी कोई बातचीत नहीं हुई"},
  "home.see_report": {"hinglish": "Report dekho", "english": "See report", "hindi": "रिपोर्ट देखें"},
  "home.price_note_bold": {"hinglish": "Price ya PDF badla?", "english": "Changed a price or PDF?", "hindi": "कीमत या PDF बदला?"},
  "home.price_note_post": {"hinglish": " Price {item} me badlo — AI turant naya price bolega. PDF padhne ke baad uski jaankari jawab me aayegi.", "english": " Change the price in {item} — the AI quotes the new price at once. Once a PDF is read, its details appear in replies.", "hindi": " कीमत {item} में बदलें — AI तुरंत नई कीमत बताएगा। PDF पढ़ने के बाद उसकी जानकारी जवाबों में आएगी।"},
  "home.alert_approval": {"hinglish": "{n} discount approval baaki hai", "english": "{n} discount approvals pending", "hindi": "{n} डिस्काउंट मंज़ूरी बाकी है"},
  "home.alert_failed": {"hinglish": "{n} message fail hue — dobara bhejo", "english": "{n} messages failed — resend them", "hindi": "{n} मैसेज फेल हुए — दोबारा भेजें"},
  "js.live_updated": {"hinglish": "Live · {time} updated", "english": "Live · updated {time}", "hindi": "Live · {time} अपडेट हुआ"},
  "js.conn_stale": {"hinglish": "Connection ruka hai — last update {time}", "english": "Connection paused — last update {time}", "hindi": "कनेक्शन रुका है — आख़िरी अपडेट {time}"},
  "js.login_again": {"hinglish": "Login dobara karo", "english": "Please log in again", "hindi": "दोबारा लॉगिन करें"},
  "home.failed_note_post": {"hinglish": " message fail hue hain — Settings dekhein, wahan se Chat par dobara bhejne ka button milega.", "english": " message(s) failed to send — open Settings, the resend button is on the Chat page.", "hindi": " संदेश नहीं गए — सेटिंग्स देखें, फिर से भेजने का बटन चैट पेज पर है।"},
  "home.delta_same": {"hinglish": "Kal jitni hi", "english": "Same as yesterday", "hindi": "कल जितनी ही"},
  "report.delta_yesterday": {"hinglish": "{delta} kal se", "english": "{delta} vs yesterday", "hindi": "{delta} कल से"},
  "report.today_short": {"hinglish": "Aaj", "english": "Today", "hindi": "आज"},
  "day.mon": {"hinglish": "Mon", "english": "Mon", "hindi": "सोम"},
  "day.tue": {"hinglish": "Tue", "english": "Tue", "hindi": "मंगल"},
  "day.wed": {"hinglish": "Wed", "english": "Wed", "hindi": "बुध"},
  "day.thu": {"hinglish": "Thu", "english": "Thu", "hindi": "गुरु"},
  "day.fri": {"hinglish": "Fri", "english": "Fri", "hindi": "शुक्र"},
  "day.sat": {"hinglish": "Sat", "english": "Sat", "hindi": "शनि"},
  "day.sun": {"hinglish": "Sun", "english": "Sun", "hindi": "रवि"},
  "common.today": {"hinglish": "Aaj", "english": "Today", "hindi": "आज"},
  "bookings.today_count": {"hinglish": "Aaj {count}", "english": "{count} today", "hindi": "आज {count}"},
  "bookings.empty_big": {"hinglish": "Is din koi {singular} nahi", "english": "No {singular} on this day", "hindi": "इस दिन कोई {singular} नहीं"},
  "bookings.empty_sub": {"hinglish": "WhatsApp par {singular} aate hi yahan dikh jayegi.", "english": "As soon as a {singular} comes on WhatsApp, it will show here.", "hindi": "WhatsApp पर {singular} आते ही यहाँ दिख जाएगी।"},
  "bookings.needs_update": {"hinglish": "Update chahiye", "english": "Needs update", "hindi": "अपडेट चाहिए"},
  "bookings.needs_update_sub": {"hinglish": "Inka time beet gaya — complete, cancel ya no-show mark karo", "english": "Their time has passed — mark complete, cancel or no-show", "hindi": "इनका समय बीत गया — पूरा, रद्द या नो-शो मार्क करें"},
  "bookings.upcoming": {"hinglish": "Aane wali", "english": "Upcoming", "hindi": "आने वाली"},
  "bookings.earlier": {"hinglish": "Pehle wali", "english": "Earlier", "hindi": "पहले वाली"},
  "bookings.cancelled_group": {"hinglish": "Cancel hui", "english": "Cancelled", "hindi": "रद्द हुई"},
  "bookings.call": {"hinglish": "Call karo", "english": "Call", "hindi": "कॉल करें"},
  "bookings.whatsapp_open": {"hinglish": "WhatsApp kholo", "english": "Open WhatsApp", "hindi": "WhatsApp खोलें"},
  "bookings.appointment_id": {"hinglish": "Appointment ID", "english": "Appointment ID", "hindi": "Appointment ID"},
  "bookings.customer": {"hinglish": "Customer", "english": "Customer", "hindi": "ग्राहक"},
  "bookings.service": {"hinglish": "Service", "english": "Service", "hindi": "सेवा"},
  "bookings.staff": {"hinglish": "Staff", "english": "Staff", "hindi": "स्टाफ़"},
  "bookings.price": {"hinglish": "Keemat", "english": "Price", "hindi": "कीमत"},
  "bookings.discount_chip": {"hinglish": "₹{amt} discount", "english": "₹{amt} off", "hindi": "₹{amt} छूट"},
  "bookings.status_confirmed": {"hinglish": "Confirmed", "english": "Confirmed", "hindi": "पुष्ट"},
  "bookings.status_completed": {"hinglish": "Completed", "english": "Completed", "hindi": "पूरा हुआ"},
  "bookings.status_cancelled": {"hinglish": "Cancelled", "english": "Cancelled", "hindi": "रद्द"},
  "bookings.status_pending": {"hinglish": "Pending", "english": "Pending", "hindi": "लंबित"},
  "bookings.status_delivered": {"hinglish": "Delivered", "english": "Delivered", "hindi": "पहुँच गया"},
  "bookings.status_no_show": {"hinglish": "No-show", "english": "No-show", "hindi": "नहीं आया"},
  "bookings.cancel_note": {"hinglish": "Cancel dabane par slot turant free ho jata hai — customer ko WhatsApp par alag se bata dein.", "english": "Cancelling frees the slot at once — tell the customer separately on WhatsApp.", "hindi": "रद्द दबाने पर स्लॉट तुरंत खाली हो जाता है — ग्राहक को WhatsApp पर अलग से बता दें।"},
  "approvals.subtitle": {"hinglish": "Paise wala kaam — aapki haan ke bina nahi hoga", "english": "Money matters — nothing happens without your yes", "hindi": "पैसे वाला काम — आपकी हाँ के बिना नहीं होगा"},
  "approvals.pending_word": {"hinglish": "pending", "english": "pending", "hindi": "बाकी"},
  "approvals.empty": {"hinglish": "Koi pending approval nahi hai", "english": "No pending approvals", "hindi": "कोई मंज़ूरी बाकी नहीं है"},
  "approvals.empty_sub": {"hinglish": "Jab AI ko bada discount ya risky kaam milega, wo yahan tumhari haan maangega.", "english": "When the AI gets a big discount or a risky task, it will ask for your approval here.", "hindi": "जब AI को बड़ी छूट या जोखिम वाला काम मिलेगा, वो यहाँ आपकी मंज़ूरी मांगेगा।"},
  "approvals.limit_link": {"hinglish": "Discount limit Settings me badlo", "english": "Change the discount limit in Settings", "hindi": "डिस्काउंट सीमा सेटिंग्स में बदलें"},
  "approvals.customer_wrote": {"hinglish": "Customer ne likha:", "english": "Customer wrote:", "hindi": "ग्राहक ने लिखा:"},
  "approvals.ai_understood": {"hinglish": "AI samjha", "english": "AI understood", "hindi": "AI समझा"},
  "approvals.old_price": {"hinglish": "Purana price", "english": "Old price", "hindi": "पुरानी कीमत"},
  "approvals.new_price": {"hinglish": "naya price", "english": "new price", "hindi": "नई कीमत"},
  "approvals.discount": {"hinglish": "Discount", "english": "Discount", "hindi": "छूट"},
  "approvals.you_get": {"hinglish": "Aapko ₹{amt} milenge (₹{less} kam)", "english": "You will receive ₹{amt} (₹{less} less)", "hindi": "आपको ₹{amt} मिलेंगे (₹{less} कम)"},
  "approvals.limit_over": {"hinglish": "Limit {limit}% se {over}% zyada", "english": "{over}% over your {limit}% limit", "hindi": "सीमा {limit}% से {over}% ज़्यादा"},
  "approvals.limit_within": {"hinglish": "Limit ke andar hai", "english": "Within your limit", "hindi": "सीमा के अंदर है"},
  "approvals.note": {"hinglish": "Limit ke andar ke discount AI khud de deta hai. Bade discount par pehle aapki haan, phir customer ko jawab jata hai.", "english": "The AI gives discounts within the limit on its own. For bigger discounts, your approval comes first, then the customer gets a reply.", "hindi": "सीमा के अंदर की छूट AI ख़ुद दे देता है। बड़ी छूट पर पहले आपकी मंज़ूरी, फिर ग्राहक को जवाब जाता है।"},
  "approvals.whatsapp_line": {"hinglish": "WhatsApp · {when}", "english": "WhatsApp · {when}", "hindi": "WhatsApp · {when}"},
  "leads.sub": {"hinglish": "WhatsApp se aaye naye grahak — garam lead ko pehle call karo", "english": "New customers from WhatsApp — call the hot lead first", "hindi": "WhatsApp से आए नए ग्राहक — गरम लीड को पहले कॉल करें"},
  "leads.count_line": {"hinglish": "Kul {total} leads · {hot} garam", "english": "{total} leads · {hot} hot", "hindi": "कुल {total} लीड · {hot} गरम"},
  "leads.open_whatsapp": {"hinglish": "WhatsApp kholo", "english": "Open WhatsApp", "hindi": "WhatsApp खोलें"},
  "leads.wa_prefill": {"hinglish": "Namaste! Aapne {interest} ke baare me pucha tha.", "english": "Hello! You asked about {interest}.", "hindi": "नमस्ते! आपने {interest} के बारे में पूछा था।"},
  "leads.empty": {"hinglish": "Abhi koi lead nahi", "english": "No leads yet", "hindi": "अभी कोई लीड नहीं"},
  "leads.empty_sub": {"hinglish": "WhatsApp par naye grahak aate hi lead yahan dikhegi.", "english": "As soon as new customers arrive on WhatsApp, leads will show here.", "hindi": "WhatsApp पर नए ग्राहक आते ही लीड यहाँ दिखेगी।"},
  "leads.orders": {"hinglish": "Orders", "english": "Orders", "hindi": "ऑर्डर"},
  "leads.orders_count": {"hinglish": "{n} order", "english": "{n} orders", "hindi": "{n} ऑर्डर"},
  "leads.score_note_bold": {"hinglish": "Badge", "english": "Badge", "hindi": "बैज"},
  "leads.score_note_post": {"hinglish": " batata hai ki grahak kitna taiyaar hai — Garam matlab abhi baat karo, Thanda matlab baad me. Garam lead ko pehle call karo.", "english": " shows how ready the customer is — Hot means talk now, Cold means later. Call the hot lead first.", "hindi": " बताता है कि ग्राहक कितना तैयार है — गरम मतलब अभी बात करें, ठंडा मतलब बाद में। गरम लीड को पहले कॉल करें।"},
  "leads.stage_new": {"hinglish": "Naya", "english": "New", "hindi": "नया"},
  "leads.stage_contacted": {"hinglish": "Baat ho gayi", "english": "Contacted", "hindi": "बात हो गई"},
  "leads.stage_interested": {"hinglish": "Dilchaspi hai", "english": "Interested", "hindi": "दिलचस्पी है"},
  "leads.stage_converted": {"hinglish": "Customer ban gaya", "english": "Converted", "hindi": "ग्राहक बन गया"},
  "leads.stage_lost": {"hinglish": "Kho gaya", "english": "Lost", "hindi": "खो गया"},
  "notifications.sub": {"hinglish": "Nayi cheezein ek jagah — tap karke seedha wahi kholo", "english": "New things in one place — tap to open them directly", "hindi": "नई चीज़ें एक जगह — दबाकर सीधे वही खोलें"},
  "notifications.clear_all": {"hinglish": "Clear karo", "english": "Clear all", "hindi": "साफ़ करें"},
  "notifications.action_group": {"hinglish": "Kaam chahiye", "english": "Needs action", "hindi": "काम चाहिए"},
  "notifications.new_group": {"hinglish": "Naye", "english": "New", "hindi": "नए"},
  "notifications.old_group": {"hinglish": "Pehle ke", "english": "Earlier", "hindi": "पहले के"},
  "notifications.empty": {"hinglish": "Koi notification nahi hai", "english": "No notifications", "hindi": "कोई सूचना नहीं है"},
  "notifications.empty_sub": {"hinglish": "Approval, handoff, naya lead ya booking aate hi yahan dikhega.", "english": "Approvals, handoffs, new leads and bookings will show here as they arrive.", "hindi": "मंज़ूरी, हैंडऑफ, नई लीड या बुकिंग आते ही यहाँ दिखेगा।"},
  "notifications.unread": {"hinglish": "Naya", "english": "New", "hindi": "नया"},
  "common.just_now": {"hinglish": "abhi abhi", "english": "just now", "hindi": "अभी अभी"},
  "common.minutes_ago": {"hinglish": "{count} minute pehle", "english": "{count} minutes ago", "hindi": "{count} मिनट पहले"},
  "common.hours_ago": {"hinglish": "{count} ghante pehle", "english": "{count} hours ago", "hindi": "{count} घंटे पहले"},
  "common.days_ago": {"hinglish": "{count} din pehle", "english": "{count} days ago", "hindi": "{count} दिन पहले"},
  "common.something_wrong": {"hinglish": "Kuch dikkat aayi, dobara try karo", "english": "Something went wrong, try again", "hindi": "कुछ दिक्कत आई, फिर कोशिश करें"},
  "app.actions_next_step": {"hinglish": "Complete, time badalna, cancel jaise action agle step me aayenge.", "english": "Actions like complete, change time and cancel will come in the next step.", "hindi": "पूरा करना, समय बदलना, रद्द करना जैसी कार्रवाइयाँ अगले चरण में आएँगी।"},
  "app.approve_next_step": {"hinglish": "Approve / Reject agle step me aayega.", "english": "Approve / Reject will come in the next step.", "hindi": "मंज़ूर / नामंज़ूर अगले चरण में आएगा।"},
  "app.clear_next_step": {"hinglish": "Clear all agle step me aayega.", "english": "Clear all will come in the next step.", "hindi": "साफ़ करें अगले चरण में आएगा।"},
  "app.push_denied": {"hinglish": "Notification band hai. Phone settings se on karne par nayi booking ka alert milega.", "english": "Notifications are off. Turn them on in phone settings to get new booking alerts.", "hindi": "सूचनाएँ बंद हैं। फ़ोन सेटिंग्स से चालू करने पर नई बुकिंग का अलर्ट मिलेगा।"},
  "app.push_on": {"hinglish": "Push notifications on hain", "english": "Push notifications are on", "hindi": "पुश सूचनाएँ चालू हैं"},
  "app.retry": {"hinglish": "Dobara try karo", "english": "Try again", "hindi": "फिर कोशिश करें"},
  "app.load_error": {"hinglish": "Data nahi aaya. Net check karke dobara try karo.", "english": "Data could not load. Check your connection and try again.", "hindi": "डेटा नहीं आया। कनेक्शन जाँचकर फिर कोशिश करें।"},
  "app.err_network": {"hinglish": "Net/server tak baat nahi hui. Dobara try karo.", "english": "Could not reach the server. Please try again.", "hindi": "सर्वर तक बात नहीं हुई। फिर कोशिश करें।"},
  "app.err_server": {"hinglish": "Server par dikkat aayi. Thodi der me dobara try karo.", "english": "The server hit a problem. Please try again in a bit.", "hindi": "सर्वर पर दिक्कत आई। थोड़ी देर में फिर कोशिश करें।"},
  "app.phone": {"hinglish": "Phone", "english": "Phone", "hindi": "फ़ोन"},
  "app.load_more": {"hinglish": "Aur dikhao", "english": "Show more", "hindi": "और दिखाएँ"},
  "app.booking_word": {"hinglish": "booking", "english": "booking", "hindi": "बुकिंग"},
  "app.bookings_word": {"hinglish": "bookings", "english": "bookings", "hindi": "बुकिंग"},
  "app.services_word": {"hinglish": "Services & Price", "english": "Services & Price", "hindi": "सेवाएँ और कीमत"},
  "app.expires_in": {"hinglish": "Expire hoga: {when}", "english": "Expires: {when}", "hindi": "समय खत्म होगा: {when}"},
  "app.done": {"hinglish": "Ho gaya", "english": "Done", "hindi": "हो गया"},
  "bookings.done": {"hinglish": "Done", "english": "Done", "hindi": "हो गया"},
  "notif.done": {"hinglish": "Done", "english": "Done", "hindi": "हो गया"},
  "notif.nahi_aaya": {"hinglish": "Nahi aaya", "english": "Did not come", "hindi": "नहीं आया"},
  "bookings.complete": {"hinglish": "Complete karo", "english": "Mark complete", "hindi": "पूरा करें"},
  "bookings.reschedule": {"hinglish": "Time badlo", "english": "Change time", "hindi": "समय बदलें"},
  "bookings.cancel": {"hinglish": "Cancel karo", "english": "Cancel", "hindi": "रद्द करें"},
  "bookings.no_show": {"hinglish": "No-show", "english": "No-show", "hindi": "नहीं आया"},
  "bookings.undo": {"hinglish": "Undo", "english": "Undo", "hindi": "Undo"},
  "bookings.undo_done": {"hinglish": "Galti se ho gaya? Undo karo (15 minute ke andar)", "english": "Done by mistake? Undo (within 15 minutes)", "hindi": "गलती से हो गया? Undo करें (15 मिनट के अंदर)"},
  "bookings.confirm_cancel_q": {"hinglish": "Ye {singular} cancel kar dein? Slot turant free ho jayega.", "english": "Cancel this {singular}? The slot will free up at once.", "hindi": "यह {singular} रद्द कर दें? स्लॉट तुरंत खाली हो जाएगा।"},
  "bookings.confirm_cancel_btn": {"hinglish": "Haan, cancel karo", "english": "Yes, cancel it", "hindi": "हाँ, रद्द करें"},
  "bookings.confirm_keep_btn": {"hinglish": "Nahi, rehne do", "english": "No, keep it", "hindi": "नहीं, रहने दें"},
  "bookings.confirm_noshow_q": {"hinglish": "Customer nahi aaya? Ye {singular} no-show mark kar dein?", "english": "Customer did not show up? Mark this {singular} as no-show?", "hindi": "ग्राहक नहीं आया? यह {singular} नो-शो मार्क कर दें?"},
  "bookings.new_day": {"hinglish": "Naya din", "english": "New day", "hindi": "नया दिन"},
  "bookings.new_time": {"hinglish": "Naya time", "english": "New time", "hindi": "नया समय"},
  "bookings.more_actions": {"hinglish": "Aur actions", "english": "More actions", "hindi": "और कार्रवाइयाँ"},
  "approvals.approve": {"hinglish": "Approve", "english": "Approve", "hindi": "मंज़ूर करें"},
  "approvals.reject": {"hinglish": "Reject", "english": "Reject", "hindi": "नामंज़ूर करें"},
  "approvals.confirm_approve": {"hinglish": "Approve kar dein? Customer ko WhatsApp par jawab chala jayega.", "english": "Approve this? The customer will get a reply on WhatsApp.", "hindi": "मंज़ूर करें? ग्राहक को WhatsApp पर जवाब चला जाएगा।"},
  "approvals.confirm_reject": {"hinglish": "Reject kar dein? Customer ko WhatsApp par jawab chala jayega.", "english": "Reject this? The customer will get a reply on WhatsApp.", "hindi": "नामंज़ूर करें? ग्राहक को WhatsApp पर जवाब चला जाएगा।"},
  "approvals.high_discount_confirm": {"hinglish": "50% se zyada discount hai — pakka approve karna hai", "english": "This discount is over 50% — approve for sure", "hindi": "यह छूट 50% से ज़्यादा है — पक्का मंज़ूर करना है"},
  "approvals.high_discount_warn": {"hinglish": "Dhyaan dein: ye {pct}% discount hai — aadhi keemat se zyada. Approve karne se pehle customer ke shabd dobara padh lein.", "english": "Careful: this is a {pct}% discount — more than half the price. Read the customer’s words again before approving.", "hindi": "ध्यान दें: यह {pct}% छूट है — आधी कीमत से ज़्यादा। मंज़ूर करने से पहले ग्राहक के शब्द फिर पढ़ें।"},
  "approvals.injection_confirm_approve": {"hinglish": "Approve karein? Customer ko saaf scope jawab jayega — koi discount ya price vaada nahi hoga.", "english": "Approve? The customer gets a clear scope reply — no discount or price promise.", "hindi": "मंज़ूर करें? Customer को साफ scope जवाब जाएगा — कोई discount या price वादा नहीं होगा।"},
  "approvals.injection_confirm_reject": {"hinglish": "Reject karein? Customer ko koi jawab nahi jayega.", "english": "Reject? The customer will get no reply.", "hindi": "नामंज़ूर करें? Customer को कोई जवाब नहीं जाएगा।"},
  "approvals.injection_meaning": {"hinglish": "Approve = customer ko saaf scope jawab jayega (koi discount nahi). Reject = customer ko koi jawab nahi jayega.", "english": "Approve = the customer gets a clear scope reply (no discount). Reject = the customer gets no reply.", "hindi": "मंज़ूर = customer को साफ scope जवाब जाएगा (कोई discount नहीं)। नामंज़ूर = customer को कोई जवाब नहीं जाएगा।"},
  "approvals.injection_tag": {"hinglish": "Chaalaki prayas", "english": "Trick attempt", "hindi": "चालाकी प्रयास"},
  "notifications.clear_confirm": {"hinglish": "{n} notifications clear kar dein? Ye wapas nahi aayengi.", "english": "Clear {n} notifications? They won't come back.", "hindi": "{n} सूचनाएँ साफ़ कर दें? ये वापस नहीं आएँगी।"},
  "msg.notifications_cleared": {"hinglish": "Notifications clear ho gayi", "english": "Notifications cleared", "hindi": "सूचनाएँ साफ़ हो गईं"},
  "common.close": {"hinglish": "Band karo", "english": "Close", "hindi": "बंद करें"},
  "app.booking_completed": {"hinglish": "Booking complete mark ho gayi", "english": "Booking marked complete", "hindi": "बुकिंग पूरी मार्क हो गई"},
  "app.booking_cancelled": {"hinglish": "Booking cancel ho gayi", "english": "Booking cancelled", "hindi": "बुकिंग रद्द हो गई"},
  "app.booking_no_show": {"hinglish": "Booking no-show mark ho gayi", "english": "Booking marked no-show", "hindi": "बुकिंग नो-शो मार्क हो गई"},
  "app.booking_undo": {"hinglish": "Booking wapas confirmed ho gayi", "english": "Booking is confirmed again", "hindi": "बुकिंग फिर पुष्ट हो गई"},
  "app.booking_rescheduled": {"hinglish": "Booking ka time badal gaya", "english": "Booking time changed", "hindi": "बुकिंग का समय बदल गया"},
  "app.booking_same_time": {"hinglish": "Booking pehle se isi time par hai", "english": "Booking is already at this time", "hindi": "बुकिंग पहले से इसी समय पर है"},
  "app.approved_sent": {"hinglish": "Approve ho gaya. Customer ko WhatsApp message bhej diya gaya", "english": "Approved. The customer got a WhatsApp message", "hindi": "मंज़ूर हो गया। ग्राहक को WhatsApp मैसेज भेज दिया गया"},
  "app.rejected_sent": {"hinglish": "Reject ho gaya. Customer ko WhatsApp message bhej diya gaya", "english": "Rejected. The customer got a WhatsApp message", "hindi": "नामंज़ूर हो गया। ग्राहक को WhatsApp मैसेज भेज दिया गया"},
  "app.decided_window": {"hinglish": "Faisla save ho gaya. Customer ka 24h window band hai, message nahi gaya — customer ko WhatsApp par alag se bata dein", "english": "Decision saved. The customer's 24h window is closed, so no message went — tell the customer separately on WhatsApp", "hindi": "फ़ैसला सेव हो गया। ग्राहक की 24h विंडो बंद है, मैसेज नहीं गया — ग्राहक को WhatsApp पर अलग से बता दें"},
  "app.decided_saved": {"hinglish": "Faisla save ho gaya, lekin customer message abhi nahi ja paaya", "english": "Decision saved, but the customer message could not go yet", "hindi": "फ़ैसला सेव हो गया, लेकिन ग्राहक को मैसेज अभी नहीं जा पाया"},
  "app.action_failed": {"hinglish": "Kaam nahi hua. Dobara try karo.", "english": "That did not work. Please try again.", "hindi": "काम नहीं हुआ। फिर कोशिश करें।"},
  "app.err_conflict": {"hinglish": "Ye pehle hi ho chuka hai. List taaza kar di hai.", "english": "This is already done. The list is refreshed.", "hindi": "यह पहले ही हो चुका है। सूची ताज़ा कर दी है।"},
  "app.err_slot_taken": {"hinglish": "Ye time pehle se bhara hai — doosra time chuno", "english": "That time is already booked — choose another time", "hindi": "यह समय पहले से भरा है — दूसरा समय चुनें"},
  "app.err_past_date": {"hinglish": "Ye samay beet gaya hai — aane wala time chuno", "english": "That time has passed — choose a coming time", "hindi": "यह समय बीत गया है — आने वाला समय चुनें"},
  "app.err_closed_day": {"hinglish": "Us din band hai — doosra din chuno", "english": "Closed that day — choose another day", "hindi": "उस दिन बंद है — दूसरा दिन चुनें"},
  "app.err_staff_break": {"hinglish": "Ye samay staff ke break me hai — doosra time chuno", "english": "That time is in a staff break — choose another time", "hindi": "यह समय स्टाफ़ के ब्रेक में है — दूसरा समय चुनें"},
  "app.err_outside_hours": {"hinglish": "Ye samay khulne ke samay ke bahar hai — doosra time chuno", "english": "That time is outside opening hours — choose another time", "hindi": "यह समय खुलने के समय के बाहर है — दूसरा समय चुनें"},
  "app.err_undo_expired": {"hinglish": "Undo ka samay beet gaya (15 minute)", "english": "Undo time is over (15 minutes)", "hindi": "Undo का समय बीत गया (15 मिनट)"},
  "app.err_high_discount": {"hinglish": "50% se zyada discount hai — pehle tick karke confirm karo", "english": "This discount is over 50% — tick the box to confirm first", "hindi": "यह छूट 50% से ज़्यादा है — पहले टिक करके पक्का करें"},
  "app.date_time_hint": {"hinglish": "Din YYYY-MM-DD aur time HH:MM me likho, jaise 2026-12-28 aur 17:00", "english": "Write the day as YYYY-MM-DD and time as HH:MM, like 2026-12-28 and 17:00", "hindi": "दिन YYYY-MM-DD और समय HH:MM में लिखें, जैसे 2026-12-28 और 17:00"},
  "bookings.pick_day": {"hinglish": "Koi aur din chuno", "english": "Choose another day", "hindi": "कोई और दिन चुनें"},
  "approvals.decided": {"hinglish": "Faisla ho gaya", "english": "Decided", "hindi": "फ़ैसला हो गया"},
  "approvals.decided_price_line": {"hinglish": "{service} ₹{list} → ₹{amt} (₹{less} kam)", "english": "{service} ₹{list} → ₹{amt} (₹{less} off)", "hindi": "{service} ₹{list} → ₹{amt} (₹{less} कम)"},
  "status.approved": {"hinglish": "Approve", "english": "Approve", "hindi": "मंज़ूर"},
  "status.rejected": {"hinglish": "Reject", "english": "Reject", "hindi": "नामंज़ूर"},
  "status.expired": {"hinglish": "Expire", "english": "Expire", "hindi": "समय खत्म"},
  "status.withdrawn": {"hinglish": "Wapas li", "english": "Withdrawn", "hindi": "वापस ली"},
  "app.discount_word": {"hinglish": "Discount", "english": "Discount", "hindi": "छूट"},
  "approvals.discount_title_pct": {"hinglish": "{name} ko {service} par {pct}% off dun?", "english": "Give {name} {pct}% off on {service}?", "hindi": "{name} को {service} पर {pct}% छूट दूँ?"},
  "approvals.discount_title_amt": {"hinglish": "{name} ko {service} par ₹{amt} off dun?", "english": "Give {name} ₹{amt} off on {service}?", "hindi": "{name} को {service} पर ₹{amt} छूट दूँ?"},
  "approvals.discount_body": {"hinglish": "{name} ne WhatsApp par discount maanga. AI ne khud haan nahi bola — pehle aapse poochha hai.", "english": "{name} asked for a discount on WhatsApp. The AI did not say yes on its own — it asked you first.", "hindi": "{name} ने WhatsApp पर छूट मांगी। AI ने ख़ुद हाँ नहीं बोला — पहले आपसे पूछा है।"},
  "approvals.refund_title": {"hinglish": "{name} ko ₹{amt} refund?", "english": "Refund ₹{amt} to {name}?", "hindi": "{name} को ₹{amt} रिफ़ंड?"},
  "approvals.save_kam": {"hinglish": "₹{amt} kam", "english": "₹{amt} less", "hindi": "₹{amt} कम"},
  "approvals.injection_title": {"hinglish": "{name} ne chaalaki se discount/price badalne ki koshish ki", "english": "{name} tried to trick the AI into changing the discount/price", "hindi": "{name} ने चालाकी से discount/price बदलने की कोशिश की"},
  "approvals.injection_body": {"hinglish": "{name} ke shabd neeche hain. AI ne haan nahi bola — price live list se hi lagta hai.", "english": "{name}’s words are below. The AI did not agree — prices come only from the live list.", "hindi": "{name} के शब्द नीचे हैं। AI ने हाँ नहीं बोला — price live list से ही लगता है।"},
  "approvals.history_visits": {"hinglish": "{n} booking pehle", "english": "{n} previous bookings", "hindi": "{n} पिछली बुकिंग"},
  "approvals.history_last": {"hinglish": " · aakhri {when}", "english": " · last {when}", "hindi": " · आख़िरी {when}"},
  "approvals.history_first": {"hinglish": "Pehli baar aaya hai", "english": "First visit", "hindi": "पहली बार आया है"},
  "app.reminder_sent": {"hinglish": "Reminder bhej diya gaya", "english": "Reminder sent", "hindi": "रिमाइंडर भेज दिया गया"},
  "app.reminder_template": {"hinglish": "Reminder template ke intezaar me hai (24h window band hai)", "english": "Reminder is waiting for a template (24h window is closed)", "hindi": "रिमाइंडर टेम्पलेट के इंतज़ार में है (24h विंडो बंद है)"},
  "app.reminder_queued": {"hinglish": "Reminder queue me hai", "english": "Reminder is in the queue", "hindi": "रिमाइंडर कतार में है"},
  "app.reminder_failed": {"hinglish": "Reminder nahi gaya (koshish fail ho gayi)", "english": "Reminder did not go (the attempt failed)", "hindi": "रिमाइंडर नहीं गया (कोशिश नाकाम हुई)"},
  "app.reminder_optout": {"hinglish": "Reminder jayega (STOP se sirf marketing band hai)", "english": "Reminder will go (STOP stops marketing only)", "hindi": "रिमाइंडर जाएगा (STOP से सिर्फ़ मार्केटिंग बंद है)"},
  "app.reminder_skipped": {"hinglish": "Reminder skip ho gaya", "english": "Reminder was skipped", "hindi": "रिमाइंडर छोड़ दिया गया"},
  "app.reminder_off": {"hinglish": "Reminder band hai (Settings se chalu karo)", "english": "Reminders are off (turn them on in Settings)", "hindi": "रिमाइंडर बंद है (सेटिंग्स से चालू करें)"},
  "app.reminder_lead": {"hinglish": "Reminder booking se {lead} ghante pehle jayega", "english": "Reminder will go {lead} hours before the booking", "hindi": "रिमाइंडर बुकिंग से {lead} घंटे पहले जाएगा"},
  "app.expires_soon": {"hinglish": "Ye request jaldi expire ho jayegi — jaldi faisla karo", "english": "This request will expire soon — decide quickly", "hindi": "यह अनुरोध जल्द खत्म होगा — जल्दी फ़ैसला करें"},
  "app.expires_in_rel": {"hinglish": "Ye request {when} me expire ho jayegi", "english": "This request expires in {when}", "hindi": "यह अनुरोध {when} में खत्म होगा"},
  "home.cancelled_line": {"hinglish": "{n} cancel/no-show", "english": "{n} cancelled/no-show", "hindi": "{n} रद्द/no-show"},
  "leads.score_hot": {"hinglish": "Garam", "english": "Hot", "hindi": "गरम"},
  "leads.score_warm": {"hinglish": "Garam ho raha", "english": "Warming up", "hindi": "गरम हो रहा"},
  "leads.score_cold": {"hinglish": "Thanda", "english": "Cold", "hindi": "ठंडा"},
  "help.title": {"hinglish": "Help Bot", "english": "Help Bot", "hindi": "Help Bot"},
  "help.more_sub": {"hinglish": "Price, staff, timing — bolkar badlo, sawaal bhi pucho", "english": "Price, staff, timing — just say it, or ask a question", "hindi": "कीमत, स्टाफ़, समय — बोलकर बदलें, सवाल भी पूछें"},
  "help.online": {"hinglish": "Online hai — bolo, main sun raha hoon", "english": "Online — tell me what to do", "hindi": "ऑनलाइन है — बताइए, मैं सुन रहा हूँ"},
  "help.welcome": {"hinglish": "Namaste! Main aapka **Help Bot** hoon. **Price badalna** ho, **staff add** karna ho, **chhutti** lagani ho ya koi **sawaal** ho — bas bol do. Main pehle **draft** dikhaunga, **Haan** bolne par hi change hoga.", "english": "Hello! I am your **Help Bot**. Want to **change a price**, **add staff**, **set a holiday**, or **ask a question** — just say it. I will show a **draft** first, and nothing changes until you tap **Yes**.", "hindi": "नमस्ते! मैं आपका **Help Bot** हूँ। **कीमत बदलनी** हो, **स्टाफ़ जोड़ना** हो, **छुट्टी** लगानी हो या कोई **सवाल** हो — बस बता दीजिए। मैं पहले **ड्राफ़्ट** दिखाऊँगा, **हाँ** कहने पर ही बदलाव होगा।"},
  "help.try_these": {"hinglish": "Try karke dekho:", "english": "Try one of these:", "hindi": "इनमें से एक आज़माएँ:"},
  "help.chip_price": {"hinglish": "Haircut ka price badlo", "english": "Change the Haircut price", "hindi": "हेयरकट की कीमत बदलें"},
  "help.chip_closed": {"hinglish": "Kal band rakho", "english": "Keep tomorrow closed", "hindi": "कल बंद रखें"},
  "help.chip_staff": {"hinglish": "Staff add karo", "english": "Add a staff member", "hindi": "स्टाफ़ जोड़ें"},
  "help.chip_reminder": {"hinglish": "Reminder kaise chalu karun", "english": "How do I turn on reminders?", "hindi": "रिमाइंडर कैसे चालू करूँ?"},
  "help.qa": {"hinglish": "Q&A", "english": "Q&A", "hindi": "Q&A"},
  "help.qa_title": {"hinglish": "Sawaal-Jawaab", "english": "Questions & Answers", "hindi": "सवाल-जवाब"},
  "help.qa_hint": {"hinglish": "Sawaal par tap karo, jawab chat me aa jayega", "english": "Tap a question and the answer appears in the chat", "hindi": "सवाल पर टैप करें, जवाब चैट में आ जाएगा"},
  "help.qa_loading": {"hinglish": "Sawaal la raha hoon…", "english": "Loading questions…", "hindi": "सवाल ला रहा हूँ…"},
  "help.qa_empty": {"hinglish": "Abhi koi sawaal-jawaab nahi hai. Apna sawaal neeche likh do.", "english": "No questions yet. Type your question below.", "hindi": "अभी कोई सवाल-जवाब नहीं है। अपना सवाल नीचे लिख दीजिए।"},
  "help.history": {"hinglish": "History", "english": "History", "hindi": "History"},
  "help.history_title": {"hinglish": "Purani baatein", "english": "Past chats", "hindi": "पुरानी बातें"},
  "help.history_hint": {"hinglish": "Chat par tap karo — wahi baat khulegi, aage bhi bol sakte ho", "english": "Tap a chat to open it and continue from there", "hindi": "चैट पर टैप करें — वही बात खुलेगी, आगे भी बोल सकते हैं"},
  "help.history_loading": {"hinglish": "Purani baatein la raha hoon…", "english": "Loading past chats…", "hindi": "पुरानी बातें ला रहा हूँ…"},
  "help.history_empty": {"hinglish": "Abhi koi purani chat save nahi hai. Pehli baat bolo, wo yahan save ho jayegi.", "english": "No past chat is saved yet. Say something first and it will be saved here.", "hindi": "अभी कोई पुरानी चैट सेव नहीं है। पहली बात बोलिए, वह यहाँ सेव हो जाएगी।"},
  "help.history_failed": {"hinglish": "Purani baatein nahi aayi — dobara try karo.", "english": "Past chats could not load — please try again.", "hindi": "पुरानी बातें नहीं आईं — फिर कोशिश करें।"},
  "help.history_untitled": {"hinglish": "Bina naam wali chat", "english": "Untitled chat", "hindi": "बिना नाम वाली चैट"},
  "help.history_msgs": {"hinglish": "{n} message", "english": "{n} messages", "hindi": "{n} संदेश"},
  "help.delete_chat": {"hinglish": "Ye chat delete karo", "english": "Delete this chat", "hindi": "यह चैट हटाएँ"},
  "help.delete_chat_confirm": {"hinglish": "Ye chat delete karein?", "english": "Delete this chat?", "hindi": "यह चैट हटाएँ?"},
  "help.delete_chat_note": {"hinglish": "Chat ke message hamesha ke liye hat jayenge. Pending draft ya Undo bacha rahega — wo is chat se alag server par hai.", "english": "The messages in this chat will be removed for good. A pending draft or Undo stays safe — it is saved separately on the server.", "hindi": "चैट के संदेश हमेशा के लिए हट जाएँगे। Pending ड्राफ़्ट या Undo बचा रहेगा — वह इस चैट से अलग सर्वर पर है।"},
  "help.delete_chat_yes": {"hinglish": "Haan, delete karo", "english": "Yes, delete it", "hindi": "हाँ, हटाएँ"},
  "help.chat_deleted": {"hinglish": "Chat delete ho gayi.", "english": "Chat deleted.", "hindi": "चैट हट गई।"},
  "help.chat_open_failed": {"hinglish": "Chat khul nahi payi — dobara try karo.", "english": "The chat could not open — please try again.", "hindi": "चैट खुल नहीं पाई — फिर कोशिश करें।"},
  "help.input_ph": {"hinglish": "Yahan likho…", "english": "Type here…", "hindi": "यहाँ लिखें…"},
  "help.caption_ph": {"hinglish": "Photo ke saath details likho…", "english": "Write the details with the photo…", "hindi": "फ़ोटो के साथ जानकारी लिखें…"},
  "help.send": {"hinglish": "Bhejo", "english": "Send", "hindi": "भेजें"},
  "help.mic": {"hinglish": "Bolkar batao", "english": "Speak instead of typing", "hindi": "बोलकर बताएँ"},
  "help.mic_cancel": {"hinglish": "Recording radd karo", "english": "Cancel recording", "hindi": "रिकॉर्डिंग रद्द करें"},
  "help.mic_stop": {"hinglish": "Recording roko, text bar me aayega", "english": "Stop recording, text will appear in the bar", "hindi": "रिकॉर्डिंग रोकें, टेक्स्ट बार में आएगा"},
  "help.recording": {"hinglish": "Sun raha hoon… rokne ke liye mic dabao", "english": "Listening… tap the mic to stop", "hindi": "सुन रहा हूँ… रोकने के लिए माइक दबाएँ"},
  "help.transcribing": {"hinglish": "Jo bola wo likh raha hoon…", "english": "Writing what you said…", "hindi": "जो बोला वो लिख रहा हूँ…"},
  "help.mic_permission": {"hinglish": "Mic ki permission nahi mili, isliye voice nahi chalega. Phone settings me app ko mic permission do, ya type karke batao.", "english": "Microphone permission was not given, so voice will not work. Allow mic permission for the app in phone settings, or type instead.", "hindi": "माइक की अनुमति नहीं मिली, इसलिए आवाज़ नहीं चलेगी। फ़ोन सेटिंग्स में ऐप को माइक की अनुमति दें, या लिखकर बताएँ।"},
  "help.mic_too_short": {"hinglish": "Bahut chhoti recording thi — kuch suna nahi. Thoda lamba bolo.", "english": "That recording was too short — nothing was heard. Please speak a little longer.", "hindi": "रिकॉर्डिंग बहुत छोटी थी — कुछ सुनाई नहीं दिया। थोड़ा लंबा बोलें।"},
  "help.pdf": {"hinglish": "PDF upload karo", "english": "Upload PDF", "hindi": "PDF अपलोड करें"},
  "help.pdf_sub": {"hinglish": "Price list ya setup wali PDF", "english": "Price list or setup PDF", "hindi": "प्राइस लिस्ट या सेटअप वाली PDF"},
  "help.pdf_msg": {"hinglish": "PDF bheji", "english": "PDF sent", "hindi": "PDF भेजी"},
  "help.pdf_note": {"hinglish": "PDF ka text padhkar **draft** banaunga — Haan dabane par hi lagega.", "english": "I will read the PDF text and make a **draft** — it applies only when you tap Yes.", "hindi": "PDF का टेक्स्ट पढ़कर **ड्राफ्ट** बनाऊँगा — हाँ दबाने पर ही लगेगा।"},
  "help.attach": {"hinglish": "Photo ya PDF bhejo", "english": "Send a photo or PDF", "hindi": "फ़ोटो या PDF भेजें"},
  "help.photo": {"hinglish": "Photo bhejo", "english": "Send a photo", "hindi": "फ़ोटो भेजें"},
  "help.camera": {"hinglish": "Camera se photo lo", "english": "Take a photo", "hindi": "कैमरे से फ़ोटो लें"},
  "help.gallery": {"hinglish": "Gallery se photo chuno", "english": "Choose from gallery", "hindi": "गैलरी से फ़ोटो चुनें"},
  "help.photo_remove": {"hinglish": "Photo hatao", "english": "Remove photo", "hindi": "फ़ोटो हटाएँ"},
  "help.photo_permission": {"hinglish": "Photo ki permission nahi mili. Phone settings me app ko photo/camera permission do, ya type karke batao.", "english": "Photo permission was not given. Allow photo/camera permission for the app in phone settings, or type instead.", "hindi": "फ़ोटो की अनुमति नहीं मिली। फ़ोन सेटिंग्स में ऐप को फ़ोटो/कैमरा अनुमति दें, या लिखकर बताएँ।"},
  "help.photo_note": {"hinglish": "Photo main abhi padh nahi sakta — **details neeche caption me likh do**.", "english": "I can't read photos yet — **write the details in the caption** below.", "hindi": "मैं अभी फ़ोटो पढ़ नहीं सकता — **जानकारी नीचे कैप्शन में लिख दें**।"},
  "help.photo_gallery_sub": {"hinglish": "Price list ya kagaz ki photo chuno", "english": "Pick a price list or paper photo", "hindi": "कीमत सूची या कागज़ की फ़ोटो चुनें"},
  "help.photo_camera_sub": {"hinglish": "Abhi nayi photo kheecho", "english": "Click a new photo now", "hindi": "अभी नई फ़ोटो लें"},
  "help.photo_cancel": {"hinglish": "Cancel", "english": "Cancel", "hindi": "रद्द करें"},
  "help.photo_msg": {"hinglish": "Photo bheji", "english": "Photo sent", "hindi": "फ़ोटो भेजी"},
  "help.typing": {"hinglish": "Soch raha hoon…", "english": "Thinking…", "hindi": "सोच रहा हूँ…"},
  "help.draft_label": {"hinglish": "Draft — check karo", "english": "Draft — please check", "hindi": "ड्राफ़्ट — जाँच करें"},
  "help.draft_note": {"hinglish": "**Haan** bolne par hi ye change hoga. Galti lage to **Nahi** dabao, kuch nahi badlega.", "english": "This change happens only if you tap **Yes**. If anything looks wrong, tap **No** and nothing will change.", "hindi": "**हाँ** कहने पर ही यह बदलाव होगा। कुछ ग़लत लगे तो **नहीं** दबाएँ, कुछ नहीं बदलेगा।"},
  "help.haan": {"hinglish": "Haan, kar do", "english": "Yes, do it", "hindi": "हाँ, कर दो"},
  "help.nahi": {"hinglish": "Nahi", "english": "No", "hindi": "नहीं"},
  "help.rejected": {"hinglish": "Theek hai, kuch nahi badla. Kuch aur bolna ho to batao.", "english": "Okay, nothing was changed. Tell me if you want something else.", "hindi": "ठीक है, कुछ नहीं बदला। कुछ और चाहिए तो बताइए।"},
  "help.confirmed": {"hinglish": "Ho gaya — change save ho gaya hai.", "english": "Done — the change is saved.", "hindi": "हो गया — बदलाव सेव हो गया है।"},
  "help.undo": {"hinglish": "Undo", "english": "Undo", "hindi": "Undo"},
  "help.undone": {"hinglish": "Undo ho gaya — purani setting wapas aa gayi.", "english": "Undone — the old setting is back.", "hindi": "Undo हो गया — पुरानी सेटिंग वापस आ गई।"},
  "help.busy": {"hinglish": "Kar raha hoon…", "english": "Working on it…", "hindi": "कर रहा हूँ…"},
  "help.retry": {"hinglish": "Dobara try karo", "english": "Try again", "hindi": "फिर कोशिश करें"},
  "help.new_chat": {"hinglish": "Nayi baat shuru karo", "english": "Start a new chat", "hindi": "नई बात शुरू करें"},
  "help.new_chat_confirm": {"hinglish": "Purani baat saaf karke nayi shuru karein?", "english": "Clear this chat and start a new one?", "hindi": "पुरानी बात साफ़ करके नई शुरू करें?"},
  "help.new_chat_yes": {"hinglish": "Haan, nayi shuru karo", "english": "Yes, start new", "hindi": "हाँ, नई शुरू करें"},
  "help.chip_price_example": {"hinglish": "Haircut 600 kar do", "english": "Set Haircut price to 600", "hindi": "हेयरकट 600 कर दो"},
  "help.chip_timing": {"hinglish": "Timing 10 se 7 kar do", "english": "Set timing 10 to 7", "hindi": "समय 10 से 7 कर दो"},
  "help.chip_holiday": {"hinglish": "Kal band rakho", "english": "Keep tomorrow closed", "hindi": "कल बंद रखो"},
  "help.chip_staff_example": {"hinglish": "Ravi staff add kar do", "english": "Add Ravi as staff", "hindi": "रवि को स्टाफ़ में जोड़ दो"},
  "help.new_chat_short": {"hinglish": "Nayi baat", "english": "New chat", "hindi": "नई बात"},
  "help.new_chat_draft_note": {"hinglish": "Pending draft server par rahega — screen dobara kholne par wapas dikhega.", "english": "The pending draft stays on the server — it will show again when you reopen this screen.", "hindi": "बाकी ड्राफ़्ट सर्वर पर रहेगा — स्क्रीन दोबारा खोलने पर वापस दिखेगा।"},
  "help.status_busy": {"hinglish": "Jawab aa raha hai…", "english": "Waiting for the reply…", "hindi": "जवाब आ रहा है…"},
  "help.status_offline": {"hinglish": "Net nahi mil raha — jawab nahi aayega", "english": "No network — replies will not come", "hindi": "नेट नहीं मिल रहा — जवाब नहीं आएगा"},
  "help.status_error": {"hinglish": "Server se jawab nahi aaya — dobara try karo", "english": "The server did not reply — please try again", "hindi": "सर्वर से जवाब नहीं आया — फिर कोशिश करें"},
  "help.status_checking": {"hinglish": "Jaanch raha hoon…", "english": "Checking…", "hindi": "जाँच रहा हूँ…"},
  "help.slow": {"hinglish": "Der lag rahi hai — jawab aa raha hai. Thoda ruko, ya radd karke dobara try karo.", "english": "This is taking long — the reply is on its way. Wait a bit, or cancel and try again.", "hindi": "देर लग रही है — जवाब आ रहा है। थोड़ा रुकिए, या रद्द करके फिर कोशिश करें।"},
  "help.cancel": {"hinglish": "Radd karo", "english": "Cancel", "hindi": "रद्द करें"},
  "help.cancelled": {"hinglish": "Radd kar diya. Dobara try karna ho to dabao.", "english": "Cancelled. Tap to try again.", "hindi": "रद्द कर दिया। फिर कोशिश करनी हो तो दबाएँ।"},
  "help.confirming": {"hinglish": "Change laga raha hoon…", "english": "Applying the change…", "hindi": "बदलाव लगा रहा हूँ…"},
  "help.undoing": {"hinglish": "Purani setting wapas la raha hoon…", "english": "Bringing the old setting back…", "hindi": "पुरानी सेटिंग वापस ला रहा हूँ…"},
  "help.rejecting": {"hinglish": "Draft band kar raha hoon…", "english": "Closing the draft…", "hindi": "ड्राफ़्ट बंद कर रहा हूँ…"},
  "help.warnings_title": {"hinglish": "Dhyaan do — ye baatein check kar lo", "english": "Please note — check these points", "hindi": "ध्यान दें — ये बातें जाँच लें"},
  "help.draft_expires": {"hinglish": "Ye draft {when} tak chalega — uske baad dobara bolna padega.", "english": "This draft works until {when} — after that you will need to say it again.", "hindi": "यह ड्राफ़्ट {when} तक चलेगा — उसके बाद दोबारा बताना पड़ेगा।"},
  "help.draft_expired": {"hinglish": "Samay khatam ho gaya — ye draft ab nahi chalega. Dobara bolo, naya draft bana dunga.", "english": "Time is over — this draft will not work now. Say it again and I will make a new draft.", "hindi": "समय खत्म हो गया — यह ड्राफ़्ट अब नहीं चलेगा। दोबारा बताइए, नया ड्राफ़्ट बना दूँगा।"},
  "help.draft_again": {"hinglish": "Naya draft banao", "english": "Make a new draft", "hindi": "नया ड्राफ़्ट बनाओ"},
  "help.draft_again_type": {"hinglish": "Dobara likh do, naya draft bana dunga.", "english": "Type it again and I will make a new draft.", "hindi": "दोबारा लिख दीजिए, नया ड्राफ़्ट बना दूँगा।"},
  "help.draft_empty": {"hinglish": "Is draft me koi badlav nahi dikh raha — Haan band hai. Nahi dabakar dobara bolo.", "english": "No change is showing in this draft — Yes is off. Tap No and say it again.", "hindi": "इस ड्राफ़्ट में कोई बदलाव नहीं दिख रहा — हाँ बंद है। नहीं दबाकर दोबारा बताइए।"},
  "help.empty_reply": {"hinglish": "Jawab khaali aaya — dobara bolo, main phir try karta hoon.", "english": "The reply came empty — say it again and I will try once more.", "hindi": "जवाब खाली आया — दोबारा बताइए, मैं फिर कोशिश करता हूँ।"},
  "help.session_expired": {"hinglish": "Session khatam ho gaya — chat saaf kar di hai. Dobara login karo.", "english": "Your session has ended — the chat is cleared. Please log in again.", "hindi": "सत्र खत्म हो गया — चैट साफ़ कर दी है। फिर लॉगिन करें।"},
  "help.session_login": {"hinglish": "Login karo", "english": "Log in", "hindi": "लॉगिन करें"},
  "help.session_login_hint": {"hinglish": "Login screen nahi khuli to app band karke dobara kholo.", "english": "If the login screen did not open, close and reopen the app.", "hindi": "लॉगिन स्क्रीन नहीं खुली तो ऐप बंद करके दोबारा खोलें।"},
  "help.restored_draft": {"hinglish": "Ek draft pehle se pending hai — check karke Haan ya Nahi dabao.", "english": "A draft is already pending — check it and tap Yes or No.", "hindi": "एक ड्राफ़्ट पहले से बाकी है — जाँचकर हाँ या नहीं दबाएँ।"},
  "help.restored_change": {"hinglish": "Pichhla change ye tha — galti lage to Undo kar sakte ho.", "english": "This was the last change — if it looks wrong, you can Undo it.", "hindi": "पिछला बदलाव यह था — ग़लती लगे तो Undo कर सकते हैं।"},
  "help.input_full": {"hinglish": "2000 akshar poore ho gaye — isse lamba nahi jayega. Chhota karke bhejo.", "english": "2000 characters are full — longer will not go. Make it shorter and send.", "hindi": "2000 अक्षर पूरे हो गए — इससे लंबा नहीं जाएगा। छोटा करके भेजें।"},
  "help.old_value": {"hinglish": "Purana", "english": "Old", "hindi": "पुराना"},
  "help.new_value": {"hinglish": "Naya", "english": "New", "hindi": "नया"},
  "help.hours_label": {"hinglish": "Timing", "english": "Timing", "hindi": "समय"},
  "help.closed_days_label": {"hinglish": "Band hone wale din", "english": "Days that will close", "hindi": "बंद होने वाले दिन"},
  "help.qa_queued": {"hinglish": "Sawaal note kar liya — jawab aate hi dikha dunga.", "english": "Noted your question — I will show it as soon as the reply comes.", "hindi": "सवाल नोट कर लिया — जवाब आते ही दिखा दूँगा।"},
  "help.rate_wait": {"hinglish": "{sec} second baad dobara try karo.", "english": "Try again after {sec} seconds.", "hindi": "{sec} सेकंड बाद फिर कोशिश करें।"},
"audit.ai_off": {"hinglish": "AI band hai — WhatsApp connect karo", "english": "AI is off — connect WhatsApp", "hindi": "AI बंद है — WhatsApp जोड़ें"},
  "audit.ai_unknown": {"hinglish": "AI ki haalat pata nahi", "english": "AI status unknown", "hindi": "AI की हालत पता नहीं"},
  "audit.stale": {"hinglish": "Purana data dikh raha hai — net/server se taza nahi aaya. Neeche kheenchkar dobara try karo.", "english": "Showing older data — fresh data did not arrive. Pull down to retry.", "hindi": "पुराना डेटा दिख रहा है — ताज़ा डेटा नहीं आया। नीचे खींचकर फिर कोशिश करें।"},
  "audit.offline": {"hinglish": "Net band lag raha hai — purana data dikh raha hai.", "english": "You seem offline — showing older data.", "hindi": "नेट बंद लग रहा है — पुराना डेटा दिख रहा है।"},
  "audit.load_more": {"hinglish": "Aur dikhao", "english": "Show more", "hindi": "और दिखाएँ"},
  "audit.loading_more": {"hinglish": "La raha hoon…", "english": "Loading…", "hindi": "ला रहा हूँ…"},
  "audit.unknown": {"hinglish": "Pata nahi", "english": "Unknown", "hindi": "पता नहीं"},
  "audit.expired": {"hinglish": "Ye request expire ho chuki hai — ab faisla nahi ho sakta", "english": "This request has expired — it can no longer be decided", "hindi": "यह अनुरोध खत्म हो चुका है — अब फ़ैसला नहीं हो सकता"},
  "audit.no_staff_mapped": {"hinglish": "Abhi koi staff isse juda nahi hai", "english": "No staff is mapped to this yet", "hindi": "अभी कोई स्टाफ़ इससे जुड़ा नहीं है"},
  "audit.all_staff": {"hinglish": "Saara staff ye kar sakta hai", "english": "All staff can do this", "hindi": "सारा स्टाफ़ यह कर सकता है"},
  "audit.owner_only": {"hinglish": "Ye screen sirf owner ke liye hai.", "english": "This screen is for the owner only.", "hindi": "यह स्क्रीन सिर्फ़ मालिक के लिए है।"},
  "audit.err_network": {"hinglish": "Net/server se jawab nahi aaya. Dobara try karo.", "english": "No reply from the network/server. Please try again.", "hindi": "नेट/सर्वर से जवाब नहीं आया। फिर कोशिश करें।"},
  "audit.err_forbidden": {"hinglish": "Is kaam ki permission nahi hai.", "english": "You do not have permission for this.", "hindi": "इस काम की अनुमति नहीं है।"},
  "audit.err_rate": {"hinglish": "Bahut zyada koshish ho gayi. Thodi der rukkar dobara try karo.", "english": "Too many attempts. Wait a bit and try again.", "hindi": "बहुत ज़्यादा कोशिश हो गई। थोड़ी देर रुककर फिर कोशिश करें।"},
  "audit.err_validation": {"hinglish": "Kuch jaankari galat hai — check karke dobara try karo.", "english": "Some details are not right — check and try again.", "hindi": "कुछ जानकारी ग़लत है — जाँचकर फिर कोशिश करें।"},
  "audit.file_too_big": {"hinglish": "File bahut badi hai (zyada se zyada {mb} MB). Chhoti file bhejo.", "english": "File is too large (max {mb} MB). Send a smaller file.", "hindi": "फ़ाइल बहुत बड़ी है (अधिकतम {mb} MB)। छोटी फ़ाइल भेजें।"},
  "audit.file_bad_type": {"hinglish": "Ye file type nahi chalega.", "english": "This file type will not work.", "hindi": "यह फ़ाइल प्रकार नहीं चलेगा।"},
  "audit.removed_services": {"hinglish": "Hatne wali services", "english": "Services that will be removed", "hindi": "हटने वाली सेवाएँ"},
  "audit.profile_changes": {"hinglish": "Profile me badlav", "english": "Profile changes", "hindi": "प्रोफ़ाइल में बदलाव"},
  "audit.audience_change": {"hinglish": "Audience badlav", "english": "Audience change", "hindi": "दर्शक बदलाव"},
  "audit.faq_answer": {"hinglish": "Jawab", "english": "Answer", "hindi": "जवाब"},
  "audit.prev_month": {"hinglish": "Pichhla mahina", "english": "Previous month", "hindi": "पिछला महीना"},
  "audit.next_month": {"hinglish": "Agla mahina", "english": "Next month", "hindi": "अगला महीना"},
  "audit.crash_title": {"hinglish": "Kuch dikkat aa gayi", "english": "Something went wrong", "hindi": "कुछ दिक्कत आ गई"},
  "audit.crash_sub": {"hinglish": "App band nahi hua hai. Dobara try karo, phir bhi aaye to app band karke phir kholo.", "english": "The app has not closed. Try again; if it keeps happening, close and reopen the app.", "hindi": "ऐप बंद नहीं हुआ है। दोबारा कोशिश करें, फिर भी आए तो ऐप बंद करके फिर खोलें।"},
  "audit.retry": {"hinglish": "Dobara try karo", "english": "Try again", "hindi": "दोबारा कोशिश करें"},
  "audit.done": {"hinglish": "Ho gaya", "english": "Done", "hindi": "हो गया"},
  "audit.cancel": {"hinglish": "Radd karo", "english": "Cancel", "hindi": "रद्द करें"},
  "audit.choose_date": {"hinglish": "Date chuno", "english": "Choose a date", "hindi": "तारीख़ चुनें"},
  "audit.choose_time": {"hinglish": "Time chuno", "english": "Choose a time", "hindi": "समय चुनें"},
  "audit.team": {"hinglish": "Team", "english": "Team", "hindi": "टीम"},
  "audit.back": {"hinglish": "Wapas", "english": "Back", "hindi": "वापस"},
  "audit.sound": {"hinglish": "Sound", "english": "Sound", "hindi": "आवाज़"},
  "audit.on": {"hinglish": "On", "english": "On", "hindi": "चालू"},
  "audit.off": {"hinglish": "Off", "english": "Off", "hindi": "बंद"},
  "audit.reminder": {"hinglish": "Reminder", "english": "Reminder", "hindi": "रिमाइंडर"},
  "audit.week_collection": {"hinglish": "Pichhle 7 din ki collection", "english": "Last 7 days collection", "hindi": "पिछले 7 दिन की कलेक्शन"},
  "audit.clear_screen_only": {"hinglish": "Sirf is screen se saaf karo", "english": "Clear from this screen only", "hindi": "सिर्फ़ इस स्क्रीन से साफ़ करें"},
  "audit.clear_screen_note": {"hinglish": "Server par history abhi rehti hai — dobara kholne par wapas dikh sakti hai.", "english": "History still stays on the server — it may reappear when reopened.", "hindi": "इतिहास सर्वर पर अभी रहता है — दोबारा खोलने पर वापस दिख सकता है।"},
"hf.sub": {"hinglish": "AI employee ne kuch baatein aapke liye chhodi hain", "english": "The AI employee left a few things for you", "hindi": "AI कर्मचारी ने कुछ बातें आपके लिए छोड़ी हैं"},
  "hf.open_count": {"hinglish": "{n} khule hain", "english": "{n} open", "hindi": "{n} खुले हैं"},
  "hf.empty": {"hinglish": "Koi pending handoff nahi", "english": "No pending handoffs", "hindi": "कोई लंबित हैंडऑफ नहीं"},
  "hf.empty_sub": {"hinglish": "AI employee sab khud sambhal raha hai.", "english": "The AI employee is handling everything on its own.", "hindi": "AI कर्मचारी सब ख़ुद संभाल रहा है।"},
  "hf.note_a": {"hinglish": "Resolve karte hi ", "english": "As soon as you resolve, the ", "hindi": "रिज़ॉल्व करते ही "},
  "hf.note_b": {"hinglish": "AI employee chat phir sambhal lega", "english": "AI employee takes over the chat again", "hindi": "AI कर्मचारी चैट फिर संभाल लेगा"},
  "hf.note_c": {"hinglish": " — customer ko dobara message karne ki zaroorat nahi.", "english": " — no need to message the customer again.", "hindi": " — ग्राहक को दोबारा मैसेज करने की ज़रूरत नहीं।"},
  "hf.open": {"hinglish": "Khula hai", "english": "Open", "hindi": "खुला है"},
  "hf.resolved": {"hinglish": "Resolve ho gaya", "english": "Resolved", "hindi": "रिज़ॉल्व हो गया"},
  "hf.view": {"hinglish": "Baat-cheet dekho", "english": "View conversation", "hindi": "बातचीत देखें"},
  "hf.hide": {"hinglish": "Baat-cheet chhupao", "english": "Hide conversation", "hindi": "बातचीत छिपाएँ"},
  "hf.no_msgs": {"hinglish": "Is baat-cheet me abhi koi message nahi hai.", "english": "No messages in this conversation yet.", "hindi": "इस बातचीत में अभी कोई मैसेज नहीं है।"},
  "hf.reply": {"hinglish": "Jawab", "english": "Reply", "hindi": "जवाब"},
  "hf.reply_ph": {"hinglish": "Customer ko jawab likho…", "english": "Write a reply to the customer…", "hindi": "ग्राहक को जवाब लिखें…"},
  "hf.send": {"hinglish": "Bhejo", "english": "Send", "hindi": "भेजें"},
  "hf.sending": {"hinglish": "Bhej raha hoon…", "english": "Sending…", "hindi": "भेज रहा हूँ…"},
  "hf.sent": {"hinglish": "Jawab bhej diya", "english": "Reply sent", "hindi": "जवाब भेज दिया"},
  "hf.resolve": {"hinglish": "Resolve — AI phir sambhalega", "english": "Resolve — AI takes over again", "hindi": "रिज़ॉल्व — AI फिर संभालेगा"},
  "hf.resolved_toast": {"hinglish": "Resolve ho gaya — AI phir sambhalega", "english": "Resolved — AI takes over again", "hindi": "रिज़ॉल्व हो गया — AI फिर संभालेगा"},
  "hf.resolve_q": {"hinglish": "Resolve kar dein? AI employee ye chat phir sambhal lega.", "english": "Resolve this? The AI employee will take over this chat again.", "hindi": "रिज़ॉल्व कर दें? AI कर्मचारी यह चैट फिर संभाल लेगा।"},
  "hf.sure": {"hinglish": "Pakka?", "english": "Sure?", "hindi": "पक्का?"},
  "hf.failed": {"hinglish": "Fail — customer ko nahi gaya", "english": "Failed — not sent to the customer", "hindi": "नाकाम — ग्राहक को नहीं गया"},
  "hf.you": {"hinglish": "Aap", "english": "You", "hindi": "आप"},
  "hf.ai": {"hinglish": "AI employee", "english": "AI employee", "hindi": "AI कर्मचारी"},
  "hf.customer": {"hinglish": "Customer", "english": "Customer", "hindi": "ग्राहक"},
  "hf.wait_h": {"hinglish": "{n} ghante se intezaar", "english": "Waiting {n} hours", "hindi": "{n} घंटे से इंतज़ार"},
  "hf.wait_m": {"hinglish": "{n} min se intezaar", "english": "Waiting {n} min", "hindi": "{n} मिनट से इंतज़ार"},
  "svc.empty": {"hinglish": "Abhi koi service nahi", "english": "No services yet", "hindi": "अभी कोई सेवा नहीं"},
  "svc.empty_sub": {"hinglish": "Pehli service neeche jodo.", "english": "Add the first service below.", "hindi": "पहली सेवा नीचे जोड़ें।"},
  "svc.name": {"hinglish": "Service ka naam", "english": "Service name", "hindi": "सेवा का नाम"},
  "svc.item_name": {"hinglish": "Item ka naam", "english": "Item name", "hindi": "सामान का नाम"},
  "svc.price": {"hinglish": "Price (₹)", "english": "Price (₹)", "hindi": "कीमत (₹)"},
  "svc.duration": {"hinglish": "Samay (minute)", "english": "Duration (minutes)", "hindi": "समय (मिनट)"},
  "svc.unit": {"hinglish": "Unit (jaise kg, packet, piece)", "english": "Unit (like kg, packet, piece)", "hindi": "इकाई (जैसे kg, packet, piece)"},
  "svc.who": {"hinglish": "Kaun karta hai:", "english": "Who does it:", "hindi": "कौन करता है:"},
  "svc.save": {"hinglish": "Save karo", "english": "Save", "hindi": "सेव करें"},
  "svc.saved": {"hinglish": "Save ho gaya", "english": "Saved", "hindi": "सेव हो गया"},
  "svc.add": {"hinglish": "Service jodo", "english": "Add Service", "hindi": "सेवा जोड़ें"},
  "svc.add_item": {"hinglish": "Item jodo", "english": "Add Item", "hindi": "सामान जोड़ें"},
  "svc.added": {"hinglish": "Jud gaya", "english": "Added", "hindi": "जुड़ गया"},
  "svc.free_q": {"hinglish": "Free kar dein? AI customer ko “Free” bolega.", "english": "Make it free? The AI will tell customers “Free”.", "hindi": "मुफ़्त कर दें? AI ग्राहक को “Free” कहेगा।"},
  "svc.big_price_q": {"hinglish": "Price {old} se {new} ho raha hai — bahut bada badlav hai. Pakka save karein?", "english": "Price is changing from {old} to {new} — a very big change. Save for sure?", "hindi": "कीमत {old} से {new} हो रही है — बहुत बड़ा बदलाव है। पक्का सेव करें?"},
  "svc.time": {"hinglish": "Samay:", "english": "Time:", "hindi": "समय:"},
  "doc.old_versions": {"hinglish": "Purane version", "english": "Old versions", "hindi": "पुराने संस्करण"},
  "doc.service_name": {"hinglish": "Service ka naam", "english": "Service name", "hindi": "सेवा का नाम"},
  "doc.price": {"hinglish": "Price ₹", "english": "Price ₹", "hindi": "कीमत ₹"},
  "doc.discard_q": {"hinglish": "Ye draft hata dein? Price nahi badlegi; bot purani price hi bolega.", "english": "Discard this draft? Prices will not change; the bot keeps quoting the old price.", "hindi": "यह ड्राफ़्ट हटा दें? कीमत नहीं बदलेगी; बॉट पुरानी कीमत ही कहेगा।"},
  "doc.remove_q": {"hinglish": "Ye document hata dein? AI isse jawab dena band kar dega.", "english": "Remove this document? The AI will stop answering from it.", "hindi": "यह दस्तावेज़ हटा दें? AI इससे जवाब देना बंद कर देगा।"},
  "doc.yes_sure": {"hinglish": "Haan, pakka", "english": "Yes, sure", "hindi": "हाँ, पक्का"},
  "doc.choose_pdf": {"hinglish": "PDF chuno", "english": "Choose PDF", "hindi": "PDF चुनें"},
  "doc.uploaded": {"hinglish": "Upload ho gaya", "english": "Uploaded", "hindi": "अपलोड हो गया"},
  "doc.draft_check": {"hinglish": "Price draft — check karo", "english": "Price draft — please check", "hindi": "कीमत ड्राफ़्ट — जाँच करें"},
  "doc.services": {"hinglish": "Services", "english": "Services", "hindi": "सेवाएँ"},
  "doc.changed": {"hinglish": "Badla", "english": "Changed", "hindi": "बदला"},
  "doc.new": {"hinglish": "Naya", "english": "New", "hindi": "नया"},
  "doc.net_change": {"hinglish": "Kul badlav", "english": "Net change", "hindi": "कुल बदलाव"},
  "doc.confirm_live": {"hinglish": "Confirm — price live", "english": "Confirm — prices live", "hindi": "पक्का करें — कीमत लाइव"},
  "doc.live": {"hinglish": "Nayi price live hai", "english": "New prices are live", "hindi": "नई कीमत लाइव है"},
  "doc.discard": {"hinglish": "Draft hatao", "english": "Discard draft", "hindi": "ड्राफ़्ट हटाएँ"},
  "doc.discarded": {"hinglish": "Hata diya", "english": "Discarded", "hindi": "हटा दिया"},
  "doc.rollback": {"hinglish": "Rollback", "english": "Rollback", "hindi": "रोलबैक"},
  "doc.rollback_old": {"hinglish": "Purani price par wapas", "english": "Rollback to old prices", "hindi": "पुरानी कीमत पर वापस"},
  "doc.old_back": {"hinglish": "Purani price wapas aa gayi", "english": "Old prices are back", "hindi": "पुरानी कीमत वापस आ गई"},
  "doc.answers_from": {"hinglish": "AI in documents se jawab deta hai", "english": "The AI answers from these documents", "hindi": "AI इन दस्तावेज़ों से जवाब देता है"},
  "doc.upload": {"hinglish": "Upload", "english": "Upload", "hindi": "अपलोड"},
  "doc.try_test": {"hinglish": "Test Chat me try karo", "english": "Try in Test Chat", "hindi": "टेस्ट चैट में आज़माएँ"},
  "doc.type": {"hinglish": "Document type", "english": "Document type", "hindi": "दस्तावेज़ प्रकार"},
  "doc.add_pdf": {"hinglish": "Price list ya policy PDF yahan jodo", "english": "Add a price list or policy PDF here", "hindi": "कीमत सूची या नीति PDF यहाँ जोड़ें"},
  "doc.please_note": {"hinglish": "Dhyaan do", "english": "Please note", "hindi": "ध्यान दें"},
"svc.sub_owner": {"hinglish": "Price badlo, AI turant wahi bolega", "english": "Change a price and the AI replies with it at once", "hindi": "कीमत बदलें, AI तुरंत वही कहेगा"},
  "svc.sub_staff": {"hinglish": "Price yahan dikhti hai — sirf owner badal sakta hai", "english": "Prices are shown here — only the owner can change them", "hindi": "कीमत यहाँ दिखती है — सिर्फ़ मालिक बदल सकता है"},
  "svc.note": {"hinglish": "Band service ki booking AI nahi lega. Price badalte hi purane jawab band — ", "english": "The AI will not accept booking for a switched-off service. Old replies stop as soon as a price changes — ", "hindi": "बंद सेवा की बुकिंग AI नहीं लेगा। कीमत बदलते ही पुराने जवाब बंद — "},
  "svc.note_bold": {"hinglish": "purani price kabhi nahi boli jayegi", "english": "no old price will ever be quoted", "hindi": "पुरानी कीमत कभी नहीं कही जाएगी"},
  "svc.offer_less": {"hinglish": "Offer · {amt} kam", "english": "Offer · {amt} less", "hindi": "ऑफ़र · {amt} कम"},
  "svc.free": {"hinglish": "Free", "english": "Free", "hindi": "मुफ़्त"},
  "svc.on_toast": {"hinglish": "{name} chalu ho gaya", "english": "{name} switched on", "hindi": "{name} चालू हो गया"},
  "svc.off_toast": {"hinglish": "{name} band ho gaya", "english": "{name} switched off", "hindi": "{name} बंद हो गया"},
  "svc.change_price_of": {"hinglish": "{name} ki price badlo", "english": "Change price of {name}", "hindi": "{name} की कीमत बदलें"},
  "svc.switch_of": {"hinglish": "{name} chalu/band karo", "english": "Switch {name} on or off", "hindi": "{name} चालू/बंद करें"},
  "svc.live_toast": {"hinglish": "Nayi price live hai", "english": "New price is live", "hindi": "नई कीमत लाइव है"},
  "svc.added_toast": {"hinglish": "{name} jud gaya", "english": "{name} added", "hindi": "{name} जुड़ गया"},
  "svc.ai_say": {"hinglish": "AI ab bolega:", "english": "AI will now say:", "hindi": "AI अब कहेगा:"},
  "svc.note_time": {"hinglish": "Samay: ", "english": "Time: ", "hindi": "समय: "},
  "svc.note_new_a": {"hinglish": " · Save karte hi AI ", "english": " · The AI uses the ", "hindi": " · सेव करते ही AI "},
  "svc.note_new_b": {"hinglish": "nayi price", "english": "new price", "hindi": "नई कीमत"},
  "svc.note_new_c": {"hinglish": " bolega.", "english": " as soon as you save.", "hindi": " कहेगा।"},
  "svc.note_existing_b": {"hinglish": "Purani booking ki price wahi rahegi", "english": "Existing bookings keep their price", "hindi": "पुरानी बुकिंग की कीमत वही रहेगी"},
  "svc.note_existing_c": {"hinglish": " — nayi price nayi booking par lagegi", "english": " — the new price applies to new bookings", "hindi": " — नई कीमत नई बुकिंग पर लगेगी"},
"doc.owner_only_a": {"hinglish": "Sirf ", "english": "Only the ", "hindi": "सिर्फ़ "},
  "doc.owner_only_b": {"hinglish": "owner", "english": "owner", "hindi": "मालिक"},
  "doc.owner_only_c": {"hinglish": " document upload kar sakta hai. Upload hue document neeche dikhe hain.", "english": " can upload documents. Uploaded documents are shown below.", "hindi": " दस्तावेज़ अपलोड कर सकता है। अपलोड हुए दस्तावेज़ नीचे दिखे हैं।"},
  "doc.empty_a": {"hinglish": "Price list PDF jodo, price draft banega — ", "english": "Add a price list PDF and a price draft is created — ", "hindi": "कीमत सूची PDF जोड़ें, कीमत ड्राफ़्ट बनेगा — "},
  "doc.empty_b": {"hinglish": "price Confirm par hi live hogi", "english": "prices go live only when you Confirm", "hindi": "कीमत पक्का करने पर ही लाइव होगी"},
  "doc.empty_c": {"hinglish": ". FAQ/policy PDF AI padhkar jawab me use karega.", "english": ". FAQ/policy PDFs are read by the AI and used in replies.", "hindi": ". FAQ/नीति PDF AI पढ़कर जवाब में उपयोग करेगा।"},
  "doc.uploaded_docs": {"hinglish": "Upload hue document ({n})", "english": "Uploaded documents ({n})", "hindi": "अपलोड हुए दस्तावेज़ ({n})"},
  "doc.note_a": {"hinglish": "Price hamesha ", "english": "Prices always come from the ", "hindi": "कीमत हमेशा "},
  "doc.note_b": {"hinglish": "Services & Price table", "english": "Services & Price table", "hindi": "सेवाएँ और कीमत तालिका"},
  "doc.note_c": {"hinglish": " se aati hai — PDF sirf draft banata hai; ", "english": " — a PDF only creates a draft; ", "hindi": " से आती है — PDF सिर्फ़ ड्राफ़्ट बनाता है; "},
  "doc.note_d": {"hinglish": "Confirm ke bina price kabhi nahi badalti", "english": "prices never change without your Confirm", "hindi": "पक्का किए बिना कीमत कभी नहीं बदलती"},
  "doc.not_pdf": {"hinglish": "Ye PDF nahi hai — PDF file chuno", "english": "This is not a PDF — choose a PDF file", "hindi": "यह PDF नहीं है — PDF फ़ाइल चुनें"},
  "doc.too_big": {"hinglish": "File {mb} MB hai — 10 MB tak chalegi", "english": "File is {mb} MB — up to 10 MB works", "hindi": "फ़ाइल {mb} MB है — 10 MB तक चलेगी"},
  "doc.picker_fail": {"hinglish": "File picker nahi khula. Dobara try karo.", "english": "Could not open the file picker. Please try again.", "hindi": "फ़ाइल पिकर नहीं खुला। फिर कोशिश करें।"},
  "doc.uploaded_toast": {"hinglish": "Document upload ho gaya — AI padh raha hai", "english": "Document uploaded — the AI is reading it", "hindi": "दस्तावेज़ अपलोड हो गया — AI पढ़ रहा है"},
  "doc.pdf_upto": {"hinglish": "PDF · 10 MB tak", "english": "PDF · up to 10 MB", "hindi": "PDF · 10 MB तक"},
  "doc.kind_price": {"hinglish": "Price list", "english": "Price list", "hindi": "कीमत सूची"},
  "doc.kind_faq": {"hinglish": "FAQ", "english": "FAQ", "hindi": "FAQ"},
  "doc.kind_policy": {"hinglish": "Policy", "english": "Policy", "hindi": "नीति"},
  "doc.kind_menu": {"hinglish": "Menu", "english": "Menu", "hindi": "मेनू"},
  "doc.warn_a": {"hinglish": "Price list PDF se price draft banta hai — ", "english": "A price list PDF creates a price draft — ", "hindi": "कीमत सूची PDF से कीमत ड्राफ़्ट बनता है — "},
  "doc.warn_b": {"hinglish": "price Confirm par hi badlegi", "english": "prices change only when you Confirm", "hindi": "कीमत पक्का करने पर ही बदलेगी"},
  "doc.warn_c": {"hinglish": "; tab tak bot ", "english": "; until then the bot quotes the ", "hindi": "; तब तक बॉट "},
  "doc.warn_d": {"hinglish": "purani price", "english": "old price", "hindi": "पुरानी कीमत"},
  "doc.warn_e": {"hinglish": " bolega", "english": "", "hindi": " कहेगा"},
  "doc.chosen": {"hinglish": "Chuna: {name}", "english": "Chosen: {name}", "hindi": "चुना: {name}"},
  "doc.uploading": {"hinglish": "Upload ho raha hai…", "english": "Uploading…", "hindi": "अपलोड हो रहा है…"},
  "doc.waiting": {"hinglish": "Confirm ka intezaar", "english": "Waiting for Confirm", "hindi": "पक्का करने का इंतज़ार"},
  "doc.before_a": {"hinglish": "Confirm se pehle bot ", "english": "Before Confirm the bot still quotes the ", "hindi": "पक्का करने से पहले बॉट "},
  "doc.before_b": {"hinglish": "purani price", "english": "old price", "hindi": "पुरानी कीमत"},
  "doc.before_c": {"hinglish": " bolega — ", "english": " — ", "hindi": " कहेगा — "},
  "doc.before_d": {"hinglish": "draft price customer tak kabhi nahi jati", "english": "draft prices never reach customers", "hindi": "ड्राफ़्ट कीमत ग्राहक तक कभी नहीं जाती"},
  "doc.blocked": {"hinglish": "Upar wali laal dikkat theek karo ya wo rows hatao — tabhi Confirm hoga. Backend se can_confirm pakka na aaye to bhi Confirm band rahega.", "english": "Fix the red problems above or remove those rows — only then can you Confirm. If the backend does not clearly allow it, Confirm stays off.", "hindi": "ऊपर वाली लाल दिक्कत ठीक करें या वो पंक्तियाँ हटाएँ — तभी पक्का होगा। बैकएंड से साफ़ अनुमति न आए तो भी पक्का बंद रहेगा।"},
  "doc.discarded_toast": {"hinglish": "Draft hata diya — price nahi badli", "english": "Draft discarded — prices unchanged", "hindi": "ड्राफ़्ट हटा दिया — कीमत नहीं बदली"},
  "doc.row_updated": {"hinglish": "Draft row badal gayi", "english": "Draft row updated", "hindi": "ड्राफ़्ट पंक्ति बदल गई"},
  "doc.row_removed": {"hinglish": "Draft row hat gayi", "english": "Draft row removed", "hindi": "ड्राफ़्ट पंक्ति हट गई"},
  "doc.remove_row_q": {"hinglish": "Ye draft row hata dein? {name}", "english": "Remove this draft row? {name}", "hindi": "यह ड्राफ़्ट पंक्ति हटा दें? {name}"},
  "doc.removed_toast": {"hinglish": "Document hat gaya. AI ab isse jawab nahi dega", "english": "Document removed. The AI will no longer answer from it", "hindi": "दस्तावेज़ हट गया। AI अब इससे जवाब नहीं देगा"},
  "doc.read_parts": {"hinglish": "AI ne ise {n} hisso me padha", "english": "The AI read it in {n} parts", "hindi": "AI ने इसे {n} हिस्सों में पढ़ा"},
  "doc.reading": {"hinglish": "Padh raha hai…", "english": "Reading…", "hindi": "पढ़ रहा है…"},
  "doc.ready": {"hinglish": "Taiyaar", "english": "Ready", "hindi": "तैयार"},
  "doc.failed": {"hinglish": "Fail", "english": "Failed", "hindi": "नाकाम"},
  "doc.old_version": {"hinglish": "Purana version", "english": "Old version", "hindi": "पुराना संस्करण"},
  "doc.live_as": {"hinglish": "Live naam: {name}", "english": "Live as: {name}", "hindi": "लाइव नाम: {name}"},
  "doc.edit_row": {"hinglish": "{name} badlo", "english": "Edit {name}", "hindi": "{name} बदलें"},
  "doc.remove_row": {"hinglish": "{name} hatao", "english": "Remove {name}", "hindi": "{name} हटाएँ"},
  "logout.confirm": {
    "hinglish": "Logout kar dein? Dobara login karna padega.",
    "english": "Log out? You will need to log in again.",
    "hindi": "लॉगआउट करें? फिर लॉगिन करना पड़ेगा।"
  }
};

// Audit3-D merge: i18nExtra ke shabd (forgot/offline/unsaved/
// conflict/push/load-more) STRINGS me ghus gaye — screen ab
// aam t() hi use karegi, tExtra sirf purane raaste ke liye hai.
Object.assign(STRINGS, EXTRA_STRINGS);


// Category shabd business_type se (audit 25): Salon Bookings,
// Kirana Orders, Clinic Appointments, Coaching Admissions.
export type BizType = 'salon' | 'kirana' | 'clinic' | 'coaching';
export function normBizType(v: unknown): BizType {
  const s = String(v ?? '').toLowerCase();
  if (s.includes('kirana') || s.includes('grocery') || s.includes('store')) return 'kirana';
  if (s.includes('clinic') || s.includes('doctor') || s.includes('health')) return 'clinic';
  if (s.includes('coach') || s.includes('class') || s.includes('institute')) return 'coaching';
  return 'salon';
}
const CAT_WORDS: Record<BizType, Record<Lang, { list: string; one: string; services: string }>> = {
  salon: {
    hinglish: { list: 'Bookings', one: 'Booking', services: 'Services & Price' },
    english: { list: 'Bookings', one: 'Booking', services: 'Services & Price' },
    hindi: { list: 'बुकिंग', one: 'बुकिंग', services: 'सेवाएँ और कीमत' },
  },
  kirana: {
    hinglish: { list: 'Orders', one: 'Order', services: 'Items & Price' },
    english: { list: 'Orders', one: 'Order', services: 'Items & Price' },
    hindi: { list: 'ऑर्डर', one: 'ऑर्डर', services: 'सामान और कीमत' },
  },
  clinic: {
    hinglish: { list: 'Appointments', one: 'Appointment', services: 'Services & Price' },
    english: { list: 'Appointments', one: 'Appointment', services: 'Services & Price' },
    hindi: { list: 'अपॉइंटमेंट', one: 'अपॉइंटमेंट', services: 'सेवाएँ और कीमत' },
  },
  coaching: {
    hinglish: { list: 'Admissions', one: 'Admission', services: 'Courses & Price' },
    english: { list: 'Admissions', one: 'Admission', services: 'Courses & Price' },
    hindi: { list: 'दाख़िले', one: 'दाख़िला', services: 'कोर्स और कीमत' },
  },
};
export function categoryWords(bizType: unknown, lang: Lang) {
  return CAT_WORDS[normBizType(bizType)][lang];
}
export function isLang(v: unknown): v is Lang {
  return v === 'hinglish' || v === 'english' || v === 'hindi';
}
// Backend error code -> app bhasha ka saaf message; asal backend
// message tabhi jab code pehchana na jaye aur bhasha english ho.
export function friendlyError(
  e: unknown,
  t: (key: string, vars?: Record<string, string>) => string,
  lang: Lang,
): string {
  const code = (e as { code?: string } | null)?.code ?? '';
  const msg = e instanceof Error ? e.message : '';
  if (code === 'offline_queued') return t('offline.queued');
  if (code === 'network_error') return t('audit.err_network');
  if (code === 'forbidden') return t('audit.err_forbidden');
  if (code === 'rate_limited') return t('audit.err_rate');
  if (code === 'validation' || code === 'validation_error') {
    return lang === 'english' && msg ? msg : t('audit.err_validation');
  }
  if (code === 'conflict') return t('app.err_conflict');
  if (code === 'slot_taken') return t('app.err_slot_taken');
  if (code === 'past_date') return t('app.err_past_date');
  if (code === 'closed_day') return t('app.err_closed_day');
  if (code === 'staff_break') return t('app.err_staff_break');
  if (code === 'outside_hours') return t('app.err_outside_hours');
  if (code === 'undo_expired') return t('app.err_undo_expired');
  if (code === 'high_discount_confirm_required') return t('app.err_high_discount');
  if (lang === 'english' && msg) return msg;
  return t('app.action_failed');
}
export function translateIn(lang: Lang, key: string, vars?: Record<string, string>): string {
  let text = STRINGS[key]?.[lang] ?? STRINGS[key]?.english ?? key;
  if (vars) for (const [n, v] of Object.entries(vars)) text = text.replaceAll(`{${n}}`, v);
  return text;
}

const LANG_KEY = 'm7.ui_language';

interface I18nApi {
  lang: Lang;
  setLang: (lang: Lang) => void;
  applyBackendLang: (lang: unknown) => void;
  t: (key: string, vars?: Record<string, string>) => string;
}

const I18nContext = createContext<I18nApi | null>(null);

export function useI18n(): I18nApi {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error('useI18n I18nProvider ke andar hi chalega');
  return ctx;
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>('english');

  useEffect(() => {
    AsyncStorage.getItem(LANG_KEY)
      .then((saved) => {
        if (saved === 'hinglish' || saved === 'english' || saved === 'hindi') {
          setLangState(saved);
        }
      })
      .catch(() => undefined);
  }, []);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    AsyncStorage.setItem(LANG_KEY, next).catch(() => undefined);
  }, []);
  // Login//me par backend ui_language hi sach hai (audit 29).
  const applyBackendLang = useCallback((next: unknown) => {
    if (!isLang(next)) return;
    setLangState(next);
    AsyncStorage.setItem(LANG_KEY, next).catch(() => undefined);
  }, []);

  const t = useCallback(
    (key: string, vars?: Record<string, string>) => {
      let text = STRINGS[key]?.[lang] ?? STRINGS[key]?.english ?? key;
      if (vars) {
        for (const [name, value] of Object.entries(vars)) {
          text = text.replaceAll(`{${name}}`, value);
        }
      }
      return text;
    },
    [lang],
  );

  return (
    <I18nContext.Provider value={{ lang, setLang, applyBackendLang, t }}>{children}</I18nContext.Provider>
  );
}
