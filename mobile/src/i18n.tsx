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
