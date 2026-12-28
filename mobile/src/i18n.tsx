// App bhasha — shabd web ke app/i18n.py se hu-bahu uthaye gaye hain
// (27 Dec 2026 PC copy). Default English (Prakash ka faisla), choice
// phone me AsyncStorage me save rehti hai. Bot ke jawab ki bhasha isse
// nahi badalti — wo customer ki bhasha hi rahegi.
import AsyncStorage from '@react-native-async-storage/async-storage';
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
    "hinglish": "Setup dobara dekho",
    "english": "Review setup",
    "hindi": "सेटअप फिर देखें"
  },
  "more.setup_again_sub": {
    "hinglish": "Onboarding ke 4 step",
    "english": "The 4 onboarding steps",
    "hindi": "ऑनबोर्डिंग के 4 चरण"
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
    "hinglish": "Admin Login",
    "english": "Admin login",
    "hindi": "एडमिन लॉगिन"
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
    "hinglish": "Staff ho to owner se naya password lo. Owner ho aur password bhool gaye ho to abhi password reset nahi hai — purana password yaad karke login karo.",
    "english": "Staff: ask the owner for a new password. Owner: password reset is not available yet — log in with your existing password.",
    "hindi": "स्टाफ़ हैं तो मालिक से नया पासवर्ड लें। मालिक हैं और पासवर्ड भूल गए हैं तो अभी पासवर्ड रीसेट नहीं है — पुराना पासवर्ड याद करके लॉगिन करें।"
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
    "hinglish": "Signed in rakho — 15 din tak login rahega (sirf apne phone par)",
    "english": "Keep me signed in — stays logged in for 15 days (only on your own phone)",
    "hindi": "साइन इन रखें — 15 दिन तक लॉगिन रहेगा (सिर्फ़ अपने फ़ोन पर)"
  },
  "login.remember_app_hint": {
    "hinglish": "App me login hamesha 15 din ke liye rehta hai.",
    "english": "In the app, login always stays for 15 days.",
    "hindi": "ऐप में लॉगिन हमेशा 15 दिन के लिए रहता है।"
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
    "hinglish": "Ye login abhi app me nahi chalega. Admin login use karo.",
    "english": "This login cannot use the app yet. Please use the Admin login.",
    "hindi": "यह लॉगिन अभी ऐप में नहीं चलेगा। एडमिन लॉगिन इस्तेमाल करें।"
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
  "approvals.limit_over": {"hinglish": "Limit ₹{limit} se ₹{over} zyada", "english": "₹{over} over your ₹{limit} limit", "hindi": "सीमा ₹{limit} से ₹{over} ज़्यादा"},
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
  "app.reminder_optout": {"hinglish": "Reminder nahi jayega (customer ne opt-out kiya hai)", "english": "Reminder will not go (the customer opted out)", "hindi": "रिमाइंडर नहीं जाएगा (ग्राहक ने ऑप्ट-आउट किया है)"},
  "app.reminder_skipped": {"hinglish": "Reminder skip ho gaya", "english": "Reminder was skipped", "hindi": "रिमाइंडर छोड़ दिया गया"},
  "app.reminder_off": {"hinglish": "Reminder band hai (Settings se chalu karo)", "english": "Reminders are off (turn them on in Settings)", "hindi": "रिमाइंडर बंद है (सेटिंग्स से चालू करें)"},
  "app.reminder_lead": {"hinglish": "Reminder booking se {lead} ghante pehle jayega", "english": "Reminder will go {lead} hours before the booking", "hindi": "रिमाइंडर बुकिंग से {lead} घंटे पहले जाएगा"},
  "app.expires_soon": {"hinglish": "Ye request jaldi expire ho jayegi — jaldi faisla karo", "english": "This request will expire soon — decide quickly", "hindi": "यह अनुरोध जल्द खत्म होगा — जल्दी फ़ैसला करें"},
  "app.expires_in_rel": {"hinglish": "Ye request {when} me expire ho jayegi", "english": "This request expires in {when}", "hindi": "यह अनुरोध {when} में खत्म होगा"},
  "home.cancelled_line": {"hinglish": "{n} cancel/no-show", "english": "{n} cancelled/no-show", "hindi": "{n} रद्द/no-show"},
  "leads.score_hot": {"hinglish": "Garam", "english": "Garam", "hindi": "Garam"},
  "leads.score_warm": {"hinglish": "Garam ho raha", "english": "Garam ho raha", "hindi": "Garam ho raha"},
  "leads.score_cold": {"hinglish": "Thanda", "english": "Thanda", "hindi": "Thanda"},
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
  "logout.confirm": {
    "hinglish": "Logout kar dein? Dobara login karna padega.",
    "english": "Log out? You will need to log in again.",
    "hindi": "लॉगआउट करें? फिर लॉगिन करना पड़ेगा।"
  }
};

const LANG_KEY = 'm7.ui_language';

interface I18nApi {
  lang: Lang;
  setLang: (lang: Lang) => void;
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
    <I18nContext.Provider value={{ lang, setLang, t }}>{children}</I18nContext.Provider>
  );
}
